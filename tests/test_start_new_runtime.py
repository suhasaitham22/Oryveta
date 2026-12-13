"""Tests for Start New candidate generation and Open Factory Spec packaging."""
from __future__ import annotations

import io
import zipfile

import pytest

from oryveta_engine.start_new_runtime import build_start_new_candidate, summarize_start_new


def test_build_start_new_candidate_packs_factory_and_app(tmp_path):
    result = build_start_new_candidate(
        "Acme Tasks",
        "Create a lightweight FastAPI task tracker.",
        blueprint="python-api",
        work_dir=tmp_path,
    )
    assert result.slug == "acme-tasks"
    assert len(result.archive_sha256) == 64
    assert result.factory.foreman == "foreman"
    with zipfile.ZipFile(io.BytesIO(result.archive_bytes)) as archive:
        names = set(archive.namelist())
    assert "app/main.py" in names
    assert "tests/test_api.py" in names
    assert ".oryveta/factory/factory.yaml" in names
    assert ".oryveta/factory/workers/foreman/worker.md" in names

    summary = summarize_start_new(result)
    assert summary["kind"] == "start_new"
    assert summary["candidate_archive_sha256"] == result.archive_sha256
    assert summary["factory_stages"] == ["spec", "implement", "handoff"]


def test_build_start_new_rejects_unknown_blueprint(tmp_path):
    with pytest.raises(ValueError, match="Unsupported"):
        build_start_new_candidate("Demo", "Brief", blueprint="rust-os", work_dir=tmp_path)
