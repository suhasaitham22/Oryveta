"""Consumer-visible behavior of the read-only production verifier.

These checks are about what an operator actually observes: which reviewed
profiles are refused, what the bounded wait is allowed to spend time on, which
deployment defects are reported instead of retried away, that nothing but
bounded GETs ever leave the process, and that the one manual helper refuses to
prepare anything while production execution is off. The HTTP cases run the
script's own client code over httpx's transport interface, so the refusals being
measured are the real ones.
"""
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_verifier():
    """Import scripts/release_frontend.py without putting scripts/ on sys.path."""
    path = ROOT / "scripts" / "release_frontend.py"
    specification = importlib.util.spec_from_file_location("release_frontend", path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


release = _load_verifier()

SITE = "https://oryveta.vercel.app"
SITE_HOST = "oryveta.vercel.app"
PROJECT_REF = release.PRODUCTION_PROJECT_REF
API = f"https://{PROJECT_REF}.supabase.co"
SHA = "a" * 40
OTHER_SHA = "b" * 40
KEY = "sb_publishable_-iMwv7z7moDQ2l84q64K5g_8NopqeMg"
CSP = ("default-src 'self'; script-src 'self'; "
       f"connect-src 'self' {API}; "
       "img-src 'self' data:; object-src 'none'; base-uri 'self'; "
       "frame-ancestors 'none'; form-action 'self'")
SETTINGS = {"external": {"email": True, "github": True, "google": False,
                         "anonymous_users": False},
            "disable_signup": False, "mailer_autoconfirm": False}


# ---------------------------------------------------------------------------
# Fixtures built in plain data, so a wrong value is visible in the test
# ---------------------------------------------------------------------------

def profile_values(drop=(), **overrides):
    values = {"schema_version": 1, "stage": "production",
              "repository": release.PRODUCTION_REPOSITORY, "branch": "main",
              "site_origin": SITE, "supabase_origin": API,
              "supabase_project_ref": PROJECT_REF, "supabase_publishable_key": KEY,
              "execution_enabled": False}
    values.update(overrides)
    for name in drop:
        values.pop(name, None)
    return values


def write_profile(tmp_path, **overrides):
    path = tmp_path / "production.json"
    path.write_text(json.dumps(profile_values(**overrides), indent=2) + "\n", encoding="utf-8")
    return path


def manifest_values(drop=(), **overrides):
    values = {"schema_version": 2, "stage": "production", "commit": SHA,
              "supabase_origin": API, "supabase_project_ref": PROJECT_REF,
              "auth_configured": True, "execution_enabled": False}
    values.update(overrides)
    for name in drop:
        values.pop(name, None)
    return values


def responder(*, manifests=None, route_status=200, route_type="text/html", csp=CSP,
              reserved_status=404, settings=SETTINGS, settings_status=200, calls=None):
    """One deployed site plus its Auth project, over httpx's transport interface.

    `manifests` is served in order; the last entry keeps answering, which is how
    a Git promotion that lands part-way through the wait is modelled. An entry
    may be a raw httpx.Response to model an unreadable or redirected manifest.
    """
    served = list(manifests) if manifests else [manifest_values()]

    def respond(request):
        if calls is not None:
            calls.append({"method": request.method, "host": request.url.host,
                          "path": request.url.path,
                          "bypass": request.headers.get(release.BYPASS_HEADER)})
        if request.url.host != SITE_HOST:
            if request.url.path != release.AUTH_SETTINGS_PATH:
                return httpx.Response(404, json={"message": "not found"})
            if settings_status != 200:
                return httpx.Response(settings_status, json={"message": "unavailable"})
            return httpx.Response(200, json=settings)
        if request.url.path == release.MANIFEST_PATH:
            answer = served[0] if len(served) == 1 else served.pop(0)
            return answer if isinstance(answer, httpx.Response) else httpx.Response(
                200, json=answer)
        if request.url.path in release.RESERVED_PATHS:
            return httpx.Response(reserved_status)
        return httpx.Response(route_status, text="<!doctype html><title>Oryveta</title>",
                              headers={"content-type": route_type,
                                       "content-security-policy": csp})

    return respond


@pytest.fixture
def deployed(monkeypatch):
    """Install one deployment, and make the bounded wait spend no real time."""
    real = httpx.Client
    monkeypatch.setattr(release.time, "sleep", lambda seconds: None)

    def install(respond):
        monkeypatch.setattr(release.httpx, "Client", lambda **kwargs: real(
            transport=httpx.MockTransport(respond), **kwargs))

    return install


def manifest_fetches(calls):
    return [call for call in calls
            if call["host"] == SITE_HOST and call["path"] == release.MANIFEST_PATH]


# ---------------------------------------------------------------------------
# The reviewed profile is the only source of the expected identity
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("overrides", [
    {"stage": "dev"}, {"stage": "preview"}, {"stage": "qa"}, {"stage": "preprod"},
    {"branch": "release"}, {"branch": "ci/preflight-dev-prod"},
    {"repository": "attacker/Oryveta"}, {"repository": "suhasaitham22"},
    {"supabase_project_ref": "p" * 20}, {"supabase_project_ref": "SHORT"},
    {"supabase_origin": "https://other-project-0000.supabase.co"},
    {"supabase_origin": f"http://{PROJECT_REF}.supabase.co"},
    {"supabase_origin": SITE},
    {"site_origin": "http://oryveta.vercel.app"},
    {"site_origin": "https://operator:secret@oryveta.vercel.app"},
    {"site_origin": "https://oryveta.vercel.app/workspace"},
    {"site_origin": "https://oryveta.vercel.app/?token=secret"},
    {"schema_version": 2}, {"schema_version": True},
    {"execution_enabled": "false"}, {"execution_enabled": None},
    {"vercel_token": "must never be carried here"},
])
def test_a_profile_that_is_not_the_reviewed_production_binding_is_refused(overrides):
    with pytest.raises(release.Refusal):
        release.check_profile(profile_values(**overrides))


@pytest.mark.parametrize("field", release.PROFILE_FIELDS)
def test_an_incomplete_profile_is_refused(field):
    with pytest.raises(release.Refusal):
        release.check_profile(profile_values(drop=(field,)))


@pytest.mark.parametrize("key", [
    "sb_secret_" + "x" * 24,
    "sbp_" + "0" * 40,
    "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.signature",
    "service_role",
    "",
])
def test_a_profile_carrying_anything_but_a_publishable_key_is_refused(key):
    with pytest.raises(release.Refusal):
        release.check_profile(profile_values(supabase_publishable_key=key))




def test_a_profile_that_is_not_a_plain_bounded_file_is_refused(tmp_path):
    with pytest.raises(release.Refusal):
        release.load_profile(tmp_path / "absent.json")
    target = write_profile(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(release.Refusal):
        release.load_profile(link)
    oversized = tmp_path / "huge.json"
    oversized.write_text(" " * (release.MAX_PROFILE_BYTES + 1), encoding="utf-8")
    with pytest.raises(release.Refusal):
        release.load_profile(oversized)
    unreadable = tmp_path / "broken.json"
    unreadable.write_text('{"stage": "production"', encoding="utf-8")
    with pytest.raises(release.Refusal):
        release.load_profile(unreadable)


# ---------------------------------------------------------------------------
# The bounded wait is spent only on "another deployment is still served"
# ---------------------------------------------------------------------------

def test_the_wait_is_spent_only_until_the_expected_release_is_served(deployed):
    calls = []
    deployed(responder(calls=calls, manifests=[
        manifest_values(commit=OTHER_SHA),
        httpx.Response(404),
        manifest_values(drop=("execution_enabled",), schema_version=1, commit=OTHER_SHA),
        manifest_values(),
    ]))
    release.verify(release.check_profile(profile_values()), SHA, release.MAX_WAIT_SECONDS)
    assert len(manifest_fetches(calls)) == 4
    for path in release.PUBLIC_ROUTES + release.RESERVED_PATHS:
        assert sum(1 for call in calls if call["path"] == path) == 1


@pytest.mark.parametrize("served", [
    [{"schema_version": 2, "stage": "production", "commit": OTHER_SHA}],
    [httpx.Response(404)],
    [httpx.Response(302, headers={"location": "https://attacker.invalid/release.json"})],
    [httpx.Response(200, text="<!doctype html><title>login</title>",
                    headers={"content-type": "text/html"})],
    [httpx.Response(200, content=b"not json", headers={"content-type": "application/json"})],
    [httpx.Response(200, json=["not", "an", "object"])],
])
def test_a_release_that_never_arrives_fails_as_a_bounded_timeout(deployed, served):
    calls = []
    deployed(responder(calls=calls, manifests=served))
    with pytest.raises(release.Refusal):
        release.verify(release.check_profile(profile_values()), SHA, 0)
    assert len(manifest_fetches(calls)) == 1
    assert not [call for call in calls if call["path"] in release.PUBLIC_ROUTES]


def test_an_oversized_manifest_is_bounded_rather_than_buffered():
    def respond(request):
        return httpx.Response(200, content=b"x" * (release.MAX_MANIFEST_BYTES + 64))

    with httpx.Client(base_url=SITE, transport=httpx.MockTransport(respond),
                      follow_redirects=False) as client:
        with pytest.raises(release.Refusal):
            release.fetch(client, release.MANIFEST_PATH, release.MAX_MANIFEST_BYTES)


# ---------------------------------------------------------------------------
# Once the expected release is served, defects are results, not pending states
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("overrides", [
    {"stage": "dev"}, {"stage": "preview"},
    {"schema_version": 1}, {"schema_version": True},
    {"supabase_origin": "https://other-project-0000.supabase.co"},
    {"supabase_project_ref": "p" * 20},
    {"supabase_project_ref": None},
    {"auth_configured": False},
    {"execution_enabled": True},
    {"supabase_publishable_key": KEY},
])
def test_a_served_release_declaring_another_identity_is_not_retried_away(deployed, overrides):
    calls = []
    deployed(responder(calls=calls, manifests=[manifest_values(**overrides), manifest_values()]))
    with pytest.raises(release.Refusal):
        release.verify(release.check_profile(profile_values()), SHA, release.MAX_WAIT_SECONDS)
    assert len(manifest_fetches(calls)) == 1


def test_a_served_release_missing_a_declared_field_is_refused(deployed):
    deployed(responder(manifests=[manifest_values(drop=("execution_enabled",))]))
    with pytest.raises(release.Refusal):
        release.verify(release.check_profile(profile_values()), SHA, release.MAX_WAIT_SECONDS)


@pytest.mark.parametrize("knobs", [
    {"route_status": 500},
    {"route_status": 302},
    {"route_type": "application/json"},
    {"csp": "default-src 'self'; script-src 'self'; connect-src *; object-src 'none'; "
            "frame-ancestors 'none'"},
    {"csp": f"default-src 'self'; script-src 'self'; connect-src 'self' {API} "
            "https://attacker.invalid; object-src 'none'; frame-ancestors 'none'"},
    {"csp": f"connect-src 'self' {API}"},
    {"csp": ""},
    {"reserved_status": 200},
    {"reserved_status": 500},
    {"settings_status": 500},
    {"settings": {"external": {"email": False, "github": False}}},
    {"settings": {"external": {"anonymous_users": True}}},
    {"settings": {"external": {"google": True, "email": False, "github": False}}},
    {"settings": {"disable_signup": False}},
])
def test_an_application_or_identity_defect_is_reported_rather_than_waited_out(deployed, knobs):
    calls = []
    deployed(responder(calls=calls, **knobs))
    with pytest.raises(release.Refusal):
        release.verify(release.check_profile(profile_values()), SHA, release.MAX_WAIT_SECONDS)
    assert len(manifest_fetches(calls)) == 1




# ---------------------------------------------------------------------------
# Read-only, redirect-free, and the site secret stays on the site
# ---------------------------------------------------------------------------

def test_verification_only_ever_performs_bounded_reads(deployed):
    calls = []
    deployed(responder(calls=calls))
    release.verify(release.check_profile(profile_values()), SHA, 0)
    assert calls and all(call["method"] == "GET" for call in calls)


def test_the_site_bypass_secret_never_reaches_supabase_or_a_redirect(deployed, monkeypatch):
    monkeypatch.setenv(release.BYPASS_ENVIRONMENT, "bypass-secret-value")
    calls = []
    deployed(responder(calls=calls))
    release.verify(release.check_profile(profile_values()), SHA, 0)
    for call in calls:
        if call["host"] == SITE_HOST:
            assert call["bypass"] == "bypass-secret-value"
        else:
            assert call["bypass"] is None

    hook = release.site_header_guard(SITE)
    hook(httpx.Request("GET", SITE + release.MANIFEST_PATH,
                       headers={release.BYPASS_HEADER: "bypass-secret-value"}))
    for url in (API + release.AUTH_SETTINGS_PATH, "https://attacker.invalid/release.json"):
        leaking = httpx.Request("GET", url,
                                headers={release.BYPASS_HEADER: "bypass-secret-value"})
        with pytest.raises(release.Refusal):
            hook(leaking)


def test_a_diagnostic_never_reprints_the_site_bypass_secret(monkeypatch):
    monkeypatch.setenv(release.BYPASS_ENVIRONMENT, "bypass-secret-value")
    scrubbed = release.sanitize("/ could not be read with bypass-secret-value")
    assert "bypass-secret-value" not in scrubbed


# ---------------------------------------------------------------------------
# The one manual helper, while production execution is deliberately off
# ---------------------------------------------------------------------------

def test_no_canary_identity_is_prepared_while_execution_is_off(tmp_path):
    output = tmp_path / "canary.json"
    environment = {release.CREDENTIALS_ENVIRONMENT: json.dumps({
        "publishable_key": KEY, "implementation_sha256": "0" * 64})}
    with pytest.raises(release.Refusal):
        release.execution_credentials(release.check_profile(profile_values()), output,
                                      environment)
    assert not output.exists()


def test_the_helper_needs_the_operators_own_approved_document(tmp_path):
    profile = release.check_profile(profile_values(execution_enabled=True))
    output = tmp_path / "canary.json"
    for environment in ({}, {release.CREDENTIALS_ENVIRONMENT: ""},
                        {release.CREDENTIALS_ENVIRONMENT: "not json"},
                        {release.CREDENTIALS_ENVIRONMENT: "[]"},
                        {release.CREDENTIALS_ENVIRONMENT: "x" * 20_000}):
        with pytest.raises(release.Refusal):
            release.execution_credentials(profile, output, environment)
        assert not output.exists()


def test_a_canary_identity_for_another_project_or_checkout_is_refused(tmp_path):
    profile = release.check_profile(profile_values(execution_enabled=True))
    output = tmp_path / "canary.json"
    other_project = {release.CREDENTIALS_ENVIRONMENT: json.dumps({
        "publishable_key": "sb_publishable_someOtherProjectKeyValue",
        "implementation_sha256": "0" * 64})}
    with pytest.raises(release.Refusal):
        release.execution_credentials(profile, output, other_project)
    assert not output.exists()

    stale_engine = {release.CREDENTIALS_ENVIRONMENT: json.dumps({
        "publishable_key": KEY, "implementation_sha256": "0" * 64})}
    with pytest.raises(release.Refusal):
        release.execution_credentials(profile, output, stale_engine)
    assert not output.exists()


def test_an_unreadable_credential_document_never_echoes_its_own_contents(tmp_path):
    profile = release.check_profile(profile_values(execution_enabled=True))
    environment = {release.CREDENTIALS_ENVIRONMENT:
                   '{"password": "super-secret-canary-password" '}
    with pytest.raises(release.Refusal) as refusal:
        release.execution_credentials(profile, tmp_path / "canary.json", environment)
    assert "super-secret-canary-password" not in str(refusal.value)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("argv", [
    [],
    ["verify", "--commit", SHA],
    ["verify", "--profile", "production.json"],
    ["verify", "--profile", "production.json", "--commit", "local"],
    ["verify", "--profile", "production.json", "--commit", "A" * 40],
    ["verify", "--profile", "production.json", "--commit", "a" * 39],
    ["verify", "--profile", "production.json", "--commit", SHA, "--wait-seconds", "601"],
    ["verify", "--profile", "production.json", "--commit", SHA, "--wait-seconds", "-1"],
    ["execution-credentials", "--profile", "production.json"],
    ["verify-ci", "--commit", SHA],
    ["admit", "--stage", "production", "--credentials", "/tmp/c.json"],
    ["package", "--dist", "dist", "--output", "out"],
    ["deployment-url", "--input", "out.json"],
    ["public-smoke", "--site-origin", SITE, "--stage", "production"],
])
def test_an_unusable_or_retired_invocation_exits_nonzero_without_running(argv):
    with pytest.raises(SystemExit) as exit_code:
        release.main(argv)
    assert exit_code.value.code != 0


def test_a_refused_verification_exits_nonzero_with_a_bounded_message(tmp_path, capsys):
    code = release.main(["verify", "--profile", str(tmp_path / "absent.json"),
                         "--commit", SHA, "--wait-seconds", "0"])
    assert code == 1
    assert len(capsys.readouterr().err) < 1000


def test_a_green_verification_exits_zero(deployed, tmp_path, monkeypatch):
    monkeypatch.delenv(release.BYPASS_ENVIRONMENT, raising=False)
    deployed(responder())
    code = release.main(["verify", "--profile", str(write_profile(tmp_path)),
                         "--commit", SHA, "--wait-seconds", "600"])
    assert code == 0
