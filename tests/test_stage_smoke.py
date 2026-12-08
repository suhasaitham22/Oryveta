"""Consumer-visible refusal behavior of the staged delivery canary.

These checks are about what an operator actually observes: which stage/project
pairs are refused, which credential files are refused, which deployed manifests
are refused, what a queue with no worker does, and what the canary is allowed to
put in an error message or a result file. Nothing here asserts that a stand-in
echoed a value back, and nothing here reaches a real service: the HTTP cases run
the script's own client code over httpx's transport interface so the refusals
being measured are the real ones.
"""

import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import stat

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_canary():
    """Import scripts/stage_smoke.py without putting scripts/ on sys.path."""
    path = ROOT / "scripts" / "stage_smoke.py"
    specification = importlib.util.spec_from_file_location("stage_smoke", path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


canary = _load_canary()

PRODUCTION_ORIGIN = "https://nydtmiseclkwauiepqxn.supabase.co"
PRODUCTION_SITE = "https://oryveta.vercel.app"
OTHER_ORIGIN = "https://otherproject00000000.supabase.co"
DEV_ORIGIN = "http://127.0.0.1:54321"
DEV_SITE = "http://127.0.0.1:4173"
COMMIT = "a" * 40
CONFIGURATION = "c" * 64
IMPLEMENTATION = "e" * 64
CANDIDATE = "d" * 64
TREE = "b" * 64
PROJECT = "11111111-2222-4333-8444-555555555555"
RUN = "66666666-7777-4888-8999-aaaaaaaaaaaa"
WORK = "99999999-8888-4777-8666-555555555555"
USER = "12121212-3434-4565-8787-909090909090"
WORKER = "cdcdcdcd-efef-4121-8343-565656565656"
PUBLISHABLE = "sb_publishable_AbCdEfGhIjKlMnOpQrStUv"
SOURCE = "https://github.com/pallets/click"


# ---------------------------------------------------------------------------
# Fixtures built in plain data, so a wrong value is visible in the test
# ---------------------------------------------------------------------------

def credential_values(**overrides):
    values = {"publishable_key": PUBLISHABLE, "email": "canary@example.invalid",
              "password": "Aa1!canary-password", "project_id": PROJECT, "source_url": SOURCE,
              "goal": "Extend one bounded function and keep every existing behavior.",
              "configuration_sha256": CONFIGURATION,
              "implementation_sha256": IMPLEMENTATION}
    values.update(overrides)
    return {key: value for key, value in values.items() if value is not None}


def write_credentials(tmp_path, mode=0o600, **overrides):
    path = tmp_path / "canary.json"
    path.write_text(json.dumps(credential_values(**overrides)), encoding="utf-8")
    path.chmod(mode)
    return path


def release_manifest(**overrides):
    manifest = {"schema_version": 2, "stage": "dev", "commit": COMMIT,
                "supabase_origin": DEV_ORIGIN, "supabase_project_ref": None,
                "auth_configured": True, "execution_enabled": True}
    manifest.update(overrides)
    return manifest


def stage_rows(verdicts=None, drop=(), **artifacts):
    rows = []
    for index, name in enumerate(canary.EVOLVE_STAGE_ORDER):
        if name in drop:
            continue
        if name == "implementation":
            artifact = {"candidate_sha256": CANDIDATE, "patch_sha256": "f" * 64,
                        "changed_paths": ["src/click/utils.py"], "summary": "one bounded change"}
        elif name == "verification":
            artifact = {"candidate_sha256": CANDIDATE, "verification": "passed",
                        "baseline_reproduced": True, "preservation_passed": True,
                        "checks": [{"name": "memoryview-ascii", "passed": True},
                                   {"name": "existing-inputs", "passed": True}]}
        else:
            artifact = {"summary": f"{name} record"}
        artifact.update(artifacts.get(name, {}))
        verdict = (verdicts or {}).get(name, "pass")
        rows.append({"id": f"{index}", "stage": name,
                     "payload": {"schema_version": 1, "source_sha256": TREE,
                                 "config_sha256": CONFIGURATION,
                                 "artifact_sha256": CANDIDATE, "artifact": artifact,
                                 "review": {"verdict": verdict}}})
    return rows


def receipt_manifest(**overrides):
    stage_receipt = {"configuration_sha256": CONFIGURATION,
                     "implementation_sha256": IMPLEMENTATION, "verification": "passed",
                     "candidate_tree_sha256": TREE, "status": "needs_review"}
    stages = {"implementation": {**stage_receipt, "mode": "repair", "model_calls": 7,
                                 "tokens_observed": 40000},
              "verification": {**stage_receipt, "mode": "verification", "model_calls": 0,
                               "tokens_observed": 0, "checks_passed": 8}}
    manifest = {"schema_version": 1, "run_id": RUN, "attempt": 1, "source_sha256": TREE,
                "config_sha256": CONFIGURATION, "candidate_sha256": CANDIDATE,
                "verification_scope": "configured JSON contracts, re-run without a model",
                "stages": stages}
    for key, value in overrides.items():
        if key in ("implementation", "verification"):
            manifest["stages"][key] = {**manifest["stages"][key], **value}
        else:
            manifest[key] = value
    return manifest


def evolve_credentials():
    return {"configuration_sha256": CONFIGURATION, "implementation_sha256": IMPLEMENTATION}


def api(handler, *, authenticated=True):
    headers = {"apikey": PUBLISHABLE}
    if authenticated:
        headers["Authorization"] = "Bearer canary-access-token"
    return httpx.Client(base_url=DEV_ORIGIN, transport=httpx.MockTransport(handler),
                        follow_redirects=False, headers=headers)


def json_response(payload, status=200):
    return httpx.Response(status, json=payload)


# ---------------------------------------------------------------------------
# Stage targeting: dev must never reach production, and the reverse
# ---------------------------------------------------------------------------

def test_the_dev_stage_refuses_the_production_project():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_stage_target("dev", DEV_SITE, PRODUCTION_ORIGIN)
    assert refusal.value.code == "stage_target"


@pytest.mark.parametrize("stage", ["qa", "preprod", "preview", "staging", "Production"])
def test_a_retired_or_unknown_stage_name_is_refused(stage):
    """dev and production are the only stages; no provider term is an alias."""
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_stage_target(stage, PRODUCTION_SITE, PRODUCTION_ORIGIN)
    assert refusal.value.code == "stage_target"


def test_production_stage_requires_the_production_project():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_stage_target("production", PRODUCTION_SITE, OTHER_ORIGIN)
    assert refusal.value.code == "stage_target"
    site, api_origin, ref = canary.check_stage_target(
        "production", PRODUCTION_SITE, PRODUCTION_ORIGIN)
    assert (site, api_origin, ref) == (PRODUCTION_SITE, PRODUCTION_ORIGIN,
                                       canary.PRODUCTION_PROJECT_REF)


def test_the_production_stage_refuses_loopback_services():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_stage_target("production", DEV_SITE, DEV_ORIGIN)
    assert refusal.value.code == "stage_target"


def test_dev_accepts_loopback_and_reports_no_project_reference():
    site, api_origin, ref = canary.check_stage_target(
        "dev", "http://127.0.0.1:4173", "http://127.0.0.1:54321")
    assert (site, api_origin, ref) == ("http://127.0.0.1:4173", "http://127.0.0.1:54321", None)


def test_deployed_origins_must_use_https():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_stage_target("production", "http://oryveta.vercel.app",
                                  PRODUCTION_ORIGIN)
    assert refusal.value.code == "stage_target"


@pytest.mark.parametrize("url", [
    "https://canary:secret@oryveta-dev.example.com",
    "https://oryveta-dev.example.com/workspace/projects",
    "https://oryveta-dev.example.com/?token=abc",
    "https://oryveta-dev.example.com/#fragment",
    "ftp://oryveta-dev.example.com",
    "oryveta-dev.example.com",
])
def test_an_origin_may_not_carry_anything_but_scheme_host_and_port(url):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.origin_of(url)
    assert refusal.value.code == "invalid_origin"


def test_a_hosted_supabase_origin_must_be_a_project_origin():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_stage_target("production", PRODUCTION_SITE,
                                  "https://supabase-proxy.example.com")
    assert refusal.value.code == "stage_target"


def test_the_site_and_supabase_origins_must_be_distinct():
    with pytest.raises(canary.CanaryError):
        canary.check_stage_target("production", PRODUCTION_ORIGIN, PRODUCTION_ORIGIN)


# ---------------------------------------------------------------------------
# Credentials: a browser identity only, from a private file
# ---------------------------------------------------------------------------

def jwt(claims):
    def segment(payload):
        raw = json.dumps(payload).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{segment({'alg': 'HS256', 'typ': 'JWT'})}.{segment(claims)}.signature"


def service_role_jwt():
    return jwt({"iss": "supabase", "role": "service_role"})




@pytest.mark.parametrize("key", [
    "sb_secret_" + "x" * 24,
    "sbp_" + "0" * 40,
])
def test_a_secret_or_personal_key_is_refused_outright(key):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_browser_key(key)
    assert refusal.value.code == "credentials"


def test_a_service_role_key_is_refused_by_its_own_claim():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_browser_key(service_role_jwt())
    assert refusal.value.code == "credentials"




def test_an_unrecognizable_key_is_refused_rather_than_tried():
    with pytest.raises(canary.CanaryError):
        canary.check_browser_key("not-a-supabase-key")


def test_credentials_must_be_a_private_regular_file(tmp_path):
    readable = write_credentials(tmp_path, mode=0o644)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.load_credentials(readable, "analysis")
    assert "0600" in refusal.value.message
    readable.chmod(0o600)
    canary.load_credentials(readable, "evolve")

    link = tmp_path / "link.json"
    link.symlink_to(readable)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.load_credentials(link, "analysis")
    assert "symlink" in refusal.value.message

    directory = tmp_path / "directory"
    directory.mkdir(mode=0o700)
    with pytest.raises(canary.CanaryError):
        canary.load_credentials(directory, "analysis")

    with pytest.raises(canary.CanaryError):
        canary.load_credentials(tmp_path / "absent.json", "analysis")


def test_credentials_refuse_fields_this_canary_does_not_understand(tmp_path):
    path = write_credentials(tmp_path)
    values = json.loads(path.read_text(encoding="utf-8"))
    values["service_role_key"] = "must not be carried here"
    path.write_text(json.dumps(values), encoding="utf-8")
    path.chmod(0o600)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.load_credentials(path, "analysis")
    assert refusal.value.code == "credentials"


@pytest.mark.parametrize("field", ["goal", "configuration_sha256", "implementation_sha256"])
def test_evolve_requires_its_goal_and_configured_digests(tmp_path, field):
    path = write_credentials(tmp_path, **{field: None})
    with pytest.raises(canary.CanaryError) as refusal:
        canary.load_credentials(path, "evolve")
    assert field in refusal.value.message
    # The same file is a complete analysis credential: the extra requirements
    # belong to the Evolve flow, not to every stage.
    canary.load_credentials(path, "analysis")


@pytest.mark.parametrize("overrides", [
    {"source_url": "https://gitlab.com/pallets/click"},
    {"source_url": "http://github.com/pallets/click"},
    {"source_url": "https://github.com/pallets/click/tree/main"},
    {"project_id": "not-a-uuid"},
    {"email": "two addresses@example.invalid, other@example.invalid"},
    {"configuration_sha256": "C" * 64},
    {"implementation_sha256": "0" * 63},
])
def test_malformed_credential_values_are_refused(tmp_path, overrides):
    path = write_credentials(tmp_path, **overrides)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.load_credentials(path, "evolve")
    assert refusal.value.code == "credentials"


def test_an_unreadable_credentials_file_never_echoes_its_own_contents(tmp_path):
    path = tmp_path / "canary.json"
    path.write_text('{"password": "super-secret-canary-password" ', encoding="utf-8")
    path.chmod(0o600)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.load_credentials(path, "analysis")
    assert "super-secret-canary-password" not in str(refusal.value)
    assert "password" not in refusal.value.message


@pytest.mark.parametrize("goal", ["", "   ", "x" * (canary.GOAL_LIMIT + 1), "bad\x00byte"])
def test_an_unusable_goal_is_refused_before_anything_is_submitted(goal):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.goal_text(goal)
    assert refusal.value.code == "credentials"


# ---------------------------------------------------------------------------
# The deployed manifest decides whether this deployment may be canaried at all
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("overrides,code", [
    ({"stage": "preview"}, "release_manifest"),
    ({"stage": "qa"}, "release_manifest"),
    ({"stage": "production"}, "release_manifest"),
    ({"commit": "b" * 40}, "stale_identity"),
    ({"commit": "local"}, "stale_identity"),
    ({"supabase_origin": PRODUCTION_ORIGIN}, "release_manifest"),
    ({"supabase_project_ref": canary.PRODUCTION_PROJECT_REF}, "release_manifest"),
    ({"supabase_project_ref": "qaqaqaqaqaqaqaqaqaqa"}, "release_manifest"),
    ({"auth_configured": False}, "release_manifest"),
    ({"schema_version": 1}, "release_manifest"),
    ({"schema_version": 3}, "release_manifest"),
    ({"execution_enabled": False}, "execution_disabled"),
    ({"execution_enabled": None}, "execution_disabled"),
])
def test_a_miswired_deployment_is_rejected_before_any_mutation(overrides, code):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_release(release_manifest(**overrides), stage="dev", commit=COMMIT,
                             supabase_origin=DEV_ORIGIN, project_ref=None)
    assert refusal.value.code == code


def test_a_manifest_carrying_a_key_is_rejected_as_a_packaging_defect():
    manifest = release_manifest(publishable_key=PUBLISHABLE)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_release(manifest, stage="dev", commit=COMMIT,
                             supabase_origin=DEV_ORIGIN, project_ref=None)
    assert refusal.value.code == "release_manifest"


def test_an_incomplete_manifest_is_refused():
    manifest = release_manifest()
    del manifest["supabase_origin"]
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_release(manifest, stage="dev", commit=COMMIT,
                             supabase_origin=DEV_ORIGIN, project_ref=None)
    assert refusal.value.code == "release_manifest"


def test_the_manifest_is_read_under_a_hard_size_bound():
    oversized = b"{" + b" " * (canary.MAX_RELEASE_BYTES + 64) + b"}"

    def handler(request):
        return httpx.Response(200, content=oversized)

    with httpx.Client(base_url=PRODUCTION_SITE, transport=httpx.MockTransport(handler),
                      follow_redirects=False) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.read_release(client)
    assert refusal.value.code == "bounded_response"


def test_a_redirected_manifest_is_never_followed():
    def handler(request):
        return httpx.Response(302, headers={"location": "https://elsewhere.example.com/x.json"})

    with httpx.Client(base_url=PRODUCTION_SITE, transport=httpx.MockTransport(handler),
                      follow_redirects=False) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.read_release(client)
    assert refusal.value.code == "cross_origin"


def test_a_manifest_that_is_not_json_is_refused():
    def handler(request):
        return httpx.Response(200, content=b"<!doctype html><title>login</title>")

    with httpx.Client(base_url=PRODUCTION_SITE, transport=httpx.MockTransport(handler),
                      follow_redirects=False) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.read_release(client)
    assert refusal.value.code == "release_manifest"


def test_an_enabled_isolated_dev_release_is_still_admitted():
    """The execution gate must not disable the real dev canary it protects."""
    canary.check_release(release_manifest(), stage="dev", commit=COMMIT,
                         supabase_origin=DEV_ORIGIN, project_ref=None)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_release(release_manifest(execution_enabled=False), stage="dev",
                             commit=COMMIT, supabase_origin=DEV_ORIGIN, project_ref=None)
    assert refusal.value.code == "execution_disabled"


def test_a_release_with_execution_off_is_refused_before_any_auth_or_submission(monkeypatch):
    """The operator kept production execution off, so nothing may be submitted.

    Any Supabase client at all would mean a session, a session injection or a
    submission became reachable, so building one is made an outright failure.
    """
    requested = []

    def transport(request):
        requested.append(request.url.path)
        return httpx.Response(200, json=release_manifest(
            stage="production", supabase_origin=PRODUCTION_ORIGIN,
            supabase_project_ref=canary.PRODUCTION_PROJECT_REF, execution_enabled=False))

    real = httpx.Client
    monkeypatch.setattr(canary.httpx, "Client", lambda **kwargs: real(
        transport=httpx.MockTransport(transport), **kwargs))

    def refuse(*args, **kwargs):
        raise AssertionError("execution is off; no Supabase authority may be built")

    monkeypatch.setattr(canary, "password_session", refuse)
    monkeypatch.setattr(canary, "api_client", refuse)
    args = canary.arguments(base_argv(**{
        "--stage": "production", "--site-origin": PRODUCTION_SITE,
        "--supabase-origin": PRODUCTION_ORIGIN, "--kind": "evolve"}))
    result = {}
    with pytest.raises(canary.CanaryError) as refusal:
        canary.run(args, PRODUCTION_SITE, PRODUCTION_ORIGIN, canary.PRODUCTION_PROJECT_REF,
                   credential_values(), canary.Secrets(), "", result)
    assert refusal.value.code == "execution_disabled"
    assert requested == [canary.RELEASE_PATH]
    assert "work_item_id" not in result and "browser_submitted" not in result


# ---------------------------------------------------------------------------
# Site-only protection bypass stays on the site
# ---------------------------------------------------------------------------

def test_the_site_bypass_secret_is_never_sent_to_another_origin():
    hook = canary.site_header_guard(PRODUCTION_SITE)
    allowed = httpx.Request("GET", PRODUCTION_SITE + "/release.json",
                            headers={canary.BYPASS_HEADER: "bypass-secret"})
    hook(allowed)
    for url in (DEV_ORIGIN + "/rest/v1/projects", "https://elsewhere.example.com/release.json"):
        leaking = httpx.Request("GET", url, headers={canary.BYPASS_HEADER: "bypass-secret"})
        with pytest.raises(canary.CanaryError) as refusal:
            hook(leaking)
        assert refusal.value.code == "cross_origin"


def test_the_site_client_never_sends_its_bypass_secret_across_a_redirect(monkeypatch):
    visited = []

    def transport(request):
        visited.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://attacker.invalid/release.json"})

    real = httpx.Client
    monkeypatch.setattr(canary.httpx, "Client", lambda **kwargs: real(
        transport=httpx.MockTransport(transport), **kwargs))
    with canary.site_client(PRODUCTION_SITE, "bypass-secret") as client:
        with pytest.raises(canary.CanaryError):
            canary.read_release(client)
    assert visited == [PRODUCTION_SITE + "/release.json"]




def test_browser_requests_are_scoped_to_the_site_origin_only():
    """The bypass header must travel per request origin, not per browser context."""
    class Request:
        def __init__(self, url):
            self.url = url
            self.headers = {"accept": "*/*"}

    class Route:
        def __init__(self):
            self.sent = None

        def continue_(self, **kwargs):
            self.sent = kwargs.get("headers", {})

    handler = canary.bypass_route(PRODUCTION_SITE, "bypass-secret")
    site_route = Route()
    handler(site_route, Request(PRODUCTION_SITE + "/assets/index.js"))
    assert site_route.sent[canary.BYPASS_HEADER] == "bypass-secret"

    for url in (DEV_ORIGIN + "/rest/v1/rpc/submit_evolve_work",
                "https://elsewhere.example.com/beacon"):
        other = Route()
        handler(other, Request(url))
        assert canary.BYPASS_HEADER not in (other.sent or {})


def test_a_page_that_calls_another_supabase_project_is_a_failure():
    observed = canary.BrowserRequests()
    observed.record(DEV_SITE + "/workspace/projects")
    observed.record(PRODUCTION_ORIGIN + "/rest/v1/projects?id=eq.1")
    with pytest.raises(canary.CanaryError) as refusal:
        observed.check("dev", DEV_ORIGIN)
    assert refusal.value.code == "cross_origin"


def test_a_dev_page_may_not_touch_production_at_all():
    observed = canary.BrowserRequests()
    observed.record(DEV_SITE + "/")
    observed.record(DEV_ORIGIN + "/rest/v1/projects")
    observed.record(PRODUCTION_ORIGIN + "/favicon.ico")
    with pytest.raises(canary.CanaryError) as refusal:
        observed.check("dev", DEV_ORIGIN)
    assert refusal.value.code == "cross_origin"




# ---------------------------------------------------------------------------
# Error text is an operation and a status code, never a body
# ---------------------------------------------------------------------------

def test_a_failed_request_never_reports_the_response_body():
    body = {"message": "permission denied for relation work_items", "hint": PUBLISHABLE}
    response = httpx.Response(403, json=body, request=httpx.Request("GET", DEV_ORIGIN))
    with pytest.raises(canary.CanaryError) as refusal:
        canary.ok(response, "reading the canary work item")
    assert refusal.value.code == "http"
    assert PUBLISHABLE not in refusal.value.message
    assert body["message"] not in refusal.value.message


def test_a_request_expected_to_be_refused_fails_when_it_succeeds():
    response = httpx.Response(200, json=[{"id": 1}], request=httpx.Request("PATCH", DEV_ORIGIN))
    with pytest.raises(canary.CanaryError) as refusal:
        canary.refused(response, "rewriting a recorded Evolve stage")
    assert refusal.value.code == "authorization"
    canary.refused(httpx.Response(401, request=httpx.Request("PATCH", DEV_ORIGIN)), "x")


def test_a_transport_failure_reports_a_type_and_not_a_url():
    def handler(request):
        raise httpx.ConnectError("connection refused to https://user:pass@host/path")

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.rows(client, "projects", "the canary project", id=f"eq.{PROJECT}")
    assert refusal.value.code == "transport"
    assert "user:pass" not in refusal.value.message


# ---------------------------------------------------------------------------
# Preflight: isolation, authority and a real worker, before any work exists
# ---------------------------------------------------------------------------

def preflight_handler(*, project=None, membership=None, workers=None, inflight=None):
    project = project if project is not None else [
        {"id": PROJECT, "name": "Dev canary", "kind": "evolve", "source_url": SOURCE,
         "workspace_id": PROJECT}]
    membership = membership if membership is not None else [{"role": "owner"}]
    workers = workers if workers is not None else [
        {"id": "w1", "worker_user_id": WORKER, "enabled": True}]
    inflight = inflight if inflight is not None else []
    tables = {"projects": project, "project_memberships": membership,
              "project_workers": workers, "work_items": inflight}

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name in tables:
            return json_response(tables[name])
        return httpx.Response(404, json={"message": "not found"})

    return handler


def test_a_project_with_no_enabled_worker_cannot_be_canaried():
    with api(preflight_handler(workers=[])) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.preflight(client, credential_values(), USER, "evolve")
    assert refusal.value.code == "no_worker"


def test_the_canary_identity_may_not_be_its_own_worker():
    workers = [{"id": "w1", "worker_user_id": USER, "enabled": True}]
    with api(preflight_handler(workers=workers)) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.preflight(client, credential_values(), USER, "evolve")
    assert refusal.value.code == "no_worker"


def test_a_project_whose_source_is_not_the_authorized_source_is_refused():
    project = [{"id": PROJECT, "name": "Dev canary", "kind": "evolve",
                "source_url": "https://github.com/pallets/flask", "workspace_id": PROJECT}]
    with api(preflight_handler(project=project)) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.preflight(client, credential_values(), USER, "analysis")
    assert refusal.value.code == "source_mismatch"


def test_a_missing_canary_project_is_a_missing_record_not_a_silent_skip():
    with api(preflight_handler(project=[])) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.preflight(client, credential_values(), USER, "analysis")
    assert refusal.value.code == "missing_record"


@pytest.mark.parametrize("role,kind", [("engineer", "evolve"), ("viewer", "analysis"),
                                       ("reviewer", "analysis")])
def test_an_identity_without_the_needed_role_is_refused(role, kind):
    with api(preflight_handler(membership=[{"role": role}])) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.preflight(client, credential_values(), USER, kind)
    assert refusal.value.code == "authority"


def test_open_work_already_in_the_canary_project_blocks_a_shared_queue():
    inflight = [{"id": WORK, "status": "running"}]
    with api(preflight_handler(inflight=inflight)) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.preflight(client, credential_values(), USER, "analysis")
    assert refusal.value.code == "isolation"




def test_the_publishable_key_alone_must_reveal_no_private_row():
    def handler(request):
        if request.url.path.endswith("work_items"):
            return json_response([{"id": WORK}])
        return httpx.Response(401, json={"message": "permission denied"})

    with api(handler, authenticated=False) as anonymous:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.check_anonymous_isolation(anonymous, PROJECT, WORK)
    assert refusal.value.code == "isolation"




# ---------------------------------------------------------------------------
# A queue nobody serves is a failure, and only our own work is cancelled
# ---------------------------------------------------------------------------

def test_a_queue_with_no_worker_fails_as_no_worker_rather_than_timing_out():
    def handler(request):
        if request.url.path.endswith("work_items"):
            return json_response([{"id": WORK, "status": "queued", "attempts": 0,
                                   "created_by": USER, "error_code": None}])
        return json_response([])

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.await_status(client, WORK, frozenset({"succeeded"}), canary.Deadline(0.0))
    assert refusal.value.code == "no_worker"


def test_a_stalled_attempt_times_out_instead_of_waiting_forever():
    def handler(request):
        if request.url.path.endswith("work_items"):
            return json_response([{"id": WORK, "status": "running", "attempts": 1,
                                   "created_by": USER, "error_code": None}])
        return json_response([{"id": RUN, "attempt": 1, "status": "running"}])

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.await_status(client, WORK, frozenset({"succeeded"}), canary.Deadline(0.0))
    assert refusal.value.code == "timeout"


@pytest.mark.parametrize("status,code", [("failed", "verification_failed"),
                                         ("cancelled", None)])
def test_a_settled_failure_is_reported_with_its_server_error_code(status, code):
    def handler(request):
        return json_response([{"id": WORK, "status": status, "attempts": 1,
                               "created_by": USER, "error_code": code}])

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.await_status(client, WORK, frozenset({"awaiting_approval"}),
                               canary.Deadline(5.0))
    assert refusal.value.code == "work_failed"
    assert status in refusal.value.message
    if code:
        assert code in refusal.value.message


def test_only_this_invocations_own_open_work_is_ever_cancelled():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("work_items"):
            return json_response([{"id": WORK, "status": "running",
                                   "created_by": "someone-else"}])
        return json_response([{"work_item_id": WORK, "status": "cancelled"}])

    with api(handler) as client:
        assert canary.cancel_own_work(client, WORK, USER) == "not_owned"
    assert all(path != "/rest/v1/rpc/cancel_work_item" for _, path in calls)


def test_a_terminal_work_item_is_not_cancelled_again():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return json_response([{"id": WORK, "status": "succeeded", "created_by": USER}])

    with api(handler) as client:
        assert canary.cancel_own_work(client, WORK, USER) == "already_terminal"
    assert "/rest/v1/rpc/cancel_work_item" not in calls




# ---------------------------------------------------------------------------
# Evolve evidence: complete, passing, immutable, exactly hashed
# ---------------------------------------------------------------------------



@pytest.mark.parametrize("missing", ["verification", "audit", "learning_review"])
def test_a_pipeline_missing_a_stage_is_refused(missing):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_evolve_stages(stage_rows(drop=(missing,)), evolve_credentials())
    assert refusal.value.code == "missing_record"


@pytest.mark.parametrize("stage", ["requirements", "implementation", "learning_review"])
def test_a_refused_review_can_never_become_an_approvable_candidate(stage):
    rows = stage_rows(verdicts={stage: "revise"})
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_evolve_stages(rows, evolve_credentials())
    assert refusal.value.code == "review_failed"


def test_stages_produced_under_another_configuration_are_refused():
    rows = stage_rows()
    rows[3]["payload"]["config_sha256"] = "9" * 64
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_evolve_stages(rows, evolve_credentials())
    assert refusal.value.code == "wrong_hash"


def test_a_verification_that_did_not_reproduce_or_preserve_is_refused():
    for field in ("baseline_reproduced", "preservation_passed"):
        rows = stage_rows(verification={field: False})
        with pytest.raises(canary.CanaryError) as refusal:
            canary.check_evolve_stages(rows, evolve_credentials())
        assert refusal.value.code == "review_failed"


def test_a_failing_configured_check_is_refused():
    rows = stage_rows(verification={"checks": [{"name": "strided-memoryview", "passed": False}]})
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_evolve_stages(rows, evolve_credentials())
    assert refusal.value.code == "review_failed"


def test_a_verification_bound_to_another_candidate_is_refused():
    rows = stage_rows(verification={"candidate_sha256": "7" * 64})
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_evolve_stages(rows, evolve_credentials())
    assert refusal.value.code == "wrong_hash"


def test_an_artifact_record_must_match_its_own_private_storage_path():
    good = {"run_id": RUN, "kind": "candidate", "sha256": CANDIDATE,
            "storage_path": f"{RUN}/candidate/{CANDIDATE}"}
    assert canary.artifact_storage_path(good) == f"{RUN}/candidate/{CANDIDATE}"
    moved = {**good, "storage_path": f"{RUN}/candidate/{'0' * 64}"}
    with pytest.raises(canary.CanaryError) as refusal:
        canary.artifact_storage_path(moved)
    assert refusal.value.code == "wrong_hash"
    for broken in ({**good, "run_id": "not-a-uuid"}, {**good, "sha256": "short"},
                   {**good, "kind": "../../etc"}):
        with pytest.raises(canary.CanaryError):
            canary.artifact_storage_path(broken)


def test_a_recorded_stage_that_changed_after_a_refused_write_is_a_failure():
    stage = {"id": "1", "stage": "implementation",
             "payload": {"artifact_sha256": CANDIDATE}}

    def handler(request):
        if request.method in ("PATCH", "DELETE"):
            return httpx.Response(401, json={"message": "permission denied"})
        return json_response([{"id": "1", "stage": "implementation",
                               "payload": {"artifact_sha256": "0" * 64}}])

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.check_stage_immutability(client, stage)
    assert refusal.value.code == "immutability"


def test_a_writable_stage_table_is_a_failure():
    stage = {"id": "1", "stage": "implementation",
             "payload": {"artifact_sha256": CANDIDATE}}

    def handler(request):
        return json_response([stage])

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.check_stage_immutability(client, stage)
    assert refusal.value.code == "authorization"




# ---------------------------------------------------------------------------
# The sanitized receipt must name the configured identities and no model work
# ---------------------------------------------------------------------------



@pytest.mark.parametrize("overrides", [
    {"config_sha256": "9" * 64},
    {"candidate_sha256": "9" * 64},
    {"run_id": "22222222-3333-4444-8555-666666666666"},
    {"implementation": {"configuration_sha256": "9" * 64}},
    {"verification": {"configuration_sha256": "9" * 64}},
    {"implementation": {"implementation_sha256": "9" * 64}},
    {"verification": {"implementation_sha256": "9" * 64}},
    {"verification": {"candidate_tree_sha256": "9" * 64}},
])
def test_a_receipt_naming_other_identities_is_refused(overrides):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_receipt(receipt_manifest(**overrides), evolve_credentials(),
                             candidate_sha256=CANDIDATE, run_id=RUN)
    assert refusal.value.code == "wrong_hash"


@pytest.mark.parametrize("model_work", [{"model_calls": 1}, {"tokens_observed": 12},
                                        {"model_calls": None}])
def test_a_verification_that_called_a_model_is_refused(model_work):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_receipt(receipt_manifest(verification=model_work), evolve_credentials(),
                             candidate_sha256=CANDIDATE, run_id=RUN)
    assert refusal.value.code == "verification"


def test_a_verification_receipt_from_another_mode_is_refused():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_receipt(receipt_manifest(verification={"mode": "repair"}),
                             evolve_credentials(), candidate_sha256=CANDIDATE, run_id=RUN)
    assert refusal.value.code == "missing_record"


def test_a_receipt_without_both_stage_receipts_is_refused():
    manifest = receipt_manifest()
    del manifest["stages"]["verification"]
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_receipt(manifest, evolve_credentials(), candidate_sha256=CANDIDATE,
                             run_id=RUN)
    assert refusal.value.code == "missing_record"
    with pytest.raises(canary.CanaryError):
        canary.check_receipt({"schema_version": 1, "run_id": RUN}, evolve_credentials(),
                             candidate_sha256=CANDIDATE, run_id=RUN)


@pytest.mark.parametrize("overrides,code", [
    ({"verification": {"verification": "not_accepted"}}, "review_failed"),
    ({"verification": {"status": "failed"}}, "review_failed"),
    ({"verification": {"checks_passed": 0}}, "review_failed"),
    ({"implementation": {"verification": "not_accepted"}}, "review_failed"),
])
def test_a_receipt_that_does_not_record_a_pass_is_refused(overrides, code):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_receipt(receipt_manifest(**overrides), evolve_credentials(),
                             candidate_sha256=CANDIDATE, run_id=RUN)
    assert refusal.value.code == code


# ---------------------------------------------------------------------------
# Private artifacts: hashed, length-checked, and never publicly readable
# ---------------------------------------------------------------------------

def artifact_records(body):
    digest = hashlib.sha256(body).hexdigest()
    return [{"id": kind, "run_id": RUN, "kind": kind, "sha256": digest, "bytes": len(body),
             "storage_path": f"{RUN}/{kind}/{digest}"}
            for kind in canary.EVOLVE_ARTIFACT_KINDS]


def test_a_missing_or_duplicated_candidate_archive_is_refused():
    body = json.dumps(receipt_manifest()).encode("utf-8")
    records = artifact_records(body)

    def handler(request):
        return httpx.Response(200, content=body)

    with api(handler) as client, api(handler, authenticated=False) as anonymous:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.download_evolve_artifacts(client, anonymous,
                                             [r for r in records if r["kind"] != "candidate"])
        assert refusal.value.code == "missing_record"
        with pytest.raises(canary.CanaryError) as refusal:
            canary.download_evolve_artifacts(client, anonymous, records + [records[0]])
        assert refusal.value.code == "missing_record"


def test_an_artifact_whose_bytes_do_not_hash_to_its_record_is_refused():
    body = b"the stored bytes"
    records = artifact_records(body)

    def handler(request):
        return httpx.Response(200, content=b"different stored bytes")

    with api(handler) as client, api(handler, authenticated=False) as anonymous:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.download_evolve_artifacts(client, anonymous, records)
    assert refusal.value.code == "wrong_hash"


def test_a_publicly_readable_private_artifact_is_a_failure():
    body = json.dumps(receipt_manifest()).encode("utf-8")
    records = artifact_records(body)

    def handler(request):
        return httpx.Response(200, content=body)

    with api(handler) as client, api(handler, authenticated=False) as anonymous:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.download_evolve_artifacts(client, anonymous, records)
    assert refusal.value.code == "authorization"




def test_an_oversized_artifact_is_refused_rather_than_buffered():
    def handler(request):
        return httpx.Response(200, content=b"x" * 2048)

    with api(handler) as client:
        with pytest.raises(canary.CanaryError) as refusal:
            canary.stream_bytes(client, "/storage/v1/object/authenticated/x", 1024,
                                "the private candidate artifact")
    assert refusal.value.code == "bounded_response"


# ---------------------------------------------------------------------------
# Completed analysis evidence
# ---------------------------------------------------------------------------

def analysis_run(**overrides):
    run = {"id": RUN, "status": "succeeded", "worker_user_id": WORKER,
           "source_ref": "github.com/pallets/click", "source_commit": COMMIT,
           "result": {"summary": {"source_files_analyzed": 91, "files_skipped": 3,
                                  "findings_count": 7}}}
    run.update(overrides)
    return run


def analysis_item(**overrides):
    item = {"id": WORK, "status": "succeeded", "pinned_source_commit": COMMIT}
    item.update(overrides)
    return item


def enabled_workers():
    return [{"id": "w1", "worker_user_id": WORKER, "enabled": True}]




@pytest.mark.parametrize("overrides,code", [
    ({"status": "failed"}, "work_failed"),
    ({"worker_user_id": "77777777-8888-4999-8000-111111111111"}, "no_worker"),
    ({"source_ref": "github.com/pallets/flask"}, "source_mismatch"),
    ({"source_commit": "not-a-commit"}, "missing_record"),
    ({"result": {}}, "missing_record"),
    ({"result": {"summary": {"source_files_analyzed": 0}}}, "work_failed"),
    ({"lease_token": "leaked"}, "disclosure"),
])
def test_an_unacceptable_analysis_attempt_is_refused(overrides, code):
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_analysis_run(analysis_item(), analysis_run(**overrides),
                                  credential_values(), enabled_workers())
    assert refusal.value.code == code


def test_an_attempt_that_analysed_an_unpinned_commit_is_a_stale_identity():
    with pytest.raises(canary.CanaryError) as refusal:
        canary.check_analysis_run(analysis_item(pinned_source_commit="b" * 40), analysis_run(),
                                  credential_values(), enabled_workers())
    assert refusal.value.code == "stale_identity"


# ---------------------------------------------------------------------------
# The result file
# ---------------------------------------------------------------------------

def test_the_result_file_is_private_json_at_the_named_path(tmp_path):
    secrets = canary.Secrets()
    path = tmp_path / "nested" / "stage-result.json"
    canary.write_result(path, {"status": "passed", "stage": "dev"}, secrets)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "passed"
    assert path.is_file()


def test_a_result_that_would_disclose_a_secret_is_never_written(tmp_path):
    secrets = canary.Secrets()
    secrets.add("the canary password", "super-secret-canary-password")
    path = tmp_path / "stage-result.json"
    with pytest.raises(canary.CanaryError) as refusal:
        canary.write_result(path, {"note": "password super-secret-canary-password"}, secrets)
    assert refusal.value.code == "disclosure"
    assert not path.exists()


def test_an_unbounded_result_is_refused(tmp_path):
    secrets = canary.Secrets()
    path = tmp_path / "stage-result.json"
    with pytest.raises(canary.CanaryError) as refusal:
        canary.write_result(path, {"findings": ["x" * 1024] * 128}, secrets)
    assert refusal.value.code == "result_limit"
    assert not path.exists()


def test_the_result_path_may_not_be_a_symlink_or_a_directory(tmp_path):
    secrets = canary.Secrets()
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(canary.CanaryError) as refusal:
        canary.write_result(link, {"status": "passed"}, secrets)
    assert refusal.value.code == "result_path"
    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(canary.CanaryError):
        canary.write_result(directory, {"status": "passed"}, secrets)


def test_an_existing_result_file_is_rewritten_privately(tmp_path):
    secrets = canary.Secrets()
    path = tmp_path / "stage-result.json"
    path.write_text("stale", encoding="utf-8")
    path.chmod(0o644)
    canary.write_result(path, {"status": "failed"}, secrets)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text(encoding="utf-8")) == {"status": "failed"}


def test_secrets_are_named_rather_than_reprinted_when_scrubbed():
    secrets = canary.Secrets()
    secrets.add("the canary access_token", "token-value")
    scrubbed = secrets.scrub("reading failed with token-value")
    assert "token-value" not in scrubbed


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def base_argv(**overrides):
    values = {"--stage": "dev", "--site-origin": DEV_SITE, "--supabase-origin": DEV_ORIGIN,
              "--commit": COMMIT, "--kind": "analysis", "--credentials": "/private/canary.json",
              "--output": "/tmp/stage-result.json"}
    values.update(overrides)
    argv = []
    for flag, value in values.items():
        if value is not None:
            argv.extend([flag, value])
    return argv




@pytest.mark.parametrize("overrides", [
    {"--commit": "local"},
    {"--commit": "A" * 40},
    {"--commit": "a" * 39},
    {"--stage": "preview"},
    {"--stage": "qa"},
    {"--stage": "preprod"},
    {"--kind": "repair"},
    {"--timeout-seconds": "5"},
    {"--timeout-seconds": "100000"},
    {"--output": None},
    {"--credentials": None},
])
def test_an_unusable_invocation_exits_nonzero_without_running(overrides):
    with pytest.raises(SystemExit) as exit_code:
        canary.arguments(base_argv(**overrides))
    assert exit_code.value.code != 0


def test_a_refusal_before_any_network_call_still_writes_a_sanitized_result(tmp_path, monkeypatch):
    """An operator reads the result file, so a refusal must appear in it."""
    monkeypatch.delenv(canary.BYPASS_ENVIRONMENT, raising=False)
    output = tmp_path / "stage-result.json"
    credentials = write_credentials(tmp_path, mode=0o644)
    code = canary.main(base_argv(**{"--credentials": str(credentials),
                                    "--output": str(output)}))
    assert code == 1
    recorded = json.loads(output.read_text(encoding="utf-8"))
    assert recorded["status"] == "failed"
    assert recorded["failure"]["code"] == "credentials"
    assert recorded["stage"] == "dev" and recorded["kind"] == "analysis"
    assert "password" not in output.read_text(encoding="utf-8")
    assert stat.S_IMODE(output.stat().st_mode) == 0o600


def test_a_production_target_refusal_is_reported_as_a_stage_failure(tmp_path, monkeypatch):
    monkeypatch.delenv(canary.BYPASS_ENVIRONMENT, raising=False)
    output = tmp_path / "stage-result.json"
    credentials = write_credentials(tmp_path)
    code = canary.main(base_argv(**{"--credentials": str(credentials),
                                    "--output": str(output),
                                    "--supabase-origin": PRODUCTION_ORIGIN}))
    assert code == 1
    recorded = json.loads(output.read_text(encoding="utf-8"))
    assert recorded["failure"]["code"] == "stage_target"
    assert canary.PRODUCTION_PROJECT_REF not in json.dumps(recorded)


def test_the_bypass_secret_never_reaches_the_result_file(tmp_path, monkeypatch):
    monkeypatch.setenv(canary.BYPASS_ENVIRONMENT, "bypass-secret-value")
    output = tmp_path / "stage-result.json"
    credentials = write_credentials(tmp_path, publishable_key=service_role_jwt())
    code = canary.main(base_argv(**{"--credentials": str(credentials),
                                    "--output": str(output)}))
    assert code == 1
    text = output.read_text(encoding="utf-8")
    assert "bypass-secret-value" not in text
    assert json.loads(text)["failure"]["code"] == "credentials"


def test_a_canary_result_never_carries_a_credential_shaped_value():
    """Whatever a stage reports, the operator's result file stays publishable."""
    secrets = canary.Secrets()
    secrets.add("the canary password", "Aa1!canary-password")
    secrets.add("the canary access_token", "header.payload.signature")
    for value in ("Aa1!canary-password", "header.payload.signature"):
        with pytest.raises(canary.CanaryError) as refusal:
            secrets.assert_absent("the canary result", f'{{"note": "{value}"}}')
        assert refusal.value.code == "disclosure"


def test_ipv6_dev_origins_remain_valid_for_scoped_http_requests():
    site, api_origin, ref = canary.check_stage_target(
        "dev", "http://[::1]:4173", "http://[::1]:54321")
    request = httpx.Request("GET", site + "/release.json",
                           headers={canary.BYPASS_HEADER: "local-test"})
    canary.site_header_guard(site)(request)
    assert request.url.host == "::1"
    assert canary.string_origin(str(request.url)) == site
    assert httpx.URL(api_origin).port == 54321
    assert ref is None
