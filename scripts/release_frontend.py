"""Release admission, immutable frontend packaging and read-only deployment checks.

No resource provisioning, database mutation, worker startup or automatic promotion.
Vercel authentication stays in its CLI environment, never this script's arguments.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("qa", "preprod", "production")
PRODUCTION_REF = "nydtmiseclkwauiepqxn"
REQUIRED_CHECKS = (
    "Static checks", "Tests / Python 3.11", "Tests / Python 3.12",
    "Tests / Python 3.13", "Dependency and source security", "Docker build and smoke",
    "React/shadcn production build + accessible flows",
    "Real Supabase auth, RLS and browser collaboration", "Desktop and mobile render",
)


def commit_sha(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("Release commit must be an exact lowercase 40-character SHA")
    return value


def hosted_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.port is not None or parsed.path not in {"", "/"}
            or parsed.query or parsed.fragment or any(c.isspace() for c in value)):
        raise ValueError("Release origin must be a bare HTTPS origin")
    return value.rstrip("/")


def stage_origin(stage: str, environment: dict[str, str]) -> str:
    """Require three independently provisioned projects, not three domain aliases."""
    if stage not in STAGES:
        raise ValueError("Unknown release stage")
    refs = [environment.get(name, "") for name in (
        "QA_SUPABASE_PROJECT_REF", "PREPROD_SUPABASE_PROJECT_REF",
        "PRODUCTION_SUPABASE_PROJECT_REF",
    )]
    if any(not re.fullmatch(r"[a-z0-9]{20}", ref) for ref in refs):
        raise ValueError("Configure all three Supabase project refs before release admission")
    if len(set(refs)) != 3 or refs[2] != PRODUCTION_REF:
        raise ValueError("Stage backends must be distinct and production must match Oryveta")
    expected = f"https://{refs[STAGES.index(stage)]}.supabase.co"
    if hosted_origin(environment.get("VITE_SUPABASE_URL", "")) != expected:
        raise ValueError("Stage Supabase origin does not match its registered project")
    return expected


def validate_manifest(manifest: object, stage: str, commit: str, origin: str) -> dict:
    if not isinstance(manifest, dict):
        raise ValueError("Release identity must be an object")
    expected = {
        "schema_version": 1, "stage": stage, "commit": commit_sha(commit),
        "supabase_origin": hosted_origin(origin),
        "supabase_project_ref": urlsplit(origin).hostname.split(".")[0],
        "auth_configured": True,
    }
    if any(type(manifest.get(key)) is not type(value) or manifest.get(key) != value
           for key, value in expected.items()):
        raise ValueError("Frontend release identity does not match the approved stage")
    return expected


def verify_ci(commit: str, environment: dict[str, str]) -> None:
    commit_sha(commit)
    if (environment.get("GITHUB_REF") != "refs/heads/main"
            or environment.get("GITHUB_REPOSITORY") != "suhasaitham22/Oryveta"
            or environment.get("GITHUB_SHA") != commit
            or environment.get("GITHUB_EVENT_NAME") != "workflow_dispatch"):
        raise ValueError("Release must be dispatched from the exact protected main revision")
    result = subprocess.run(
        ["gh", "api", f"repos/suhasaitham22/Oryveta/commits/{commit}/check-runs?per_page=100"],
        capture_output=True, text=True, check=False, timeout=30,
    )
    if result.returncode or len(result.stdout) > 2_000_000:
        raise ValueError("Could not verify the candidate's GitHub checks")
    runs = json.loads(result.stdout).get("check_runs", [])
    latest: dict[str, dict] = {}
    for run in runs:
        if run.get("app", {}).get("id") != 15368 or run.get("head_sha") != commit:
            continue
        name = run.get("name")
        if name in REQUIRED_CHECKS and run.get("id", 0) > latest.get(name, {}).get("id", 0):
            latest[name] = run
    failed = [name for name in REQUIRED_CHECKS
              if latest.get(name, {}).get("status") != "completed"
              or latest.get(name, {}).get("conclusion") != "success"]
    if failed:
        raise ValueError("Required candidate checks are not green: " + ", ".join(failed))
    print("PASS exact protected-main revision and all required GitHub Actions checks")


def prepare_credentials(path: Path, environment: dict[str, str], stage: str) -> None:
    for name in ("VERCEL_TOKEN", "VERCEL_ORG_ID", "VERCEL_PROJECT_ID",
                 "VITE_SUPABASE_PUBLISHABLE_KEY", "CANARY_CREDENTIALS_JSON"):
        if not environment.get(name):
            raise ValueError(f"Missing required environment configuration: {name}")
    payload = environment["CANARY_CREDENTIALS_JSON"]
    if len(payload.encode()) > 16_384:
        raise ValueError("Canary credential document is too large")
    credentials = json.loads(payload)
    if (not isinstance(credentials, dict)
            or credentials.get("publishable_key") != environment["VITE_SUPABASE_PUBLISHABLE_KEY"]):
        raise ValueError("Canary and frontend must use the same stage publishable key")
    if stage != "qa":
        from oryveta_engine.coding_runtime import implementation_identity

        if credentials.get("implementation_sha256") != implementation_identity()["sha256"]:
            raise ValueError("Canary must verify the protected repair implementation in this release")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(payload)


def package_frontend(dist: Path, output: Path, stage: str, commit: str, origin: str,
                     config_path: Path = ROOT / "apps/web/vercel.json") -> None:
    """Package only an identity-checked bundle with an exact-origin CSP."""
    if dist.is_symlink() or not dist.is_dir():
        raise ValueError("Distribution must be a real directory")
    manifest_path = dist / "release.json"
    if (manifest_path.is_symlink() or not manifest_path.is_file()
            or manifest_path.stat().st_size > 8192):
        raise ValueError("Distribution has no bounded release identity")
    manifest = json.loads(manifest_path.read_text())
    validate_manifest(manifest, stage, commit, origin)
    if not (dist / "index.html").is_file():
        raise ValueError("Distribution has no application entry point")
    entries = list(dist.rglob("*"))
    for path in entries:
        relative = path.relative_to(dist)
        if (path.is_symlink() or any(part.startswith(".") for part in relative.parts)
                or not (path.is_file() or path.is_dir())):
            raise ValueError("Distribution contains a link, hidden file or special entry")
    config = json.loads(config_path.read_text())
    routes = []
    for rule in config["headers"]:
        headers = {item["key"]: item["value"] for item in rule["headers"]}
        for key, value in headers.items():
            if key.lower() == "content-security-policy":
                directives = [part.strip() for part in value.split(";") if part.strip()]
                if sum(part.startswith("connect-src ") for part in directives) != 1:
                    raise ValueError("Reviewed CSP must contain exactly one connect-src directive")
                headers[key] = "; ".join(
                    f"connect-src 'self' {origin}" if part.startswith("connect-src ") else part
                    for part in directives
                )
        routes.append({"src": f"^{rule['source']}$", "headers": headers, "continue": True})
    routes.append({"handle": "filesystem"})
    routes.extend({"src": f"^{rule['source']}$", "dest": rule["destination"]}
                  for rule in config["rewrites"])
    output.mkdir(parents=True, exist_ok=False)
    generated = output / ".vercel/output"
    generated.mkdir(parents=True)
    shutil.copytree(dist, generated / "static")
    (generated / "config.json").write_text(json.dumps({"version": 3, "routes": routes}) + "\n")
    print("PASS immutable stage identity and scoped Vercel deployment package")


def deployment_url(raw: str) -> str:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Vercel deployment output must be an object")
    deployment = payload.get("deployment", payload)
    if not isinstance(deployment, dict) or not isinstance(deployment.get("url"), str):
        raise ValueError("Vercel returned no deployment URL")
    url = deployment["url"]
    if "://" not in url:
        url = "https://" + url
    url = hosted_origin(url)
    if not re.fullmatch(r"https://[a-z0-9-]+\.vercel\.app", url):
        raise ValueError("Vercel must return an immutable generated deployment origin")
    return url


def fetch_bounded(client: httpx.Client, path: str, maximum: int = 2_000_000) -> tuple[int, dict, bytes]:
    with client.stream("GET", path) as response:
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > maximum:
                raise ValueError("Deployment response exceeded its size limit")
            data.extend(chunk)
        return response.status_code, dict(response.headers), bytes(data)


def public_smoke(site: str, stage: str, commit: str, origin: str) -> None:
    """Read-only post-promotion check; not a substitute for the worker canary."""
    bypass = os.environ.get("ORYVETA_VERCEL_BYPASS_SECRET")
    headers = {"x-vercel-protection-bypass": bypass} if bypass else {}
    with httpx.Client(base_url=hosted_origin(site), follow_redirects=False,
                      trust_env=False, timeout=30, headers=headers) as client:
        status, headers, body = fetch_bounded(client, "/release.json", 8192)
        if status != 200 or not headers.get("content-type", "").startswith("application/json"):
            raise ValueError("Deployed release identity is unavailable")
        validate_manifest(json.loads(body), stage, commit, origin)
        for path in ("/", "/pricing", "/workspace/new", "/workspace/evolve"):
            status, headers, _ = fetch_bounded(client, path)
            if status != 200 or not headers.get("content-type", "").startswith("text/html"):
                raise ValueError("Deployed application route failed")
            csp = headers.get("content-security-policy", "")
            connect = [part.strip().split() for part in csp.split(";")
                       if part.strip().startswith("connect-src ")]
            if connect != [["connect-src", "'self'", origin]]:
                raise ValueError("Deployed CSP is not scoped to the approved backend")
        for path in ("/api/health", "/auth/local-demo", "/health", "/studio/"):
            status, _, _ = fetch_bounded(client, path)
            if status != 404:
                raise ValueError("Hosted backend/health path returned a misleading success")
    print("PASS deployed release identity, public routes, backend 404s and exact-origin CSP")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ci = commands.add_parser("verify-ci")
    ci.add_argument("--commit", required=True)
    admission = commands.add_parser("admit")
    admission.add_argument("--stage", choices=STAGES, required=True)
    admission.add_argument("--credentials", type=Path, required=True)
    package = commands.add_parser("package")
    package.add_argument("--dist", type=Path, required=True)
    package.add_argument("--output", type=Path, required=True)
    url = commands.add_parser("deployment-url")
    url.add_argument("--input", type=Path, required=True)
    smoke = commands.add_parser("public-smoke")
    smoke.add_argument("--site-origin", required=True)
    for command in (package, smoke):
        command.add_argument("--stage", choices=STAGES, required=True)
        command.add_argument("--commit", required=True)
        command.add_argument("--supabase-origin", required=True)
    args = parser.parse_args()
    try:
        if args.command == "verify-ci":
            verify_ci(args.commit, dict(os.environ))
        elif args.command == "admit":
            stage_origin(args.stage, dict(os.environ))
            prepare_credentials(args.credentials, dict(os.environ), args.stage)
            print("PASS isolated stage bindings and required deployment credentials")
        elif args.command == "package":
            package_frontend(args.dist, args.output, args.stage, args.commit, args.supabase_origin)
        elif args.command == "deployment-url":
            if args.input.stat().st_size > 1_000_000:
                raise ValueError("Vercel deployment output is too large")
            print(deployment_url(args.input.read_text()))
        else:
            public_smoke(args.site_origin, args.stage, args.commit, args.supabase_origin)
    except (ValueError, OSError, httpx.HTTPError, subprocess.SubprocessError):
        # Upstream text and environment values may contain credentials. Keep
        # provider/parse errors private; operator sees the failed operation.
        print(f"Release operation failed: {args.command}; verify stage configuration and prerequisites",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
