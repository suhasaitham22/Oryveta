"""Tests for BYO worker discovery, multi-project loop, and Start New CLI."""
from __future__ import annotations

import json
import types

import pytest

from oryveta_engine import byo_worker
from oryveta_engine.factory_runtime import CredentialError

PROJECT_A = "11111111-1111-4111-8111-111111111111"
PROJECT_B = "22222222-2222-4222-8222-222222222222"


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def rpc(self, name, payload):
        self.calls.append((name, payload))
        return self.responses.pop(0)


def test_discover_and_pending_project_rpcs():
    client = FakeClient([
        [{"project_id": PROJECT_A}, {"project_id": PROJECT_B}],
        PROJECT_B,
        None,
    ])
    assert byo_worker.discover_worker_projects(client) == [PROJECT_A, PROJECT_B]
    assert byo_worker.next_pending_project(client) == PROJECT_B
    assert byo_worker.next_pending_project(client) is None

    bad = FakeClient(["not-a-list", 123])
    with pytest.raises(CredentialError):
        byo_worker.discover_worker_projects(bad)
    with pytest.raises(CredentialError):
        byo_worker.next_pending_project(bad)


def test_run_byo_loop_all_projects_once(monkeypatch, tmp_path):
    claimed = []

    class FakeWorker:
        def __init__(self, client, *, project_id, **_kwargs):
            self.project_id = project_id

        def run_once(self):
            claimed.append(self.project_id)
            return True

    monkeypatch.setattr(byo_worker, "EvolveRuntimeWorker", FakeWorker)
    client = FakeClient([PROJECT_B])
    count = byo_worker.run_byo_loop(
        client,
        evolve_config=tmp_path / "op.json",
        work_root=tmp_path / "runs",
        all_projects=True,
        once=True,
    )
    assert count == 1
    assert claimed == [PROJECT_B]

    idle = FakeClient([None])
    assert byo_worker.run_byo_loop(
        idle,
        evolve_config=tmp_path / "op.json",
        work_root=tmp_path / "runs",
        all_projects=True,
        once=True,
    ) == 0

    with pytest.raises(CredentialError):
        byo_worker.run_byo_loop(
            idle, evolve_config=tmp_path / "op.json", work_root=tmp_path / "runs",
        )


def test_cli_start_new_and_worker_modes(monkeypatch, tmp_path, capsys):
    out_dir = tmp_path / "out"
    rc = byo_worker.main([
        "start-new",
        "--name", "Pulse API",
        "--brief", "Manage pulse checks",
        "--output-dir", str(out_dir),
    ])
    assert rc == 0
    stdout = json.loads(capsys.readouterr().out)
    assert stdout["kind"] == "start_new"
    assert (out_dir / "pulse-api.zip").is_file()

    cred_path = tmp_path / "creds.json"
    cred_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        byo_worker.WorkerCredentials,
        "load",
        staticmethod(lambda _p: types.SimpleNamespace(project_id=PROJECT_A)),
    )

    class FakeCtx:
        def __enter__(self):
            return FakeClient([PROJECT_A])

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(byo_worker, "FactoryRuntimeClient", lambda _c: FakeCtx())
    monkeypatch.setattr(byo_worker, "run_byo_loop", lambda *_a, **_kw: 2)
    assert byo_worker.main([
        "worker", "--credentials", str(cred_path),
        "--evolve-config", str(tmp_path / "evolve.json"),
        "--work-root", str(tmp_path / "work"),
        "--all-projects", "--once",
    ]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "ok", "processed": 2}
