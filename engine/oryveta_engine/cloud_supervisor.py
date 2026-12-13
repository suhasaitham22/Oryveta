"""One project, one disposable Railway VM, and the existing Supabase queue.

No local workload execution. A persistent journal fences ambiguous creation or
cleanup across restarts. Only a known owned VM can be recovered; discovering a
VM by list difference is deliberately forbidden. Public health has no secrets.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4

from .cloud_model import checked_api_key, read_api_key
from .coding_config import parse_spec
from .coding_contract import GROQ_PROVIDER, strict_json
from .factory_runtime import FactoryRuntimeClient, WorkerCredentials
from .factory_service import (
    DEFAULT_CREDENTIALS, bootstrap_credentials, prepare_directory, session_lock,
)
from .railway import CloudError, Railway

ROOT = DEFAULT_CREDENTIALS.parent
VM_COMMAND = ("runuser -u oryveta -- /opt/oryveta/venv/bin/python "
              "-m oryveta_engine.cloud_worker ")
ARCHIVE_LIMIT = 32 * 1024 * 1024
CHUNK_SIZE = 256 * 1024
STOP_CODES = frozenset({"model_quota", "model_credentials", "model_unavailable", "model_changed",
                        "provider_contract", "worker_credentials_rejected", "run_status_unreadable"})


def private_read(path: Path, limit=256 * 1024) -> bytes:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise CloudError("cloud_private_file_required")
            content = handle.read(limit + 1)
            if len(content) > limit:
                raise CloudError("cloud_private_file_required")
            return content
    except OSError:
        raise CloudError("cloud_private_file_required") from None


def private_write(path: Path, payload: bytes):
    temporary = path.with_name(".write-" + uuid4().hex)
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def save_json(path, payload):
    private_write(path, json.dumps(payload, allow_nan=False).encode())


def validate_config(data):
    base_required = {
        "schema_version", "stage", "railway_project_id",
        "railway_environment_id", "railway_workspace_id", "railway_service_id",
        "app_commit", "runner_pull_ref", "spec", "groq_free_confirmed",
        "groq_zero_retention_confirmed", "max_run_seconds", "poll_seconds",
    }
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int:
        raise CloudError("cloud_config_invalid")
    schema_version = data["schema_version"]
    if schema_version == 1:
        required = base_required | {"project_id"}
        if set(data) != required:
            raise CloudError("cloud_config_invalid")
    elif schema_version == 2:
        required = base_required | {"multi_project"}
        if set(data) - (required | {"project_id"}) or required - set(data):
            raise CloudError("cloud_config_invalid")
        if data["multi_project"] is not True:
            raise CloudError("cloud_config_invalid")
    else:
        raise CloudError("cloud_config_invalid")
    if (data["stage"] not in {"dev", "production"}
            or data["groq_free_confirmed"] is not True
            or data["groq_zero_retention_confirmed"] is not True):
        raise CloudError("cloud_policy_refused")
    try:
        uuid_fields = ("railway_project_id", "railway_environment_id",
                       "railway_workspace_id", "railway_service_id")
        if "project_id" in data and data["project_id"] is not None:
            uuid_fields = ("project_id",) + uuid_fields
        for key in uuid_fields:
            if str(UUID(data[key])) != data[key]:
                raise ValueError()
        if not re.fullmatch(r"[0-9a-f]{40}", data["app_commit"]):
            raise ValueError()
        if not re.fullmatch(r"[a-z0-9][a-z0-9./_-]{1,200}@sha256:[0-9a-f]{64}",
                            data["runner_pull_ref"]):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise CloudError("cloud_config_invalid") from None
    if (type(data["max_run_seconds"]) is not int or not 60 <= data["max_run_seconds"] <= 1800
            or type(data["poll_seconds"]) is not int or not 30 <= data["poll_seconds"] <= 300):
        raise CloudError("cloud_config_invalid")
    spec = parse_spec(data["spec"])
    if (spec.model.provider != GROQ_PROVIDER or spec.runner.docker_context != "default"
            or spec.runner.memory_mb > 1024 or spec.runner.cpus > 2):
        raise CloudError("cloud_config_invalid")
    return data


def bootstrap(root: Path, payload: str | None):
    """A protected platform variable initializes files once, never on restart."""
    if (root / "cloud.json").exists() or not payload:
        return
    if len(payload.encode()) > 256 * 1024:
        raise CloudError("cloud_bootstrap_invalid")
    data = strict_json(payload.encode())
    if not isinstance(data, dict) or set(data) != {
            "config", "credentials", "groq_key", "railway_project_token", "railway_workspace_token"}:
        raise CloudError("cloud_bootstrap_invalid")
    config = validate_config(data["config"])
    key = checked_api_key(data["groq_key"])
    for name in ("railway_project_token", "railway_workspace_token"):
        if not isinstance(data[name], str) or not re.fullmatch(r"[A-Za-z0-9_.-]{20,4096}", data[name]):
            raise CloudError("cloud_bootstrap_invalid")
    bootstrap_credentials(root / "credentials.json", json.dumps(data["credentials"]))
    private_write(root / "groq.key", key.encode())
    for name in ("railway_project_token", "railway_workspace_token"):
        private_write(root / name, data[name].encode())
    # The final file is the initialized marker. Rotated credentials are never
    # overwritten by a stale platform bootstrap secret.
    save_json(root / "cloud.json", config)


def host_guard(config):
    # Operational admission, not cryptographic host attestation.
    if platform.system() != "Linux" or platform.machine() not in {"x86_64", "amd64"}:
        raise CloudError("cloud_host_required")
    for key, field in (("RAILWAY_PROJECT_ID", "railway_project_id"),
                       ("RAILWAY_ENVIRONMENT_ID", "railway_environment_id"),
                       ("RAILWAY_SERVICE_ID", "railway_service_id"),
                       ("RAILWAY_GIT_COMMIT_SHA", "app_commit")):
        if os.environ.get(key) != config[field]:
            raise CloudError("cloud_host_mismatch")
    if not os.environ.get("RAILWAY_DEPLOYMENT_ID"):
        raise CloudError("cloud_host_required")


class Supervisor:
    def __init__(self, config, root, client, railway):
        self.config, self.root, self.client, self.railway = config, root, client, railway
        self.journal = root / "active.json"
        self.blocked = root / "blocked.json"
        self.health = {"status": "starting", "reason": "startup"}
        self.stopping = threading.Event()
        self._active_project_id = None

    def demand(self):
        if self.config.get("multi_project"):
            project_id = self.client.rpc("next_pending_evolve_project", {})
            if project_id is None:
                self._active_project_id = None
                return False
            if not isinstance(project_id, str) or not project_id:
                raise CloudError("cloud_demand_invalid")
            self._active_project_id = project_id
            return True
        pending = self.client.rpc("evolve_work_pending", {"p_project_id": self.config["project_id"]})
        if type(pending) is not bool:
            raise CloudError("cloud_demand_invalid")
        self._active_project_id = self.config["project_id"] if pending else None
        return pending

    def export(self, sandbox_id, run_id):
        metadata = strict_json(self.railway.execute(
            sandbox_id, "evidence-info", VM_COMMAND + "evidence-info", seconds=120))
        if (not isinstance(metadata, dict) or type(metadata.get("size")) is not int
                or not 0 < metadata["size"] <= ARCHIVE_LIMIT
                or type(metadata.get("complete")) is not bool
                or not isinstance(metadata.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", metadata["sha256"])):
            raise CloudError("cloud_evidence_invalid")
        path = self.root / ("evidence-" + run_id + ".tar.gz")
        partial = path.with_name("." + path.name + "." + uuid4().hex + ".partial")
        digest = hashlib.sha256()
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            for offset in range(0, metadata["size"], CHUNK_SIZE):
                value = self.railway.execute(sandbox_id, f"chunk-{offset}",
                                            VM_COMMAND + f"evidence-chunk --offset {offset}",
                                            seconds=30)
                try:
                    chunk = base64.b64decode(value.strip(), validate=True)
                except ValueError:
                    raise CloudError("cloud_evidence_invalid") from None
                if len(chunk) != min(CHUNK_SIZE, metadata["size"] - offset):
                    raise CloudError("cloud_evidence_invalid")
                handle.write(chunk)
                digest.update(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if digest.hexdigest() != metadata["sha256"]:
            raise CloudError("cloud_evidence_invalid")
        os.replace(partial, path)
        if not metadata["complete"]:
            raise CloudError("cloud_evidence_incomplete")

    def recover(self):
        """Explicit operator recovery only; never guess an unknown create result."""
        state = strict_json(private_read(self.journal))
        if (not isinstance(state, dict) or state.get("environment_id") != self.config[
                "railway_environment_id"] or not state.get("sandbox_id")):
            raise CloudError("cloud_creation_unresolved")
        self.cleanup(state)
        # A prior blocked marker remains: the operator must resolve its cause
        # before removing it and starting admission again.

    def cleanup(self, state):
        failure = None
        if state["phase"] == "running":
            try:
                self.railway.stop_work(state["sandbox_id"])
                self.export(state["sandbox_id"], state["run_id"])
            except Exception as exception:
                failure = CloudError("cloud_evidence_incomplete" if isinstance(exception, CloudError)
                                     and str(exception) == "cloud_evidence_incomplete"
                                     else "cloud_evidence_unavailable")
        try:
            self.railway.destroy(state["sandbox_id"])
        except Exception:
            raise CloudError("cloud_cleanup_unconfirmed") from None
        if failure:
            save_json(self.blocked, {"reason": str(failure)})
            raise failure
        self.journal.unlink()

    def once(self):
        if self.blocked.exists() or self.journal.exists():
            raise CloudError("cloud_recovery_required")
        if not self.demand():
            return False
        if shutil.disk_usage(self.root).free < 2 * ARCHIVE_LIMIT:
            raise CloudError("cloud_evidence_capacity")
        self.railway.admit()
        state = {"phase": "creating", "sandbox_id": None, "run_id": uuid4().hex,
                 "environment_id": self.config["railway_environment_id"]}
        save_json(self.journal, state)
        # No retry after this call: the provider has no create idempotency key.
        state["sandbox_id"] = self.railway.create()
        state["phase"] = "preparing"
        save_json(self.journal, state)
        try:
            self.railway.ready(state["sandbox_id"])
            commit = self.config["app_commit"]  # already strictly validated hex
            command = (
                "set -eu; test \"$(id -u)\" = 0; "
                "command -v git >/dev/null || (apt-get update -qq && apt-get install -y -qq git); "
                "mkdir -p /opt/oryveta; cd /opt/oryveta; git init -q; "
                "git remote add origin https://github.com/suhasaitham22/Oryveta.git; "
                f"git fetch -q --depth=1 origin {commit}; git checkout -q --detach FETCH_HEAD; "
                f"test \"$(git rev-parse HEAD)\" = {commit}; "
                "bash deploy/cloud-bootstrap.sh >/var/log/oryveta-bootstrap.log 2>&1")
            self.railway.execute(state["sandbox_id"], "bootstrap", command, seconds=600)
            # Refresh centrally, then transfer only the short-lived access token.
            token = self.client.access_token(force_refresh=True)
            credentials = self.client.credentials
            if credentials.expires_at - time.time() < self.config["max_run_seconds"] + 900:
                raise CloudError("cloud_session_too_short")
            target_project_id = self._active_project_id or self.config["project_id"]
            payload = {"schema_version": 1, "project_id": target_project_id,
                       "supabase_url": credentials.supabase_url,
                       "publishable_key": credentials.publishable_key,
                       "access_token": token, "expires_at": credentials.expires_at,
                       "model_key": read_api_key(str(self.root / "groq.key")),
                       "config": self.config["spec"],
                       "runner_pull_ref": self.config["runner_pull_ref"],
                       "max_run_seconds": self.config["max_run_seconds"]}
            self.railway.execute(state["sandbox_id"], "receive", VM_COMMAND + "receive",
                                 seconds=720, stdin=json.dumps(payload).encode())
            state["phase"] = "running"
            save_json(self.journal, state)
            result = strict_json(self.railway.execute(
                state["sandbox_id"], "work", VM_COMMAND + "run",
                seconds=self.config["max_run_seconds"] + 60))
            if (not isinstance(result, dict) or type(result.get("worked")) is not bool
                    or (result["worked"] and result.get("status") not in {
                        "awaiting_approval", "succeeded", "failed", "cancelled", "unknown"})
                    or (not result["worked"] and result.get("status") is not None)
                    or (result.get("error_code") is not None and not re.fullmatch(
                        r"[a-z][a-z0-9_]{2,47}", str(result["error_code"])))):
                raise CloudError("cloud_worker_result_invalid")
            if (result.get("error_code") in STOP_CODES
                    or (not result["worked"] and result.get("error_code"))):
                save_json(self.blocked, {"reason": result["error_code"]})
                raise CloudError(result["error_code"])
            return result["worked"]
        finally:
            self.cleanup(state)

    def serve(self):
        self.railway.admit()
        self.railway.verify_deployment(os.environ["RAILWAY_DEPLOYMENT_ID"],
                                       self.config["railway_service_id"])
        # Demand RPC proves registration and migration before reporting ready.
        self.demand()
        while not self.stopping.is_set():
            self.health = {"status": "ready", "reason": "available"}
            self.once()
            self.stopping.wait(self.config["poll_seconds"])


def health_server(supervisor, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/healthz":
                self.send_error(404)
                return
            payload = json.dumps(supervisor.health).encode()
            self.send_response(200 if supervisor.health["status"] == "ready" else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            return

    # Public readiness only; no operations, identities, paths or credentials.
    server = ThreadingHTTPServer(("", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args(argv)
    railway = server = supervisor = None
    try:
        if platform.system() != "Linux" or not os.environ.get("RAILWAY_DEPLOYMENT_ID"):
            raise CloudError("cloud_host_required")
        prepare_directory(DEFAULT_CREDENTIALS)
        with session_lock(ROOT):
            bootstrap(ROOT, os.environ.pop("ORYVETA_CLOUD_BOOTSTRAP", None))
            config = validate_config(strict_json(private_read(ROOT / "cloud.json")))
            host_guard(config)
            read_api_key(str(ROOT / "groq.key"))
            credentials = WorkerCredentials.load(DEFAULT_CREDENTIALS)
            project_ok = (credentials.project_id == config.get("project_id")
                          if not config.get("multi_project")
                          else credentials.project_id in {None, "", config.get("project_id")})
            if (credentials.session_kind != "refreshable" or not project_ok
                    or not re.fullmatch(r"https://[a-z0-9]{20}\.supabase\.co",
                                        credentials.supabase_url)):
                raise CloudError("cloud_credentials_invalid")
            railway = Railway(private_read(ROOT / "railway_project_token", 4096).decode(),
                              private_read(ROOT / "railway_workspace_token", 4096).decode(),
                              config["railway_project_id"], config["railway_environment_id"],
                              config["railway_workspace_id"])
            with FactoryRuntimeClient(credentials) as client:
                supervisor = Supervisor(config, ROOT, client, railway)
                if args.recover:
                    supervisor.recover()
                    print('{"status":"recovered"}')
                    return 0
                server = health_server(supervisor, int(os.environ.get("PORT", "8000")))
                def stop(*_):
                    supervisor.stopping.set()
                    raise KeyboardInterrupt
                signal.signal(signal.SIGTERM, stop)
                signal.signal(signal.SIGINT, stop)
                supervisor.serve()
        return 0
    except (Exception, KeyboardInterrupt) as exception:
        reason = str(exception) if isinstance(exception, CloudError) else "cloud_worker_blocked"
        if supervisor is not None:
            supervisor.health = {"status": "blocked", "reason": reason}
            save_json(supervisor.blocked, {"reason": reason})
        print(json.dumps({"status": "blocked", "reason": reason}), flush=True)
        return 1
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if railway is not None:
            railway.close()


if __name__ == "__main__":
    raise SystemExit(main())
