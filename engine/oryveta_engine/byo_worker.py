"""BYO (Bring-Your-Own) worker CLI for Free / self-hosted Oryveta users.

Runs cross-platform (Linux, macOS, Windows) using either a user's own compute
(Ollama / Docker) or their own free Groq/cloud runner, polling one project or
all enabled projects assigned to the worker identity (`list_worker_projects`).
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from .coding_contract import GROQ_PROVIDER, LOCAL_PROVIDER
from .evolve_runtime import EvolveRuntimeWorker
from .factory_runtime import (
    CREDENTIALS_ENV,
    DEFAULT_LEASE_SECONDS,
    DEFAULT_MAX_RUN_SECONDS,
    DEFAULT_POLL_SECONDS,
    CredentialError,
    FactoryRuntimeClient,
    WorkerCredentials,
)
from .start_new_runtime import build_start_new_candidate, summarize_start_new


def discover_worker_projects(client: FactoryRuntimeClient) -> list[str]:
    """Return enabled project UUIDs assigned to this worker identity."""
    rows = client.rpc("list_worker_projects", {})
    if not isinstance(rows, list):
        raise CredentialError("worker project list response was invalid")
    projects: list[str] = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("project_id"), str):
            projects.append(row["project_id"])
    return projects


def next_pending_project(client: FactoryRuntimeClient) -> str | None:
    """Ask the control plane which registered project currently has pending work."""
    project_id = client.rpc("next_pending_evolve_project", {})
    if project_id is None:
        return None
    if not isinstance(project_id, str) or not project_id:
        raise CredentialError("pending project response was invalid")
    return project_id


def run_byo_loop(
    client: FactoryRuntimeClient,
    *,
    evolve_config: Path,
    work_root: Path,
    project_id: str | None = None,
    all_projects: bool = False,
    review_config: Path | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    max_run_seconds: int = DEFAULT_MAX_RUN_SECONDS,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    once: bool = False,
) -> int:
    """Claim and run Evolve work for one project or a registered project pool."""
    if not all_projects and not project_id:
        raise CredentialError("either --project or --all-projects is required")
    processed = 0
    while True:
        target = next_pending_project(client) if all_projects else project_id
        if target:
            worker = EvolveRuntimeWorker(
                client,
                project_id=target,
                config_path=evolve_config,
                work_root=work_root,
                review_config_path=review_config,
                lease_seconds=lease_seconds,
                max_run_seconds=max_run_seconds,
                poll_seconds=poll_seconds,
            )
            if worker.run_once():
                processed += 1
                if once:
                    return processed
                continue
        if once:
            return processed
        time.sleep(poll_seconds)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    worker_cmd = sub.add_parser("worker", help="Run a BYO Evolve worker against Supabase")
    worker_cmd.add_argument("--credentials", default=os.environ.get(CREDENTIALS_ENV, ""))
    worker_cmd.add_argument("--evolve-config", required=True)
    worker_cmd.add_argument("--work-root", required=True)
    worker_cmd.add_argument("--project", default="")
    worker_cmd.add_argument("--all-projects", action="store_true")
    worker_cmd.add_argument("--review-config", default="")
    worker_cmd.add_argument("--lease-seconds", type=int, default=DEFAULT_LEASE_SECONDS)
    worker_cmd.add_argument("--max-run-seconds", type=int, default=DEFAULT_MAX_RUN_SECONDS)
    worker_cmd.add_argument("--poll-seconds", type=float, default=DEFAULT_POLL_SECONDS)
    worker_cmd.add_argument("--once", action="store_true")

    start_cmd = sub.add_parser("start-new", help="Generate a Start New Open Factory Spec archive")
    start_cmd.add_argument("--name", required=True)
    start_cmd.add_argument("--brief", required=True)
    start_cmd.add_argument("--blueprint", default="python-api")
    start_cmd.add_argument("--provider", default=GROQ_PROVIDER,
                           choices=(GROQ_PROVIDER, LOCAL_PROVIDER))
    start_cmd.add_argument("--model", default="openai/gpt-oss-20b")
    start_cmd.add_argument("--output-dir", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "start-new":
        out_dir = Path(args.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        result = build_start_new_candidate(
            args.name,
            args.brief,
            blueprint=args.blueprint,
            provider=args.provider,
            model=args.model,
            work_dir=out_dir,
        )
        zip_path = out_dir / f"{result.slug}.zip"
        zip_path.write_bytes(result.archive_bytes)
        summary: dict[str, Any] = summarize_start_new(result)
        summary["archive_path"] = str(zip_path)
        print(json.dumps(summary))
        return 0

    if not args.credentials:
        raise SystemExit(f"Provide --credentials or set ${CREDENTIALS_ENV}")
    credentials = WorkerCredentials.load(Path(args.credentials))
    project_id = args.project or credentials.project_id
    with FactoryRuntimeClient(credentials) as client:
        count = run_byo_loop(
            client,
            evolve_config=Path(args.evolve_config),
            work_root=Path(args.work_root),
            project_id=project_id,
            all_projects=args.all_projects,
            review_config=Path(args.review_config) if args.review_config else None,
            lease_seconds=args.lease_seconds,
            max_run_seconds=args.max_run_seconds,
            poll_seconds=args.poll_seconds,
            once=args.once,
        )
        print(json.dumps({"status": "ok", "processed": count}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
