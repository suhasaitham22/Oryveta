"""Bounded Railway public API client; no billing changes or implicit retries.

Wire contracts: railwayapp/railway-ts-sdk src/graphql/operations/sandbox.graphql,
railwayapp/cli src/gql/schema.json, docs.railway.com/sandboxes/http-api.
Project credentials operate VMs; workspace credentials only read entitlement.
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urlsplit

import httpx

API = "https://backboard.railway.com"
FIELDS = "id environmentId status networkIsolation idleTimeoutMinutes domains { domain }"
MAX_RESPONSE = 1024 * 1024


class CloudError(RuntimeError):
    """A fixed reason code, never an upstream body, token, command or path."""


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", value):
        raise CloudError("cloud_response_invalid")
    return value


class Railway:
    def __init__(self, project_token: str, workspace_token: str,
                 project_id: str, environment_id: str, workspace_id: str,
                 *, transport: httpx.BaseTransport | None = None):
        self._project_token = project_token
        self._workspace_token = workspace_token
        self.project_id = project_id
        self.environment_id = environment_id
        self.workspace_id = workspace_id
        self._client = httpx.Client(timeout=70, trust_env=False, follow_redirects=False,
                                    transport=transport)
        self._sessions: dict[str, tuple[str, str, float]] = {}

    def close(self):
        self._client.close()

    def _request(self, method, url, *, headers, **kwargs):
        try:
            with self._client.stream(method, url, headers=headers, **kwargs) as response:
                if response.status_code not in {200, 201, 202, 204}:
                    raise CloudError("cloud_quota" if response.status_code in {402, 429}
                                     else "cloud_request_refused")
                payload = bytearray()
                for chunk in response.iter_bytes():
                    payload.extend(chunk)
                    if len(payload) > MAX_RESPONSE:
                        raise CloudError("cloud_response_invalid")
                return json.loads(payload) if payload else None
        except (httpx.HTTPError, ValueError):
            raise CloudError("cloud_transport_failed") from None

    def _graphql(self, query, variables=None, *, workspace=False):
        headers = ({"Authorization": f"Bearer {self._workspace_token}"} if workspace
                   else {"Project-Access-Token": self._project_token})
        data = self._request("POST", API + "/graphql/v2", headers=headers,
                             json={"query": query, "variables": variables or {}})
        if not isinstance(data, dict) or data.get("errors") or not isinstance(data.get("data"), dict):
            raise CloudError("cloud_api_refused")
        return data["data"]

    def admit(self):
        """Recheck actual Free (not trial/paid/exhausted) before each creation."""
        scope = self._graphql("query { projectToken { projectId environmentId } }")
        if scope.get("projectToken") != {"projectId": self.project_id,
                                         "environmentId": self.environment_id}:
            raise CloudError("cloud_scope_mismatch")
        data = self._graphql("""query($id: String!, $env: String!) {
            project(id: $id) { id subscriptionType workspace { id plan customer {
                isTrialing hasExhaustedFreePlan isUsageSubscriber defaultPaymentMethodId
            } } }
            environment(id: $env) { id projectId }
        }""", {"id": self.project_id, "env": self.environment_id}, workspace=True)
        project = data.get("project") or {}
        workspace = project.get("workspace") or {}
        customer = workspace.get("customer") or {}
        if (project.get("id") != self.project_id or workspace.get("id") != self.workspace_id
                or data.get("environment") != {"id": self.environment_id,
                                                "projectId": self.project_id}):
            raise CloudError("cloud_scope_mismatch")
        if (project.get("subscriptionType") != "free" or workspace.get("plan") != "FREE"
                or customer.get("isTrialing") is not False
                or customer.get("hasExhaustedFreePlan") is not False
                or customer.get("isUsageSubscriber") is not False
                or "defaultPaymentMethodId" not in customer
                or customer["defaultPaymentMethodId"] is not None):
            raise CloudError("cloud_free_entitlement_required")

    def verify_deployment(self, deployment_id, service_id):
        result = self._graphql("""query($id: String!) {
            deployment(id: $id) { id projectId environmentId serviceId }
        }""", {"id": deployment_id})
        if result.get("deployment") != {"id": deployment_id, "projectId": self.project_id,
                                        "environmentId": self.environment_id,
                                        "serviceId": service_id}:
            raise CloudError("cloud_host_mismatch")

    def create(self):
        # Free VMs have provider-enforced 2 vCPU/2 GB. The API has no resource
        # override input: do not invent one or silently select a paid template.
        result = self._graphql(
            "mutation($input: SandboxCreateInput!) { sandboxCreate(input: $input) { "
            + FIELDS + " } }", {"input": {"environmentId": self.environment_id,
                                           "networkIsolation": "ISOLATED",
                                           "idleTimeoutMinutes": 5}})
        sandbox = result.get("sandboxCreate") or {}
        return _identifier(sandbox.get("id"))

    def inspect(self, sandbox_id):
        result = self._graphql(
            "query($id: String!, $env: String!) { sandbox(id: $id, environmentId: $env) { "
            + FIELDS + " } }", {"id": _identifier(sandbox_id), "env": self.environment_id})
        sandbox = result.get("sandbox") or {}
        if (sandbox.get("id") != sandbox_id
                or sandbox.get("environmentId") != self.environment_id):
            raise CloudError("cloud_scope_mismatch")
        return sandbox

    def ready(self, sandbox_id):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            sandbox = self.inspect(sandbox_id)
            if (sandbox.get("networkIsolation") != "ISOLATED" or sandbox.get("domains") != []
                    or sandbox.get("idleTimeoutMinutes") != 5):
                raise CloudError("cloud_isolation_refused")
            if sandbox.get("status") == "RUNNING":
                return
            if sandbox.get("status") != "CREATING":
                raise CloudError("cloud_start_failed")
            time.sleep(5)
        raise CloudError("cloud_start_timeout")

    def destroy(self, sandbox_id):
        if self.inspect(sandbox_id).get("status") == "DESTROYED":
            return
        self._graphql(
            "mutation($id: String!, $env: String!) { "
            "sandboxDestroy(id: $id, environmentId: $env) { id } }",
            {"id": _identifier(sandbox_id), "env": self.environment_id})
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.inspect(sandbox_id).get("status") == "DESTROYED":
                self._sessions.pop(sandbox_id, None)
                return
            time.sleep(3)
        raise CloudError("cloud_cleanup_unconfirmed")

    def _gateway(self, sandbox_id, method, path, **kwargs):
        session = self._sessions.get(sandbox_id)
        if session is None or session[2] <= time.monotonic() + 80:
            data = self._request("POST", API + "/api/v1/shell-sessions",
                                 headers={"Project-Access-Token": self._project_token},
                                 json={"environmentId": self.environment_id,
                                       "instanceId": _identifier(sandbox_id),
                                       "kind": "sandbox", "scope": "shell"})
            if not isinstance(data, dict):
                raise CloudError("cloud_response_invalid")
            base = data.get("baseUrl", "")
            url = urlsplit(base)
            if (url.scheme != "https" or url.hostname != "ssh.railway.com"
                    or url.port not in {443, 2226, None} or url.username or url.password
                    or url.path not in {"", "/"} or url.query or url.fragment
                    or not isinstance(data.get("token"), str) or not data["token"]
                    or type(data.get("expiresInSec")) is not int
                    or not 90 <= data["expiresInSec"] <= 300):
                raise CloudError("cloud_gateway_refused")
            session = (base.rstrip("/"), data["token"],
                       time.monotonic() + data["expiresInSec"])
            self._sessions[sandbox_id] = session
        return self._request(method, session[0] + path,
                             headers={"Authorization": f"Bearer {session[1]}"}, **kwargs)

    def execute(self, sandbox_id, name, command, *, seconds, stdin=None):
        """A fixed trusted command; never retries an ambiguous start/stdin write."""
        _identifier(name)
        result = self._gateway(sandbox_id, "POST", "/http/exec", json={
            "command": command, "sessionName": name, "timeoutSec": seconds,
            "stdin": stdin is not None, "wait": False})
        if not isinstance(result, dict) or result.get("sessionName") != name:
            raise CloudError("cloud_execution_unknown")
        if stdin is not None:
            self._gateway(sandbox_id, "POST", f"/http/exec/{name}/stdin?close=true",
                          content=stdin)
        deadline = time.monotonic() + seconds + 10
        while time.monotonic() < deadline:
            result = self._gateway(sandbox_id, "GET", f"/http/exec/{name}?wait=true")
            if not isinstance(result, dict) or result.get("sessionName") != name:
                raise CloudError("cloud_execution_unknown")
            if result.get("running") is False:
                if result.get("exitCode") != 0 or result.get("timedOut") is not False:
                    raise CloudError("cloud_command_failed")
                # Replaying a completed named command with wait=true returns its
                # bounded output, without executing it again (documented API).
                output = self._gateway(sandbox_id, "POST", "/http/exec", json={
                    "command": command, "sessionName": name, "timeoutSec": seconds,
                    "stdin": stdin is not None, "wait": True, "maxOutputBytes": 524288})
                if (not isinstance(output, dict) or output.get("exitCode") != 0
                        or output.get("truncated") is not False
                        or output.get("timedOut") is not False
                        or not isinstance(output.get("stdout"), str)):
                    raise CloudError("cloud_output_invalid")
                return output["stdout"]
            if result.get("running") is not True:
                raise CloudError("cloud_execution_unknown")
        raise CloudError("cloud_execution_timeout")

    def stop_work(self, sandbox_id):
        result = self._gateway(sandbox_id, "GET", "/http/exec/work?wait=true")
        if not isinstance(result, dict):
            raise CloudError("cloud_execution_unknown")
        if result.get("running") is True:
            self._gateway(sandbox_id, "POST", "/http/exec/work/kill", json={"signal": "KILL"})
            result = self._gateway(sandbox_id, "GET", "/http/exec/work?wait=true")
        if result.get("running") is not False:
            raise CloudError("cloud_execution_unknown")
