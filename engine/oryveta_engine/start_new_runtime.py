"""Start New execution helper: scaffolds a runnable app with Open Factory Spec.

Generates a self-contained starter repository (`scaffold.py`) alongside a valid
Open Factory Spec (`factory.yaml`, `workers/`, `stages/`, `runners/`, `scorers/`),
packs an inspectable ZIP candidate archive, and computes deterministic digests
ready for human review or further Evolve runs.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .coding_contract import GROQ_PROVIDER
from .factory_spec import (
    FactoryTree,
    default_start_new_factory,
    load_factory_tree,
    write_factory_tree,
)
from .repositories import create_archive
from .scaffold import BLUEPRINTS, generate_files, project_slug, write_scaffold


@dataclass(frozen=True)
class StartNewResult:
    slug: str
    blueprint: str
    file_count: int
    archive_bytes: bytes
    archive_sha256: str
    factory: FactoryTree


def build_start_new_candidate(
    name: str,
    brief: str,
    *,
    blueprint: str = "python-api",
    provider: str = GROQ_PROVIDER,
    model: str = "openai/gpt-oss-20b",
    work_dir: Path,
) -> StartNewResult:
    """Materialize a Start New starter + Open Factory Spec and pack candidate bytes."""
    if blueprint not in BLUEPRINTS:
        raise ValueError(f"Unsupported Start New blueprint: {blueprint!r}")
    slug = project_slug(name)
    project_root = work_dir / slug
    starter_files = generate_files(name, brief, blueprint)
    factory_files = default_start_new_factory(
        name, brief, blueprint_kind=blueprint, provider=provider, model=model,
    )
    write_scaffold(project_root, starter_files)
    factory_dir = project_root / ".oryveta" / "factory"
    write_factory_tree(factory_dir, factory_files)
    tree = load_factory_tree(factory_dir)
    archive_bytes = create_archive(project_root)
    digest = hashlib.sha256(archive_bytes).hexdigest()
    return StartNewResult(
        slug=slug,
        blueprint=blueprint,
        file_count=len(starter_files) + len(factory_files),
        archive_bytes=archive_bytes,
        archive_sha256=digest,
        factory=tree,
    )


def summarize_start_new(result: StartNewResult) -> dict[str, Any]:
    """Return a sanitized, control-plane-safe summary of a Start New candidate."""
    return {
        "kind": "start_new",
        "slug": result.slug,
        "blueprint": result.blueprint,
        "file_count": result.file_count,
        "candidate_archive_sha256": result.archive_sha256,
        "candidate_bytes": len(result.archive_bytes),
        "factory_name": result.factory.name,
        "factory_foreman": result.factory.foreman,
        "factory_stages": list((result.factory.blueprint or {}).get("stages", {}).keys()),
    }
