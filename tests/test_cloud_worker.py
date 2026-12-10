"""Consumer-visible guarantees of the cloud VM entrypoint.

Every case runs in a temporary private root with no Docker daemon, no Supabase,
no Groq account and no root privilege: the Docker proof and the reviewed Evolve
worker are replaced at the two seams that reach them, so what is under test is
this module's own admission, isolation, one-attempt and export decisions. The
live handover is exercised against a provisioned cloud host in CI, which is the
only place a real daemon and a real session exist.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import sys
import tarfile
import time

import pytest

from oryveta_engine import cloud_worker
from oryveta_engine.cloud_worker import CloudWorkerRefused
from oryveta_engine.coding_contract import CodingError
from oryveta_engine.factory_runtime import SESSION_ACCESS_ONLY, WorkerCredentials

IMAGE_ID = "sha256:" + "ab" * 32
PULL_REF = "ghcr.io/oryveta/evolve-runner@sha256:" + "cd" * 32
PROJECT = "44444444-4444-4444-8444-444444444444"
RUN = "11111111-1111-4111-8111-111111111111"
SUPABASE = "https://aaaaaaaaaaaaaaaaaaaa.supabase.co"
PUBLISHABLE = "sb_publishable_" + "k" * 32
# Opaque by contract, and exactly the shape the cloud CI fixture uses.
ACCESS_TOKEN = "synthetic-access-token"
MODEL_KEY = "gsk-" + "0" * 40
MAX_RUN = 900


def configuration() -> dict:
    """One reviewed hosted-Groq operator configuration this deployment runs."""
    return {
        "schema_version": 1,
        "model": {"provider": "groq", "name": "openai/gpt-oss-20b"},
        "runner": {"image": IMAGE_ID},
        "read_paths": ["main.py", "tests/test_main.py"],
        "write_paths": ["main.py"],
        "development_checks": [{
            "name": "reproducer", "argv": ["python", "-m", "pytest", "-q"], "stdin": "",
            "expected_json": {"passed": True}, "kind": "regression"}],
        "acceptance_checks": [{
            "name": "preserve-existing", "argv": ["python", "-m", "pytest", "-q"], "stdin": "",
            "expected_json": {"passed": True}, "kind": "preserve"}],
    }


def payload(**overrides) -> dict:
    body = {
        "schema_version": 1,
        "project_id": PROJECT,
        "supabase_url": SUPABASE,
        "publishable_key": PUBLISHABLE,
        "access_token": ACCESS_TOKEN,
        "expires_at": int(time.time()) + 3600,
        "model_key": MODEL_KEY,
        "config": configuration(),
        "runner_pull_ref": PULL_REF,
        "max_run_seconds": MAX_RUN,
    }
    body.update(overrides)
    return body


def encoded(body: dict) -> bytes:
    return json.dumps(body).encode("utf-8")


def jwt(claims: dict) -> str:
    """A JWT-shaped token, built here so no key-shaped literal is committed."""
    segment = base64.urlsafe_b64encode(
        json.dumps(claims).encode("utf-8")).decode("ascii").rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{segment}.unverified-signature"


@pytest.fixture
def host(monkeypatch):
    """A Linux host running this entrypoint as its own unprivileged account.

    The entrypoint deliberately rewrites `HOME` and clears Docker's ambient
    endpoint variables, so every name it touches is registered here and
    restored afterwards instead of leaking into the rest of the suite.
    """
    monkeypatch.setattr(cloud_worker.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cloud_worker.os, "geteuid", lambda: 1000)
    for name in ("HOME", "DOCKER_CONFIG", "DOCKER_HOST", "DOCKER_CONTEXT",
                 "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH", cloud_worker.GROQ_KEY_FILE_ENV):
        monkeypatch.setenv(name, os.environ.get(name, ""))
    return None


@pytest.fixture
def provisioned(monkeypatch):
    """Record every image proof this module asks for, without a daemon."""
    calls: list[tuple[str, str]] = []

    def provision(spec, pull_ref):
        calls.append((spec.runner.image, pull_ref))
        return {"image_id": spec.runner.image, "daemon_arch": "amd64", "daemon_os": "linux"}

    monkeypatch.setattr(cloud_worker, "provision_runner", provision)
    return calls


# -- admission ---------------------------------------------------------------


REFUSALS = [
    ("unknown field", {"extra": 1}, "payload_invalid"),
    ("wrong version", {"schema_version": 2}, "payload_invalid"),
    ("non-uuid project", {"project_id": "not-a-uuid"}, "payload_invalid"),
    ("uppercase project", {"project_id": PROJECT.upper()}, "payload_invalid"),
    ("plain http backend", {"supabase_url": "http://aaaaaaaaaaaaaaaaaaaa.supabase.co"},
     "payload_invalid"),
    ("foreign backend", {"supabase_url": "https://evil.example.com"}, "payload_invalid"),
    ("backend with a path", {"supabase_url": SUPABASE + "/rest/v1"}, "payload_invalid"),
    ("backend with credentials", {"supabase_url": "https://a:b@aaaaaaaaaaaaaaaaaaaa.supabase.co"},
     "payload_invalid"),
    ("short run bound", {"max_run_seconds": 30}, "payload_invalid"),
    ("long run bound", {"max_run_seconds": 3600}, "payload_invalid"),
    ("fractional run bound", {"max_run_seconds": 900.0}, "payload_invalid"),
    ("boolean run bound", {"max_run_seconds": True}, "payload_invalid"),
    ("tagged runner reference", {"runner_pull_ref": "ghcr.io/oryveta/evolve-runner:1.2.3"},
     "payload_invalid"),
    ("unpinned runner reference", {"runner_pull_ref": "ghcr.io/oryveta/evolve-runner"},
     "payload_invalid"),
    ("short model key", {"model_key": "too-short"}, "model_credentials"),
    ("non-string model key", {"model_key": 1234}, "model_credentials"),
    ("secret backend key", {"publishable_key": "sb_secret_" + "k" * 32},
     "privileged_credential"),
    ("personal access key", {"publishable_key": "sbp_" + "k" * 32}, "privileged_credential"),
    ("service-role backend key", {"publishable_key": jwt({"role": "service_role"})},
     "privileged_credential"),
    ("secret worker token", {"access_token": "sb_secret_" + "k" * 32}, "privileged_credential"),
    ("service-role worker token",
     {"access_token": jwt({"role": "service_role", "exp": int(time.time()) + 3600})},
     "privileged_credential"),
    ("worker token with no expiry", {"access_token": jwt({"role": "authenticated"})},
     "payload_invalid"),
    ("expiry that is not a number", {"expires_at": "soon"}, "payload_invalid"),
    ("negative expiry", {"expires_at": -1}, "payload_invalid"),
    ("session shorter than the attempt", {"expires_at": int(time.time()) + MAX_RUN + 60},
     "session_too_short"),
]


@pytest.mark.parametrize("label,override,code",
                         REFUSALS, ids=[case[0] for case in REFUSALS])
def test_malformed_payload_is_refused_before_anything_is_written(
        tmp_path, host, provisioned, label, override, code):
    """A refused handover writes no file, pulls no image and claims no work."""
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.receive(tmp_path, encoded(payload(**override)))
    assert refusal.value.code == code
    assert list(tmp_path.iterdir()) == []
    assert provisioned == []
    # Nothing a refusal says may repeat a credential or an operator value.
    for secret in (MODEL_KEY, ACCESS_TOKEN, PUBLISHABLE):
        assert secret not in str(refusal.value)


def test_payload_above_its_bound_is_refused(tmp_path, host, provisioned):
    oversized = b"{" + b" " * (cloud_worker.MAX_PAYLOAD_BYTES + 16) + b"}"
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.receive(tmp_path, oversized)
    assert refusal.value.code == "payload_too_large"
    assert list(tmp_path.iterdir()) == []
    assert provisioned == []


def test_payload_that_is_not_json_is_refused(tmp_path, host, provisioned):
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.receive(tmp_path, b"{\"schema_version\": 1, \"schema_version\": 1}")
    assert refusal.value.code == "payload_invalid"
    assert provisioned == []


@pytest.mark.parametrize("model,context,code", [
    ({"name": "qwen3:8b", "digest": "d" * 64}, "default", "invalid_config"),
    ({"provider": "groq", "name": "openai/gpt-oss-20b"}, "remote-host", "invalid_config"),
])
def test_only_the_reviewed_hosted_model_in_the_local_context_is_admitted(
        tmp_path, host, provisioned, model, context, code):
    """A local model, or a non-default Docker context, is not a cloud attempt."""
    body = configuration()
    body["model"] = model
    body["runner"]["docker_context"] = context
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.receive(tmp_path, encoded(payload(config=body)))
    assert refusal.value.code == code
    assert provisioned == []


def test_opaque_worker_token_keeps_the_declared_expiry(tmp_path, host, provisioned):
    """A token the credential contract treats as opaque is admitted as opaque."""
    expiry = int(time.time()) + 3600
    result = cloud_worker.receive(tmp_path, encoded(payload(expires_at=expiry)))
    assert result["session_expires_at"] == expiry
    assert provisioned == [(IMAGE_ID, PULL_REF)]


def test_client_expiry_past_the_token_expiry_is_clamped_not_believed(tmp_path, host, provisioned):
    """A supervisor's `time.time() + expires_in` lands past the server's `exp`.

    The handover is admitted, because the token really is usable, but the
    session is recorded as expiring when the token does: an access-only session
    cannot be refreshed, so trusting the later instant is how a request gets
    made after the credential has stopped working.
    """
    expiry = int(time.time()) + MAX_RUN + 400
    token = jwt({"role": "authenticated", "exp": expiry})
    result = cloud_worker.receive(
        tmp_path, encoded(payload(access_token=token, expires_at=expiry + 1)))
    assert result["session_expires_at"] == expiry
    stored = json.loads((tmp_path / cloud_worker.CREDENTIALS_NAME).read_text(encoding="utf-8"))
    assert stored["expires_at"] == expiry


def test_token_expiry_inside_the_attempt_is_refused(tmp_path, host, provisioned):
    """Clamping shortens, so a token expiring too soon refuses the whole VM."""
    declared = int(time.time()) + 3600
    token = jwt({"role": "authenticated", "exp": int(time.time()) + MAX_RUN + 60})
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.receive(tmp_path, encoded(
            payload(access_token=token, expires_at=declared)))
    assert refusal.value.code == "session_too_short"
    assert list(tmp_path.iterdir()) == []


def test_admitted_handover_is_stored_privately_and_in_isolation(tmp_path, host, provisioned):
    """Each secret lands in exactly one owner-private file, and nowhere else."""
    result = cloud_worker.receive(tmp_path, encoded(payload()))
    assert result["ready"] is True
    assert result["image_id"] == IMAGE_ID
    assert result["max_run_seconds"] == MAX_RUN

    names = {path.name for path in tmp_path.iterdir()}
    assert names == {cloud_worker.CREDENTIALS_NAME, cloud_worker.MODEL_KEY_NAME,
                     cloud_worker.CONFIG_NAME, cloud_worker.CONTROL_NAME,
                     cloud_worker.WORK_ROOT_NAME}
    for name in names - {cloud_worker.WORK_ROOT_NAME}:
        assert (tmp_path / name).stat().st_mode & 0o077 == 0, name
    assert (tmp_path / cloud_worker.WORK_ROOT_NAME).stat().st_mode & 0o077 == 0

    # The provider key lives in its own file and only there.
    assert (tmp_path / cloud_worker.MODEL_KEY_NAME).read_text(encoding="utf-8") == MODEL_KEY
    credentials = (tmp_path / cloud_worker.CREDENTIALS_NAME).read_text(encoding="utf-8")
    configured = (tmp_path / cloud_worker.CONFIG_NAME).read_text(encoding="utf-8")
    control = (tmp_path / cloud_worker.CONTROL_NAME).read_text(encoding="utf-8")
    assert MODEL_KEY not in credentials and MODEL_KEY not in configured
    assert MODEL_KEY not in control
    assert ACCESS_TOKEN in credentials
    assert ACCESS_TOKEN not in configured and ACCESS_TOKEN not in control

    # An access-only session: the refresh token stayed with the supervisor.
    stored = json.loads(credentials)
    assert stored["session_kind"] == SESSION_ACCESS_ONLY
    assert "refresh_token" not in stored
    loaded = WorkerCredentials.load(tmp_path / cloud_worker.CREDENTIALS_NAME)
    assert loaded.session_kind == SESSION_ACCESS_ONLY
    assert loaded.refresh_token == ""
    assert loaded.project_id == PROJECT
    assert loaded.supabase_url == SUPABASE
    # Tokens are excluded from `repr`, so a traceback cannot disclose them.
    assert ACCESS_TOKEN not in repr(loaded) and PUBLISHABLE not in repr(loaded)

    # The reviewed configuration and its pins are stored, never rewritten.
    assert json.loads(configured) == configuration()
    assert json.loads(control)["config_sha256"] == result["config_sha256"]
    assert json.loads(control)["runner_pull_ref"] == PULL_REF


def test_admission_never_exposes_a_secret_through_repr(host):
    admission = cloud_worker.admit_payload(encoded(payload()))
    rendered = repr(admission)
    for secret in (MODEL_KEY, ACCESS_TOKEN, PUBLISHABLE):
        assert secret not in rendered
    assert PROJECT in rendered


def test_a_second_admission_is_refused(tmp_path, host, provisioned):
    cloud_worker.receive(tmp_path, encoded(payload()))
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.receive(tmp_path, encoded(payload()))
    assert refusal.value.code == "already_initialized"
    assert provisioned == [(IMAGE_ID, PULL_REF)]


# -- the pinned runner image -------------------------------------------------


class StubDockerRunner:
    """The reviewed sandbox's observation, without a daemon to observe."""

    observed: dict = {"daemon_os": "linux", "daemon_arch": "amd64", "image_id": IMAGE_ID}

    def __init__(self, spec, **_: object) -> None:
        self.spec = spec

    async def preflight(self) -> dict:
        if isinstance(self.observed, Exception):
            raise self.observed
        return dict(self.observed)


def docker_stub(described: object, record: list | None = None):
    def call(arguments, *, timeout, code):
        if record is not None:
            record.append(list(arguments))
        if arguments[0] == "pull":
            return ""
        return json.dumps(described)

    return call


def inspected(**overrides) -> dict:
    """What `docker image inspect` reports for the reviewed runner image."""
    observed = {"Id": IMAGE_ID, "Os": "linux", "Architecture": "amd64",
                "RepoDigests": [PULL_REF], "Config": {}}
    observed.update(overrides)
    return observed


@pytest.fixture
def docker(monkeypatch):
    monkeypatch.setattr(cloud_worker, "DockerRunner", StubDockerRunner)
    monkeypatch.setattr(StubDockerRunner, "observed",
                        {"daemon_os": "linux", "daemon_arch": "amd64", "image_id": IMAGE_ID})
    return StubDockerRunner


def test_the_pinned_reference_is_pulled_for_one_platform_and_proved(monkeypatch, docker):
    commands: list[list[str]] = []
    monkeypatch.setattr(cloud_worker, "_docker", docker_stub(inspected(), commands))
    spec = cloud_worker.admit_payload(encoded(payload())).spec
    assert cloud_worker.provision_runner(spec, PULL_REF)["daemon_arch"] == "amd64"
    assert commands[0] == ["pull", "--platform", "linux/amd64", "--quiet", PULL_REF]
    assert commands[1][:2] == ["image", "inspect"]


@pytest.mark.parametrize("override,code", [
    ({"Id": "sha256:" + "ff" * 32}, "runner_image_mismatch"),
    ({"Architecture": "arm64"}, "runner_image_mismatch"),
    ({"Os": "windows"}, "runner_image_mismatch"),
    ({"RepoDigests": []}, "runner_image_mismatch"),
    ({"RepoDigests": ["ghcr.io/other/runner@sha256:" + "cd" * 32]}, "runner_image_mismatch"),
])
def test_an_image_that_is_not_the_reviewed_one_is_refused(monkeypatch, docker, override, code):
    """A digest proves provenance, never that these are the reviewed bytes."""
    monkeypatch.setattr(cloud_worker, "_docker", docker_stub(inspected(**override)))
    spec = cloud_worker.admit_payload(encoded(payload())).spec
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.provision_runner(spec, PULL_REF)
    assert refusal.value.code == code


def test_a_foreign_daemon_architecture_is_refused(monkeypatch, docker):
    monkeypatch.setattr(cloud_worker, "_docker", docker_stub(inspected()))
    monkeypatch.setattr(StubDockerRunner, "observed",
                        {"daemon_os": "linux", "daemon_arch": "arm64"})
    spec = cloud_worker.admit_payload(encoded(payload())).spec
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.provision_runner(spec, PULL_REF)
    assert refusal.value.code == "runner_daemon_unsupported"


def test_a_failing_sandbox_preflight_is_refused_with_its_own_code(monkeypatch, docker):
    monkeypatch.setattr(cloud_worker, "_docker", docker_stub(inspected()))
    monkeypatch.setattr(StubDockerRunner, "observed",
                        CodingError("runner_context", "no local endpoint"))
    spec = cloud_worker.admit_payload(encoded(payload())).spec
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.provision_runner(spec, PULL_REF)
    assert refusal.value.code == "runner_preflight_failed"
    assert refusal.value.detail == "runner_context"


def test_unreadable_daemon_json_is_refused(monkeypatch, docker):
    monkeypatch.setattr(cloud_worker, "_docker",
                        lambda arguments, *, timeout, code: "not json at all")
    spec = cloud_worker.admit_payload(encoded(payload())).spec
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.provision_runner(spec, PULL_REF)
    assert refusal.value.code == "runner_image_unavailable"


# -- one attempt -------------------------------------------------------------


def stub_worker(monkeypatch, *, claim=None, raises=None):
    """The reviewed worker, replaced at its constructor, recording its use."""
    made: list = []

    class Worker:
        def __init__(self, **arguments):
            self.arguments = arguments
            self.store = None
            self.claimed = None
            self.attempts = 0
            self.registrations = 0
            made.append(self)

        def verify_registration(self) -> dict:
            self.registrations += 1
            return {"label": "cloud", "enabled": True}

        def run_once(self) -> bool:
            self.attempts += 1
            print("private worker progress", flush=True)
            print("private worker diagnostics", file=sys.stderr, flush=True)
            if raises is not None:
                raise raises
            self.claimed = dict(claim) if claim else None
            return self.claimed is not None

    monkeypatch.setattr(cloud_worker, "_OwnedRunWorker", Worker)
    return made


def stub_client(monkeypatch, rows, *, unreachable=False):
    made: list = []

    class Client:
        def __init__(self, credentials, *_: object, **__: object) -> None:
            self.credentials = credentials
            self.selects: list[tuple[str, dict]] = []
            made.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def select(self, table, params):
            self.selects.append((table, dict(params)))
            if unreachable:
                raise cloud_worker.FactoryRuntimeError("the control plane refused")
            return rows

    monkeypatch.setattr(cloud_worker, "FactoryRuntimeClient", Client)
    return made


def test_run_without_an_admitted_attempt_is_refused(tmp_path, host):
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.run(tmp_path)
    assert refusal.value.code == "not_initialized"


def test_run_refuses_to_execute_as_root(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_worker.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cloud_worker.os, "geteuid", lambda: 0)
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.run(tmp_path)
    assert refusal.value.code == "privileged_process"


def test_run_refuses_a_configuration_that_was_swapped_after_admission(
        tmp_path, host, provisioned, monkeypatch):
    cloud_worker.receive(tmp_path, encoded(payload()))
    swapped = configuration()
    swapped["limits"] = {"turns": 9}
    (tmp_path / cloud_worker.CONFIG_NAME).write_text(json.dumps(swapped), encoding="utf-8")
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.run(tmp_path)
    assert refusal.value.code == "invalid_config"


def test_run_reports_no_work_and_then_refuses_a_second_attempt(
        tmp_path, host, provisioned, monkeypatch, capfd):
    cloud_worker.receive(tmp_path, encoded(payload()))
    workers = stub_worker(monkeypatch)
    clients = stub_client(monkeypatch, [])

    result = cloud_worker.run(tmp_path)
    assert result == {"worked": False, "status": None, "error_code": None}
    assert workers[0].registrations == 1
    assert workers[0].attempts == 1
    # Nothing was claimed, so no run row was read.
    assert clients[0].selects == []
    # The reviewed worker was handed the admitted bound and the stored config.
    assert workers[0].arguments["max_run_seconds"] == MAX_RUN
    assert workers[0].arguments["project_id"] == PROJECT
    assert workers[0].arguments["config_path"] == tmp_path / cloud_worker.CONFIG_NAME

    # The session and the key are gone, whatever the attempt did.
    assert not (tmp_path / cloud_worker.CREDENTIALS_NAME).exists()
    assert not (tmp_path / cloud_worker.MODEL_KEY_NAME).exists()

    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.run(tmp_path)
    assert refusal.value.code == "attempt_already_started"
    assert len(workers) == 1
    capfd.readouterr()


def test_run_keeps_worker_output_out_of_the_supervisor_transcript(
        tmp_path, host, provisioned, monkeypatch, capfd):
    """A check prints the operator's protected expected output; it stays here."""
    cloud_worker.receive(tmp_path, encoded(payload()))
    stub_worker(monkeypatch)
    stub_client(monkeypatch, [])
    capfd.readouterr()

    cloud_worker.run(tmp_path)
    captured = capfd.readouterr()
    assert "private worker" not in captured.out
    assert "private worker" not in captured.err
    log = (tmp_path / cloud_worker.WORK_ROOT_NAME / cloud_worker.WORKER_LOG_NAME)
    assert log.stat().st_mode & 0o077 == 0
    text = log.read_text(encoding="utf-8")
    assert "private worker progress" in text
    assert "private worker diagnostics" in text


def test_run_reports_the_owned_run_row_and_never_claims_success(
        tmp_path, host, provisioned, monkeypatch, capfd):
    """An exhausted provider is a durable failure, not a worked attempt."""
    cloud_worker.receive(tmp_path, encoded(payload()))
    stub_worker(monkeypatch, claim={"run_id": RUN, "attempt": 1})
    clients = stub_client(monkeypatch, [{"status": "failed", "error_code": "model_quota"}])

    result = cloud_worker.run(tmp_path)
    assert result == {"worked": True, "status": "failed", "error_code": "model_quota"}
    assert result["status"] != "awaiting_approval"
    assert clients[0].selects == [("factory_runs",
                                   {"id": f"eq.{RUN}", "select": "status,error_code"})]
    capfd.readouterr()


def test_run_reports_a_completed_attempt_as_the_authority_recorded_it(
        tmp_path, host, provisioned, monkeypatch, capfd):
    cloud_worker.receive(tmp_path, encoded(payload()))
    stub_worker(monkeypatch, claim={"run_id": RUN, "attempt": 1})
    stub_client(monkeypatch, [{"status": "awaiting_approval", "error_code": None}])

    assert cloud_worker.run(tmp_path) == {
        "worked": True, "status": "awaiting_approval", "error_code": None}
    capfd.readouterr()


def test_run_will_not_report_success_when_the_run_row_cannot_be_read(
        tmp_path, host, provisioned, monkeypatch, capfd):
    cloud_worker.receive(tmp_path, encoded(payload()))
    stub_worker(monkeypatch, claim={"run_id": RUN, "attempt": 1})
    stub_client(monkeypatch, [], unreachable=True)

    result = cloud_worker.run(tmp_path)
    assert result == {"worked": True, "status": "unknown",
                      "error_code": "run_status_unreadable"}
    capfd.readouterr()


def test_a_crashing_attempt_reports_a_code_instead_of_a_traceback(
        tmp_path, host, provisioned, monkeypatch, capfd):
    cloud_worker.receive(tmp_path, encoded(payload()))
    stub_worker(monkeypatch, raises=cloud_worker.CredentialError("session rejected"))
    stub_client(monkeypatch, [])

    result = cloud_worker.run(tmp_path)
    assert result == {"worked": False, "status": None,
                      "error_code": "worker_credentials_rejected"}
    captured = capfd.readouterr()
    assert "Traceback" not in captured.out and "Traceback" not in captured.err
    log = tmp_path / cloud_worker.WORK_ROOT_NAME / cloud_worker.WORKER_LOG_NAME
    assert "Traceback" in log.read_text(encoding="utf-8")
    assert not (tmp_path / cloud_worker.CREDENTIALS_NAME).exists()


# -- the bounded private export ----------------------------------------------


def seed_evidence(root):
    """One attempt's private tree, plus two links that must never be followed."""
    runs = root / cloud_worker.WORK_ROOT_NAME
    attempt = runs / "oryveta-run-aaaa" / "evidence"
    attempt.mkdir(parents=True, exist_ok=True)
    (attempt / "receipt.json").write_text('{"stage": "audit"}', encoding="utf-8")
    (attempt / "child-stderr.log").write_text("container output\n", encoding="utf-8")
    (runs / cloud_worker.WORKER_LOG_NAME).write_text("private worker progress\n",
                                                     encoding="utf-8")
    # A file named like a private one, inside the exported tree.
    (runs / "oryveta-run-aaaa" / cloud_worker.MODEL_KEY_NAME).write_text(
        "never-exported", encoding="utf-8")
    os.symlink(root / cloud_worker.MODEL_KEY_NAME, runs / "linked-key")
    os.symlink(root / cloud_worker.CONFIG_NAME, runs / "linked-config")
    os.symlink(root, runs / "linked-root")
    return runs


def archive_members(root) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(root / cloud_worker.EVIDENCE_NAME, "r:gz") as archive:
        return {member.name: member for member in archive.getmembers()}


def test_export_carries_the_work_root_and_nothing_private(tmp_path, host, provisioned):
    cloud_worker.receive(tmp_path, encoded(payload()))
    seed_evidence(tmp_path)

    info = cloud_worker.evidence_info(tmp_path)
    assert info["size"] > 0
    assert info["chunk_bytes"] == cloud_worker.EVIDENCE_CHUNK_BYTES
    assert (tmp_path / cloud_worker.EVIDENCE_NAME).stat().st_mode & 0o077 == 0

    members = archive_members(tmp_path)
    assert set(members) == {
        "evidence/oryveta-run-aaaa/evidence/receipt.json",
        "evidence/oryveta-run-aaaa/evidence/child-stderr.log",
        f"evidence/{cloud_worker.WORKER_LOG_NAME}",
        cloud_worker.EXPORT_MANIFEST_NAME,
    }
    # No link of any kind travels, and nothing claims a host identity.
    for member in members.values():
        assert member.isreg()
        assert not member.issym() and not member.islnk()
        assert (member.uid, member.gid, member.uname, member.gname) == (0, 0, "", "")
        assert member.mtime == 0

    with tarfile.open(tmp_path / cloud_worker.EVIDENCE_NAME, "r:gz") as archive:
        manifest = json.loads(
            archive.extractfile(cloud_worker.EXPORT_MANIFEST_NAME).read().decode("utf-8"))
    assert manifest == {
        "schema_version": 1, "complete": True, "files_exported": 3, "files_skipped": 0,
        "bytes_exported": sum(
            (tmp_path / cloud_worker.WORK_ROOT_NAME / name).stat().st_size
            for name in ("oryveta-run-aaaa/evidence/receipt.json",
                         "oryveta-run-aaaa/evidence/child-stderr.log",
                         cloud_worker.WORKER_LOG_NAME)),
        "chunk_bytes": cloud_worker.EVIDENCE_CHUNK_BYTES,
        "max_bytes": cloud_worker.EVIDENCE_MAX_BYTES,
    }

    # The decisive check: the secrets are not in the bytes at all.
    raw = gzip.decompress((tmp_path / cloud_worker.EVIDENCE_NAME).read_bytes())
    for secret in (MODEL_KEY, ACCESS_TOKEN, PUBLISHABLE, "never-exported"):
        assert secret.encode("utf-8") not in raw
    assert b"config.json" not in raw
    assert b"credentials.json" not in raw


def test_export_works_after_a_failed_attempt_with_only_a_log(tmp_path, host):
    runs = tmp_path / cloud_worker.WORK_ROOT_NAME
    runs.mkdir(parents=True)
    (runs / cloud_worker.WORKER_LOG_NAME).write_text("failed before the first stage\n",
                                                     encoding="utf-8")
    info = cloud_worker.evidence_info(tmp_path)
    assert info["size"] > 0
    assert f"evidence/{cloud_worker.WORKER_LOG_NAME}" in archive_members(tmp_path)


def test_export_is_built_once_and_is_reproducible(tmp_path, host, provisioned):
    cloud_worker.receive(tmp_path, encoded(payload()))
    seed_evidence(tmp_path)
    first = cloud_worker.evidence_info(tmp_path)
    # A second request describes the same archive rather than rebuilding it.
    assert cloud_worker.evidence_info(tmp_path) == first
    (tmp_path / cloud_worker.EVIDENCE_NAME).unlink()
    assert cloud_worker.evidence_info(tmp_path) == first


def test_export_chunks_reassemble_the_named_archive(tmp_path, host, monkeypatch):
    runs = tmp_path / cloud_worker.WORK_ROOT_NAME
    runs.mkdir(parents=True)
    # Incompressible, so the archive really does span several chunks.
    (runs / "trace.bin").write_bytes(os.urandom(4096))
    monkeypatch.setattr(cloud_worker, "EVIDENCE_CHUNK_BYTES", 512)

    info = cloud_worker.evidence_info(tmp_path)
    assert info["size"] > 512
    offsets = list(range(0, info["size"], 512))
    chunks = [cloud_worker.evidence_chunk(tmp_path, offset) for offset in offsets]
    assert all(len(chunk) <= 512 for chunk in chunks)
    joined = b"".join(chunks)
    assert len(joined) == info["size"]
    assert hashlib.sha256(joined).hexdigest() == info["sha256"]


@pytest.mark.parametrize("offset", [1, 513, -512, 10 ** 9])
def test_export_refuses_an_offset_outside_its_deterministic_bounds(
        tmp_path, host, monkeypatch, offset):
    runs = tmp_path / cloud_worker.WORK_ROOT_NAME
    runs.mkdir(parents=True)
    (runs / "trace.bin").write_bytes(os.urandom(2048))
    monkeypatch.setattr(cloud_worker, "EVIDENCE_CHUNK_BYTES", 512)
    info = cloud_worker.evidence_info(tmp_path)
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.evidence_chunk(tmp_path, offset)
    assert refusal.value.code == "evidence_offset_invalid"
    with pytest.raises(CloudWorkerRefused):
        cloud_worker.evidence_chunk(tmp_path, info["size"])


def test_export_refuses_a_chunk_before_anything_was_exported(tmp_path, host):
    with pytest.raises(CloudWorkerRefused) as refusal:
        cloud_worker.evidence_chunk(tmp_path, 0)
    assert refusal.value.code == "evidence_unavailable"


def test_export_stays_inside_its_cap_and_says_what_it_dropped(tmp_path, host, monkeypatch):
    runs = tmp_path / cloud_worker.WORK_ROOT_NAME
    runs.mkdir(parents=True)
    for name in ("a.bin", "b.bin", "c.bin"):
        (runs / name).write_bytes(os.urandom(3000))
    monkeypatch.setattr(cloud_worker, "EVIDENCE_MAX_BYTES", 8192)

    info = cloud_worker.evidence_info(tmp_path)
    assert info["size"] <= 8192
    with tarfile.open(tmp_path / cloud_worker.EVIDENCE_NAME, "r:gz") as archive:
        manifest = json.loads(
            archive.extractfile(cloud_worker.EXPORT_MANIFEST_NAME).read().decode("utf-8"))
        names = [member.name for member in archive.getmembers()]
    assert manifest["complete"] is False
    assert manifest["files_exported"] == 1
    assert manifest["files_skipped"] == 2
    assert names == ["evidence/a.bin", cloud_worker.EXPORT_MANIFEST_NAME]


# -- the command line --------------------------------------------------------


def test_cli_refusal_prints_only_a_code_and_exits_nonzero(tmp_path, host, monkeypatch, capsys):
    monkeypatch.setattr(cloud_worker, "STATE_ROOT", tmp_path)
    assert cloud_worker.main(["run"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("not_initialized: ")


def test_cli_prints_exactly_one_json_object_for_an_export(tmp_path, host, monkeypatch, capfd):
    runs = tmp_path / cloud_worker.WORK_ROOT_NAME
    runs.mkdir(parents=True)
    (runs / cloud_worker.WORKER_LOG_NAME).write_text("progress\n", encoding="utf-8")
    monkeypatch.setattr(cloud_worker, "STATE_ROOT", tmp_path)
    capfd.readouterr()

    assert cloud_worker.main(["evidence-info"]) == 0
    reported = json.loads(capfd.readouterr().out.strip())
    assert set(reported) == {"size", "sha256", "chunk_bytes"}

    # One whole archive in one chunk, as raw bytes the supervisor stores
    # opaquely: the digest it already verified has to match them.
    assert cloud_worker.main(["evidence-chunk", "--offset", "0"]) == 0
    chunk = base64.b64decode(capfd.readouterr().out.strip())
    assert len(chunk) == reported["size"]
    assert hashlib.sha256(chunk).hexdigest() == reported["sha256"]


def test_cli_receive_reads_the_payload_from_stdin(tmp_path, host, provisioned, monkeypatch,
                                                  capsys):
    monkeypatch.setattr(cloud_worker, "STATE_ROOT", tmp_path)
    monkeypatch.setattr(cloud_worker, "read_payload", lambda: encoded(payload()))
    assert cloud_worker.main(["receive"]) == 0
    reported = json.loads(capsys.readouterr().out.strip())
    assert reported["ready"] is True
    assert MODEL_KEY not in json.dumps(reported)
    assert ACCESS_TOKEN not in json.dumps(reported)


def test_oversized_evidence_exposes_incompleteness_to_supervisor(tmp_path, host, monkeypatch):
    monkeypatch.setattr(cloud_worker, "EVIDENCE_MAX_BYTES", 16384)
    work = tmp_path / cloud_worker.WORK_ROOT_NAME
    work.mkdir(mode=0o700)
    (work / "oversized-trace.json").write_bytes(b"x" * 20000)
    info = cloud_worker.evidence_info(tmp_path)
    assert info["complete"] is False
    assert info["size"] <= 16384
    with tarfile.open(tmp_path / cloud_worker.EVIDENCE_NAME, "r:gz") as archive:
        manifest = json.load(archive.extractfile(cloud_worker.EXPORT_MANIFEST_NAME))
    assert manifest["files_skipped"] == 1
    assert manifest["complete"] is False
