"""Cloud admission, crash fencing, credential handoff and bounded evidence."""
import base64
import hashlib
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from oryveta_engine import cloud_supervisor as cloud
from oryveta_engine.railway import CloudError, Railway

PROJECT = "11111111-1111-4111-8111-111111111111"
ENV = "22222222-2222-4222-8222-222222222222"
WORKSPACE = "33333333-3333-4333-8333-333333333333"
SERVICE = "44444444-4444-4444-8444-444444444444"


def config():
    check = {"name": "regression", "argv": ["python", "example.py"], "stdin": "",
             "expected_json": {"correct": True}, "kind": "regression"}
    preserve = dict(check, name="preserve", kind="preserve")
    return {"schema_version": 1, "stage": "dev", "project_id": PROJECT,
            "railway_project_id": PROJECT, "railway_environment_id": ENV,
            "railway_workspace_id": WORKSPACE, "railway_service_id": SERVICE,
            "app_commit": "a" * 40, "runner_pull_ref": "python@sha256:" + "b" * 64,
            "groq_free_confirmed": True, "groq_zero_retention_confirmed": True,
            "max_run_seconds": 600, "poll_seconds": 30,
            "spec": {"schema_version": 1,
                     "model": {"provider": "groq", "name": "openai/gpt-oss-20b"},
                     "runner": {"image": "sha256:" + "c" * 64},
                     "read_paths": ["example.py"], "write_paths": ["example.py"],
                     "development_checks": [check], "acceptance_checks": [preserve]}}


def test_private_configuration_roundtrip_and_no_symlink_reads(tmp_path):
    path = tmp_path / "config"
    cloud.save_json(path, config())
    assert cloud.validate_config(json.loads(cloud.private_read(path))) == config()
    assert path.stat().st_mode & 0o777 == 0o600
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(CloudError, match="private_file"):
        cloud.private_read(link)
    path.chmod(0o644)
    with pytest.raises(CloudError, match="private_file"):
        cloud.private_read(path)


@pytest.mark.parametrize("change", [
    {"schema_version": True}, {"stage": "preview"}, {"groq_free_confirmed": False},
    {"groq_zero_retention_confirmed": False}, {"groq_zero_retention_confirmed": "yes"},
    {"project_id": "bad"}, {"app_commit": "main"}, {"runner_pull_ref": "python:latest"},
    {"max_run_seconds": 1801}, {"poll_seconds": 1}, {"unknown": True},
])
def test_invalid_policy_cannot_reach_cloud(change):
    with pytest.raises(CloudError):
        cloud.validate_config(dict(config(), **change))


def test_bootstrap_preserves_rotated_credentials(tmp_path):
    payload = {"config": config(), "credentials": {
        "supabase_url": "https://" + "a" * 20 + ".supabase.co",
        "publishable_key": "public", "project_id": PROJECT, "refresh_token": "initial"},
        "groq_key": "synthetic-groq-key-1234567890",
        "railway_project_token": "project-token-1234567890",
        "railway_workspace_token": "workspace-token-1234567890"}
    cloud.bootstrap(tmp_path, json.dumps(payload))
    credentials = cloud.WorkerCredentials.load(tmp_path / "credentials.json")
    credentials.record_session("rotated-access", "rotated-refresh", time.time() + 3600)
    cloud.bootstrap(tmp_path, "old invalid bootstrap")
    assert cloud.WorkerCredentials.load(tmp_path / "credentials.json").refresh_token == "rotated-refresh"
    assert cloud.private_read(tmp_path / "groq.key") == payload["groq_key"].encode()


def entitlement():
    return {"project": {"id": PROJECT, "subscriptionType": "free", "workspace": {
        "id": WORKSPACE, "plan": "FREE", "customer": {
            "isTrialing": False, "hasExhaustedFreePlan": False,
            "isUsageSubscriber": False, "defaultPaymentMethodId": None}}},
        "environment": {"id": ENV, "projectId": PROJECT}}


def railway(handler):
    return Railway("project-secret", "workspace-secret", PROJECT, ENV, WORKSPACE,
                   transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("field,value", [("isTrialing", True), ("hasExhaustedFreePlan", True),
                                          ("isUsageSubscriber", True),
                                          ("defaultPaymentMethodId", "payment"),
                                          ("isTrialing", None)])
def test_free_gate_rejects_trial_exhaustion_paid_or_unknown(field, value):
    body = entitlement()
    body["project"]["workspace"]["customer"][field] = value
    calls = []
    def handler(request):
        calls.append(json.loads(request.content)["query"])
        result = ({"projectToken": {"projectId": PROJECT, "environmentId": ENV}}
                  if "projectToken" in calls[-1] else body)
        return httpx.Response(200, json={"data": result})
    client = railway(handler)
    with pytest.raises(CloudError, match="free_entitlement"):
        client.admit()
    assert not any("mutation" in query for query in calls)
    client.close()


def test_workspace_token_never_reaches_vm_api():
    def handler(request):
        query = json.loads(request.content)["query"]
        if "projectToken" in query:
            assert request.headers.get("Project-Access-Token") == "project-secret"
            assert "Authorization" not in request.headers
            data = {"projectToken": {"projectId": PROJECT, "environmentId": ENV}}
        else:
            assert request.headers["Authorization"] == "Bearer workspace-secret"
            assert "Project-Access-Token" not in request.headers
            data = entitlement()
        return httpx.Response(200, json={"data": data})
    client = railway(handler)
    client.admit()
    client.close()


@pytest.mark.parametrize("status", [302, 401, 402, 429, 500])
def test_provider_errors_never_echo_secrets_or_retry(status):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, text="project-secret workspace-secret")
    client = railway(handler)
    with pytest.raises(CloudError) as error:
        client.admit()
    assert "secret" not in str(error.value)
    assert len(calls) == 1
    client.close()


def test_gateway_redirect_cannot_receive_session_token():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"baseUrl": "https://attacker.example",
                                       "token": "secret", "expiresInSec": 300})
    client = railway(handler)
    with pytest.raises(CloudError, match="gateway_refused"):
        client.execute("owned", "work", "trusted", seconds=30)
    assert calls == ["https://backboard.railway.com/api/v1/shell-sessions"]
    client.close()


def test_exec_waits_and_retrieves_completed_output_without_reexecuting():
    events = []
    def handler(request):
        events.append((request.method, request.url.path))
        if request.url.path == "/api/v1/shell-sessions":
            return httpx.Response(200, json={"baseUrl": "https://ssh.railway.com:2226",
                                           "token": "session", "expiresInSec": 300})
        if request.url.path.endswith("stdin"):
            assert request.content == b"private-payload"
            return httpx.Response(204)
        if request.method == "GET":
            return httpx.Response(200, json={"sessionName": "work", "running": False,
                                           "exitCode": 0, "timedOut": False})
        body = json.loads(request.content)
        if body["wait"]:
            return httpx.Response(200, json={"sessionName": "work", "exitCode": 0,
                                           "stdout": "bounded result", "stderr": "",
                                           "truncated": False, "timedOut": False})
        return httpx.Response(202, json={"sessionName": "work", "running": True})
    client = railway(handler)
    assert client.execute("owned", "work", "trusted", seconds=30,
                          stdin=b"private-payload") == "bounded result"
    assert events.count(("POST", "/http/exec/work/stdin")) == 1
    client.close()


class Remote:
    def __init__(self):
        self.created = 0
        self.destroyed = []
        self.payload = None
        self.result = {"worked": True, "status": "awaiting_approval", "error_code": None}
        self.evidence = b"private run evidence"
        self.complete = True
        self.fail_create = False
        self.fail_export = False
        self.fail_destroy = False

    def admit(self):
        return None

    def create(self):
        self.created += 1
        if self.fail_create:
            raise CloudError("cloud_transport_failed")
        return "owned"

    def ready(self, identifier):
        return None

    def execute(self, identifier, name, command, *, seconds, stdin=None):
        if name == "receive":
            self.payload = json.loads(stdin)
        if name == "work":
            return json.dumps(self.result)
        if name == "evidence-info":
            if self.fail_export:
                raise CloudError("cloud_transport_failed")
            return json.dumps({"size": len(self.evidence), "complete": self.complete,
                               "sha256": hashlib.sha256(self.evidence).hexdigest()})
        if name.startswith("chunk-"):
            offset = int(name.removeprefix("chunk-"))
            return base64.b64encode(self.evidence[offset:offset + cloud.CHUNK_SIZE]).decode()
        return ""

    def stop_work(self, identifier):
        return None

    def destroy(self, identifier):
        self.destroyed.append(identifier)
        if self.fail_destroy:
            raise CloudError("cloud_transport_failed")


def supervisor(tmp_path):
    remote = Remote()
    client = Mock()
    client.rpc.return_value = True
    client.access_token.return_value = "short-lived-access"
    client.credentials = SimpleNamespace(
        supabase_url="https://" + "a" * 20 + ".supabase.co",
        publishable_key="public", expires_at=time.time() + 3600,
        refresh_token="must-never-transfer")
    cloud.private_write(tmp_path / "groq.key", b"synthetic-groq-key-1234567890")
    return cloud.Supervisor(config(), tmp_path, client, remote)


def test_no_demand_allocates_no_vm(tmp_path):
    service = supervisor(tmp_path)
    service.client.rpc.return_value = False
    assert service.once() is False
    assert service.railway.created == 0
    assert not service.journal.exists()


def test_short_lived_handoff_retains_evidence_then_destroys_owned_vm(tmp_path):
    service = supervisor(tmp_path)
    assert service.once() is True
    payload = service.railway.payload
    assert payload["access_token"] == "short-lived-access"
    assert "refresh_token" not in payload
    assert "railway_project_token" not in payload
    assert service.railway.destroyed == ["owned"]
    assert not service.journal.exists()
    archive = next(tmp_path.glob("evidence-*.tar.gz"))
    assert cloud.private_read(archive) == service.railway.evidence


def test_ambiguous_creation_fences_restart_without_guessing_ownership(tmp_path):
    service = supervisor(tmp_path)
    service.railway.fail_create = True
    with pytest.raises(CloudError, match="transport_failed"):
        service.once()
    assert json.loads(cloud.private_read(service.journal))["sandbox_id"] is None
    with pytest.raises(CloudError, match="recovery_required"):
        service.once()
    with pytest.raises(CloudError, match="creation_unresolved"):
        service.recover()
    assert service.railway.created == 1
    assert service.railway.destroyed == []


@pytest.mark.parametrize("failure,code", [("fail_export", "evidence_unavailable"),
                                          ("fail_destroy", "cleanup_unconfirmed")])
def test_cleanup_failure_fences_new_admission(tmp_path, failure, code):
    service = supervisor(tmp_path)
    setattr(service.railway, failure, True)
    with pytest.raises(CloudError, match=code):
        service.once()
    assert service.railway.destroyed == ["owned"]
    with pytest.raises(CloudError, match="recovery_required"):
        service.once()
    assert service.railway.created == 1


def test_insufficient_session_lifetime_cannot_reach_worker(tmp_path):
    service = supervisor(tmp_path)
    service.client.credentials.expires_at = time.time() + 100
    with pytest.raises(CloudError, match="session_too_short"):
        service.once()
    assert service.railway.payload is None
    assert service.railway.destroyed == ["owned"]


def test_model_quota_is_failure_not_success_or_fallback(tmp_path):
    service = supervisor(tmp_path)
    service.railway.result = {"worked": True, "status": "failed", "error_code": "model_quota"}
    with pytest.raises(CloudError, match="model_quota"):
        service.once()
    assert service.railway.destroyed == ["owned"]
    assert next(tmp_path.glob("evidence-*.tar.gz")).exists()


def test_host_guard_refuses_local_fallback(monkeypatch):
    monkeypatch.setattr(cloud.platform, "system", lambda: "Darwin")
    with pytest.raises(CloudError, match="cloud_host_required"):
        cloud.host_guard(config())


def test_health_only_exposes_bounded_readiness(tmp_path):
    service = supervisor(tmp_path)
    server = cloud.health_server(service, 0)
    try:
        with httpx.Client(trust_env=False) as client:
            origin = f"http://127.0.0.1:{server.server_port}"
            response = client.get(origin + "/healthz")
            assert response.status_code == 503
            assert response.json() == {"status": "starting", "reason": "startup"}
            service.health = {"status": "ready", "reason": "available"}
            assert client.get(origin + "/healthz").status_code == 200
            assert client.get(origin + "/private").status_code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_known_creation_recovery_destroys_only_journaled_vm(tmp_path):
    service = supervisor(tmp_path)
    cloud.save_json(service.journal, {"phase": "preparing", "sandbox_id": "owned",
                                     "run_id": "a" * 32, "environment_id": ENV})
    service.recover()
    assert service.railway.destroyed == ["owned"]
    assert service.railway.created == 0
    assert not service.journal.exists()


def test_recovery_refuses_state_from_another_environment(tmp_path):
    service = supervisor(tmp_path)
    cloud.save_json(service.journal, {"phase": "preparing", "sandbox_id": "unrelated",
                                     "run_id": "a" * 32, "environment_id": PROJECT})
    with pytest.raises(CloudError, match="creation_unresolved"):
        service.recover()
    assert service.railway.destroyed == []


def test_no_archive_capacity_does_not_claim_or_create(tmp_path, monkeypatch):
    service = supervisor(tmp_path)
    monkeypatch.setattr(cloud.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(CloudError, match="evidence_capacity"):
        service.once()
    assert service.railway.created == 0
    assert not service.journal.exists()


def test_changed_archive_bytes_block_admission_but_still_destroy_vm(tmp_path):
    service = supervisor(tmp_path)
    execute = service.railway.execute
    def corrupted(identifier, name, command, **kwargs):
        result = execute(identifier, name, command, **kwargs)
        if name.startswith("chunk-"):
            return base64.b64encode(b"x" * len(service.railway.evidence)).decode()
        return result
    service.railway.execute = corrupted
    with pytest.raises(CloudError, match="evidence_unavailable"):
        service.once()
    assert service.blocked.exists()
    assert service.railway.destroyed == ["owned"]
    assert not list(tmp_path.glob("evidence-*.tar.gz"))


@pytest.mark.parametrize("reply", [
    {"data": {}, "errors": [{"message": "secret"}]}, {"data": None}, [],
])
def test_partial_graphql_results_are_not_authority(reply):
    client = railway(lambda _: httpx.Response(200, json=reply))
    try:
        with pytest.raises(CloudError, match="api_refused"):
            client.admit()
    finally:
        client.close()


def test_scope_mismatch_refuses_entitlement_query():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"data": {"projectToken": {
            "projectId": PROJECT, "environmentId": WORKSPACE}}})
    client = railway(handler)
    try:
        with pytest.raises(CloudError, match="scope_mismatch"):
            client.admit()
        assert len(calls) == 1
    finally:
        client.close()


@pytest.mark.parametrize("exit_code,truncated,timed_out", [
    (1, False, False), (0, True, False), (0, False, True),
])
def test_incomplete_remote_execution_is_not_success(exit_code, truncated, timed_out):
    def handler(request):
        if request.url.path == "/api/v1/shell-sessions":
            return httpx.Response(200, json={"baseUrl": "https://ssh.railway.com:2226",
                                           "token": "session", "expiresInSec": 300})
        if request.method == "GET":
            return httpx.Response(200, json={"sessionName": "work", "running": False,
                                           "exitCode": exit_code, "timedOut": timed_out})
        if json.loads(request.content)["wait"]:
            return httpx.Response(200, json={"exitCode": exit_code, "stdout": "secret",
                                           "truncated": truncated, "timedOut": timed_out})
        return httpx.Response(202, json={"sessionName": "work", "running": True})
    client = railway(handler)
    try:
        with pytest.raises(CloudError) as error:
            client.execute("owned", "work", "trusted", seconds=30)
        assert "secret" not in str(error.value)
    finally:
        client.close()


def test_claim_race_with_no_work_is_not_a_deployment_failure(tmp_path):
    service = supervisor(tmp_path)
    service.railway.result = {"worked": False, "status": None, "error_code": None}
    assert service.once() is False
    assert service.railway.destroyed == ["owned"]
    assert not service.blocked.exists()


def test_incomplete_evidence_is_retained_but_fences_new_work(tmp_path):
    service = supervisor(tmp_path)
    service.railway.complete = False
    with pytest.raises(CloudError, match="evidence_incomplete"):
        service.once()
    assert next(tmp_path.glob("evidence-*.tar.gz")).exists()
    assert service.railway.destroyed == ["owned"]
    with pytest.raises(CloudError, match="recovery_required"):
        service.once()


def test_remote_control_plane_failure_stops_admission(tmp_path):
    service = supervisor(tmp_path)
    service.railway.result = {
        "worked": False, "status": None, "error_code": "control_plane_unavailable"}
    with pytest.raises(CloudError, match="control_plane_unavailable"):
        service.once()
    assert service.blocked.exists()
    assert service.railway.destroyed == ["owned"]


def test_human_approval_before_worker_readback_keeps_service_available(tmp_path):
    service = supervisor(tmp_path)
    # decide_evolve_work can approve after finish_evolve_run releases the
    # lease but before the worker reads its final row back from Supabase.
    service.railway.result = {"worked": True, "status": "succeeded", "error_code": None}
    assert service.once() is True
    assert service.railway.destroyed == ["owned"]
    assert not service.blocked.exists()


def test_multi_project_v2_config_and_demand(tmp_path):
    v2 = dict(config())
    v2["schema_version"] = 2
    v2["multi_project"] = True
    v2.pop("project_id")
    assert cloud.validate_config(v2)["multi_project"] is True
    v2_invalid = dict(v2, multi_project=False)
    with pytest.raises(CloudError):
        cloud.validate_config(v2_invalid)
    service = supervisor(tmp_path)
    service.config = v2
    service.client.rpc = lambda name, _p: PROJECT if name == "next_pending_evolve_project" else False
    assert service.demand() is True
    assert service._active_project_id == PROJECT
    service.client.rpc = lambda _name, _p: None
    assert service.demand() is False

