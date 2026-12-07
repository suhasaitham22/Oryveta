"""Consumer-visible release isolation, provenance and artifact boundaries."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess

import httpx
import pytest

spec = importlib.util.spec_from_file_location(
    "release_frontend", Path(__file__).parents[1] / "scripts/release_frontend.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

SHA = "a" * 40
QA_REF = "q" * 20
PREPROD_REF = "s" * 20
QA_ORIGIN = f"https://{QA_REF}.supabase.co"


def stage_environment():
    return {"QA_SUPABASE_PROJECT_REF": QA_REF, "PREPROD_SUPABASE_PROJECT_REF": PREPROD_REF,
            "PRODUCTION_SUPABASE_PROJECT_REF": release.PRODUCTION_REF,
            "VITE_SUPABASE_URL": QA_ORIGIN}


def manifest():
    return {"schema_version": 1, "stage": "qa", "commit": SHA,
            "supabase_origin": QA_ORIGIN, "supabase_project_ref": QA_REF,
            "auth_configured": True}


@pytest.mark.parametrize("updates", [
    {"QA_SUPABASE_PROJECT_REF": release.PRODUCTION_REF},
    {"PREPROD_SUPABASE_PROJECT_REF": QA_REF},
    {"PREPROD_SUPABASE_PROJECT_REF": ""},
    {"VITE_SUPABASE_URL": f"https://{release.PRODUCTION_REF}.supabase.co"},
    {"PRODUCTION_SUPABASE_PROJECT_REF": "p" * 20},
])
def test_release_refuses_shared_missing_or_wrong_stage_backend(updates):
    with pytest.raises(ValueError):
        release.stage_origin("qa", stage_environment() | updates)


@pytest.mark.parametrize("updates", [
    {"commit": "b" * 40}, {"stage": "production"}, {"auth_configured": False},
    {"supabase_origin": f"https://{release.PRODUCTION_REF}.supabase.co"},
    {"schema_version": True},
])
def test_package_refuses_mismatched_or_unconfigured_release_before_writing(tmp_path, updates):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>Test</h1>")
    (dist / "release.json").write_text(json.dumps(manifest() | updates))
    output = tmp_path / "deployment"
    with pytest.raises(ValueError):
        release.package_frontend(dist, output, "qa", SHA, QA_ORIGIN)
    assert not output.exists()


def test_package_replaces_production_csp_without_weakening_other_headers(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>Stage</h1>")
    (dist / "release.json").write_text(json.dumps(manifest()))
    output = tmp_path / "deployment"
    release.package_frontend(dist, output, "qa", SHA, QA_ORIGIN)
    config = json.loads((output / ".vercel/output/config.json").read_text())
    headers = config["routes"][0]["headers"]
    policy = headers["Content-Security-Policy"]
    assert f"connect-src 'self' {QA_ORIGIN}" in policy
    assert release.PRODUCTION_REF not in policy
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert headers["X-Frame-Options"] == "DENY"
    rewrites = [route for route in config["routes"] if "dest" in route]
    for path in ("/api/projects", "/auth/callback", "/assets/missing.js", "/health"):
        assert not any(re.search(route["src"], path) for route in rewrites)
    assert any(re.search(route["src"], "/workspace/new") for route in rewrites)


@pytest.mark.parametrize("entry", ["secret-link", ".env"])
def test_package_never_publishes_symlinks_or_hidden_credentials(tmp_path, entry):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>Stage</h1>")
    (dist / "release.json").write_text(json.dumps(manifest()))
    private = tmp_path / "private"
    private.write_text("private-credential")
    if entry == "secret-link":
        (dist / entry).symlink_to(private)
    else:
        (dist / entry).write_text("private-credential")
    output = tmp_path / "deployment"
    with pytest.raises(ValueError):
        release.package_frontend(dist, output, "qa", SHA, QA_ORIGIN)
    assert not output.exists()


def test_release_dispatch_cannot_use_an_unprotected_branch(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("GitHub must not be queried for an untrusted dispatch")
    monkeypatch.setattr(release.subprocess, "run", unexpected)
    with pytest.raises(ValueError):
        release.verify_ci(SHA, {"GITHUB_REF": "refs/heads/feature", "GITHUB_SHA": SHA,
                               "GITHUB_REPOSITORY": "suhasaitham22/Oryveta",
                               "GITHUB_EVENT_NAME": "workflow_dispatch"})


@pytest.mark.parametrize("defect", ["failure", "missing", "wrong-app", "wrong-commit", "newer-failure"])
def test_release_requires_all_checks_for_exact_revision_and_trusted_app(monkeypatch, defect):
    runs = [{"id": i + 1, "name": name, "app": {"id": 15368}, "head_sha": SHA,
             "status": "completed", "conclusion": "success"}
            for i, name in enumerate(release.REQUIRED_CHECKS)]
    if defect == "missing":
        runs.pop()
    elif defect == "wrong-app":
        runs[-1]["app"] = {"id": 1}
    elif defect == "wrong-commit":
        runs[-1]["head_sha"] = "b" * 40
    elif defect == "newer-failure":
        runs.append(runs[-1] | {"id": 999, "conclusion": "failure"})
    else:
        runs[-1]["conclusion"] = "failure"
    monkeypatch.setattr(release.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        a, 0, json.dumps({"check_runs": runs}), ""))
    with pytest.raises(ValueError):
        release.verify_ci(SHA, {"GITHUB_REF": "refs/heads/main", "GITHUB_SHA": SHA,
                               "GITHUB_REPOSITORY": "suhasaitham22/Oryveta",
                               "GITHUB_EVENT_NAME": "workflow_dispatch"})


@pytest.mark.parametrize("url", [
    "https://site.vercel.app.attacker.test", "https://site.vercel.app/?token=secret",
    "http://site.vercel.app", "https://user:secret@site.vercel.app", "https://site.vercel.app/other",
])
def test_deployment_output_cannot_redirect_canary_credentials_to_another_origin(url):
    with pytest.raises(ValueError):
        release.deployment_url(json.dumps({"url": url}))


@pytest.mark.parametrize("defect", ["wrong-release", "redirect", "backend-success", "wide-csp"])
def test_post_promotion_check_rejects_misleading_deployment_success(monkeypatch, defect):
    def respond(request):
        if request.url.path == "/release.json":
            if defect == "redirect":
                return httpx.Response(302, headers={"location": "https://attacker.invalid"})
            return httpx.Response(200, json=manifest() | ({"commit": "b" * 40}
                                                       if defect == "wrong-release" else {}))
        if request.url.path in {"/api/health", "/auth/local-demo", "/health", "/studio/"}:
            return httpx.Response(200 if defect == "backend-success" else 404)
        origin = "*" if defect == "wide-csp" else QA_ORIGIN
        return httpx.Response(200, text="<h1>Application</h1>", headers={
            "content-type": "text/html", "content-security-policy": f"connect-src 'self' {origin}"})
    real = httpx.Client
    monkeypatch.setattr(release.httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(respond), **kw))
    with pytest.raises(ValueError):
        release.public_smoke("https://stage.vercel.app", "qa", SHA, QA_ORIGIN)


def test_stale_worker_identity_cannot_be_blessed_by_old_canary_credentials(tmp_path):
    environment = {
        "VERCEL_TOKEN": "test-only", "VERCEL_ORG_ID": "test-org",
        "VERCEL_PROJECT_ID": "test-project",
        "VITE_SUPABASE_PUBLISHABLE_KEY": "test-public-key",
        "CANARY_CREDENTIALS_JSON": json.dumps({
            "publishable_key": "test-public-key", "implementation_sha256": "0" * 64,
        }),
    }
    destination = tmp_path / "credentials.json"
    with pytest.raises(ValueError):
        release.prepare_credentials(destination, environment, "preprod")
    assert not destination.exists()
