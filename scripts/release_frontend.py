"""Read-only verification of the Git-promoted production frontend.

What this is. A bounded, fail-closed check that the production site already
serves the exact release built from one reviewed commit of protected main, that
the served build is wired to the reviewed Supabase project, that its public
routes answer with the reviewed exact-origin CSP, that the reserved backend
paths stay absent, and that hosted sign-in is really reachable with nothing but
the already-public browser key.

What this is not. It deploys nothing, promotes nothing and provisions nothing.
It holds no Vercel token, calls no write or admin API, applies no migration and
starts no worker. Production execution is a separate, explicitly operated
canary: a green frontend here says nothing about a worker.

The reviewed profile. apps/web/studio/production.json is versioned PUBLIC
browser configuration - stage, repository, release branch, site origin, Supabase
origin/reference and the publishable key - and the only source of the expected
identity. A profile that names another repository, branch, stage or backend is
refused rather than verified, and a profile carrying anything but a publishable
key is refused outright.

The bounded wait. Git promotion is asynchronous, so `--wait-seconds` is spent
only while some *other* deployment is still being served: a missing, unreadable,
old-schema or different-commit manifest. The moment the expected commit appears,
every remaining check is a real result - a wrong backend, broken route, weakened
CSP or unreachable Auth is reported, never waited out.

Usage:
    python scripts/release_frontend.py verify \
        --profile apps/web/studio/production.json \
        --commit "$GITHUB_SHA" --wait-seconds 600

    python scripts/release_frontend.py execution-credentials \
        --profile apps/web/studio/production.json --output /private/canary.json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from urllib.parse import urlsplit

import httpx

# The reviewed public profile: exactly these fields, and this binding.
PROFILE_FIELDS = ("schema_version", "stage", "repository", "branch", "site_origin",
                  "supabase_origin", "supabase_project_ref", "supabase_publishable_key",
                  "execution_enabled")
PROFILE_SCHEMA_VERSION = 1
PRODUCTION_STAGE = "production"
PRODUCTION_REPOSITORY = "suhasaitham22/Oryveta"
PRODUCTION_BRANCH = "main"
PRODUCTION_PROJECT_REF = "nydtmiseclkwauiepqxn"
PUBLISHABLE_PREFIX = "sb_publishable_"

# The public release manifest the build publishes beside its bundle.
MANIFEST_PATH = "/release.json"
MANIFEST_SCHEMA_VERSION = 2

# Public pages and deep links a signed-out person must be able to open, and the
# reserved prefixes the hosted site must never answer as an application route.
PUBLIC_ROUTES = ("/", "/pricing", "/sign-in", "/workspace/new", "/workspace/evolve")
RESERVED_PATHS = ("/api/health", "/auth/local-demo", "/health", "/healthz", "/readyz",
                  "/studio/")
REQUIRED_CSP_DIRECTIVES = ("script-src 'self'", "object-src 'none'", "frame-ancestors 'none'")

AUTH_SETTINGS_PATH = "/auth/v1/settings"
# The current sign-in page exposes these providers, not every Supabase option.
SIGN_IN_PROVIDERS = ("email", "github")

# Vercel deployment protection, when the project has it enabled. Site-only.
BYPASS_HEADER = "x-vercel-protection-bypass"
BYPASS_ENVIRONMENT = "ORYVETA_VERCEL_BYPASS_SECRET"

CREDENTIALS_ENVIRONMENT = "CANARY_CREDENTIALS_JSON"

COMMIT = re.compile(r"^[0-9a-f]{40}$")
PROJECT_REF = re.compile(r"^[a-z0-9]{20}$")
REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")

MAX_PROFILE_BYTES = 4096
MAX_MANIFEST_BYTES = 8192
MAX_PAGE_BYTES = 2_000_000
MAX_SETTINGS_BYTES = 65_536
MAX_CREDENTIAL_BYTES = 16_384

MAX_WAIT_SECONDS = 600
POLL_SECONDS = 10.0
REQUEST_TIMEOUT_SECONDS = 30.0


class Refusal(Exception):
    """A read-only verification refusal, carrying operator-safe text only."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def short(value: object, limit: int = 48) -> str:
    """A bounded printable rendering of an untrusted value, for operator text."""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    text = "".join(character for character in text
                   if character == " " or character.isprintable())
    return text[:limit]


def sanitize(text: str) -> str:
    """Keep the optional site bypass secret out of operator diagnostics."""
    secret = os.environ.get(BYPASS_ENVIRONMENT) or ""
    return text.replace(secret, "<bypass secret redacted>") if secret else text


# ---------------------------------------------------------------------------
# The reviewed public profile
# ---------------------------------------------------------------------------

def bare_https_origin(value: object, label: str) -> str:
    """One bare https origin, refusing anything that carries more than that."""
    if not isinstance(value, str) or not value.strip():
        raise Refusal(f"the reviewed profile names no {label}")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.port is not None or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment
            or any(character.isspace() for character in value)):
        raise Refusal(f"the reviewed {label} must be a bare https origin without credentials")
    return value.rstrip("/")


def publishable_key(value: object) -> str:
    """Only the key a browser already publishes may appear in this profile."""
    if not isinstance(value, str) or not value.startswith(PUBLISHABLE_PREFIX):
        raise Refusal("the reviewed profile must carry the public "
                      f"{PUBLISHABLE_PREFIX} browser key and nothing else")
    if len(value) > 256 or any(character.isspace() for character in value):
        raise Refusal("the reviewed publishable key is not a usable browser key")
    return value


def check_profile(profile: object) -> dict:
    """The exact reviewed production binding, or a refusal before any request."""
    if not isinstance(profile, dict):
        raise Refusal("the reviewed production profile must be a JSON object")
    unexpected = sorted(set(profile) - set(PROFILE_FIELDS))
    if unexpected:
        raise Refusal("the reviewed production profile carries unexpected fields: "
                      + ", ".join(short(name, 32) for name in unexpected[:5]))
    missing = [name for name in PROFILE_FIELDS if name not in profile]
    if missing:
        raise Refusal("the reviewed production profile is missing: " + ", ".join(missing))
    version = profile["schema_version"]
    if type(version) is not int or version != PROFILE_SCHEMA_VERSION:
        raise Refusal("unsupported production profile schema_version "
                      f"{short(profile['schema_version'], 16)}")
    if profile["stage"] != PRODUCTION_STAGE:
        raise Refusal(f"this profile describes stage {short(profile['stage'], 24)}; only the "
                      "production stage is verified here")
    if not isinstance(profile["repository"], str) or not REPOSITORY.match(profile["repository"]):
        raise Refusal("the reviewed profile names no owner/repository")
    if profile["repository"] != PRODUCTION_REPOSITORY:
        raise Refusal("the reviewed profile names another repository than Oryveta production")
    if profile["branch"] != PRODUCTION_BRANCH:
        raise Refusal(f"production releases come from protected {PRODUCTION_BRANCH}, not "
                      f"{short(profile['branch'], 24)}")
    site = bare_https_origin(profile["site_origin"], "site origin")
    api = bare_https_origin(profile["supabase_origin"], "Supabase origin")
    reference = profile["supabase_project_ref"]
    if not isinstance(reference, str) or not PROJECT_REF.match(reference):
        raise Refusal("the reviewed profile names no Supabase project reference")
    if reference != PRODUCTION_PROJECT_REF:
        raise Refusal("the reviewed profile names another Supabase project than Oryveta "
                      "production")
    if urlsplit(api).hostname != f"{reference}.supabase.co":
        raise Refusal("the reviewed Supabase origin is not the origin of its own project "
                      "reference")
    if site == api:
        raise Refusal("the reviewed site and Supabase origins must be distinct")
    key = publishable_key(profile["supabase_publishable_key"])
    if not isinstance(profile["execution_enabled"], bool):
        raise Refusal("the reviewed profile must declare execution_enabled as true or false")
    return {**profile, "site_origin": site, "supabase_origin": api,
            "supabase_publishable_key": key}


def load_profile(path: Path) -> dict:
    """Read the versioned public profile from this checkout, under a size bound."""
    if path.is_symlink():
        raise Refusal("the reviewed production profile must not be a symlink")
    try:
        info = path.stat()
    except OSError:
        raise Refusal("the reviewed production profile could not be read") from None
    if not stat.S_ISREG(info.st_mode):
        raise Refusal("the reviewed production profile must be a regular file")
    if info.st_size > MAX_PROFILE_BYTES:
        raise Refusal("the reviewed production profile is larger than expected")
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        # Never echo the parse error: it quotes the profile's own contents.
        raise Refusal("the reviewed production profile is not readable JSON") from None
    return check_profile(profile)


# ---------------------------------------------------------------------------
# Bounded, redirect-free, read-only HTTP
# ---------------------------------------------------------------------------

def request_origin(url: httpx.URL) -> str:
    host = f"[{url.host}]" if ":" in url.host else url.host
    return f"{url.scheme}://{host}" + (f":{url.port}" if url.port else "")


def site_header_guard(site_origin: str):
    """Refuse to send the site-only bypass header anywhere but that exact origin."""

    def hook(request: httpx.Request) -> None:
        if BYPASS_HEADER in request.headers and request_origin(request.url) != site_origin:
            raise Refusal("a site-only header was about to be sent to another origin")

    return hook


def site_client(site_origin: str, bypass: str) -> httpx.Client:
    """The only client that may carry the bypass header, and it never redirects."""
    headers = {"accept-encoding": "identity"}
    if bypass:
        headers[BYPASS_HEADER] = bypass
    return httpx.Client(base_url=site_origin, follow_redirects=False, trust_env=False,
                        timeout=REQUEST_TIMEOUT_SECONDS, headers=headers,
                        event_hooks={"request": [site_header_guard(site_origin)]})


def fetch(client: httpx.Client, path: str, maximum: int) -> tuple[int, httpx.Headers, bytes]:
    """One bounded GET. Redirects are reported, never followed."""
    try:
        with client.stream("GET", path) as response:
            data = bytearray()
            for chunk in response.iter_bytes():
                if len(data) + len(chunk) > maximum:
                    raise Refusal(f"the response for {path} exceeded its {maximum} byte bound")
                data.extend(chunk)
            return response.status_code, response.headers, bytes(data)
    except httpx.HTTPError as error:
        raise Refusal(f"{path} could not be read ({type(error).__name__})") from None


# ---------------------------------------------------------------------------
# Waiting only for the expected deployment to be served
# ---------------------------------------------------------------------------

def served_release(client: httpx.Client, commit: str) -> tuple[dict | None, str]:
    """The expected release's manifest, or None and why it is not served yet.

    Only an unreadable or differently committed manifest can be pending.
    Once the expected commit answers, schema and identity defects must fail
    `check_manifest` immediately, not be retried until a different answer passes.
    """
    try:
        status, headers, body = fetch(client, MANIFEST_PATH, MAX_MANIFEST_BYTES)
    except Refusal as refusal:
        return None, refusal.message
    if status != 200:
        return None, f"the release manifest answered HTTP {status}"
    if not headers.get("content-type", "").startswith("application/json"):
        return None, "the release manifest is not served as JSON"
    try:
        manifest = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeError):
        return None, "the release manifest is not readable JSON"
    if not isinstance(manifest, dict):
        return None, "the release manifest is not a JSON object"
    if manifest.get("commit") != commit:
        return None, f"the served manifest names commit {short(manifest.get('commit'), 16)}"
    return manifest, ""


def await_release(client: httpx.Client, commit: str, wait_seconds: int) -> tuple[dict, int]:
    """Spend the bounded budget only while another deployment is still served."""
    started = time.monotonic()
    expires = started + wait_seconds
    attempts = 0
    while True:
        attempts += 1
        manifest, reason = served_release(client, commit)
        if manifest is not None:
            return manifest, int(time.monotonic() - started)
        remaining = expires - time.monotonic()
        if remaining <= 0:
            raise Refusal(f"release {commit[:12]} was not served within the bounded "
                          f"{wait_seconds} second wait after {attempts} attempts: {reason}")
        time.sleep(min(POLL_SECONDS, remaining))


# ---------------------------------------------------------------------------
# What the expected deployment must already be
# ---------------------------------------------------------------------------

def check_manifest(manifest: dict, profile: dict, commit: str) -> None:
    """The served release must describe exactly the reviewed production binding."""
    expected = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "stage": PRODUCTION_STAGE,
        "commit": commit,
        "supabase_origin": profile["supabase_origin"],
        "supabase_project_ref": profile["supabase_project_ref"],
        "auth_configured": True,
        "execution_enabled": profile["execution_enabled"],
    }
    unexpected = sorted(set(manifest) - set(expected))
    if unexpected:
        # The manifest is public. An extra field is a packaging defect that may
        # be publishing configuration the browser was never meant to carry.
        raise Refusal("the public release manifest carries unexpected fields: "
                      + ", ".join(short(name, 32) for name in unexpected[:5]))
    for key, value in expected.items():
        if key not in manifest:
            raise Refusal(f"the public release manifest is missing {key}")
        served = manifest[key]
        if type(served) is not type(value) or served != value:
            raise Refusal(f"the served release declares {key} {short(served, 32)}, not the "
                          f"reviewed {short(value, 32)}")


def check_csp(headers: httpx.Headers, path: str, supabase_origin: str) -> None:
    """Exactly one connect-src, scoped to the reviewed backend and nothing else."""
    policy = headers.get("content-security-policy", "")
    directives = [part.strip() for part in policy.split(";") if part.strip()]
    connect = [directive.split() for directive in directives
               if directive.startswith("connect-src ")]
    if connect != [["connect-src", "'self'", supabase_origin]]:
        raise Refusal(f"the CSP served for {path} is not scoped to exactly the reviewed backend")
    missing = [directive for directive in REQUIRED_CSP_DIRECTIVES if directive not in directives]
    if missing:
        raise Refusal(f"the CSP served for {path} no longer carries: " + ", ".join(missing))


def check_routes(client: httpx.Client, supabase_origin: str) -> None:
    """Public pages, deep links and the reserved backend prefixes, as deployed."""
    for path in PUBLIC_ROUTES:
        status, headers, _ = fetch(client, path, MAX_PAGE_BYTES)
        if status != 200:
            raise Refusal(f"public route {path} answered HTTP {status}")
        if not headers.get("content-type", "").startswith("text/html"):
            raise Refusal(f"public route {path} did not answer with the application page")
        check_csp(headers, path, supabase_origin)
    for path in RESERVED_PATHS:
        status, _, _ = fetch(client, path, MAX_PAGE_BYTES)
        if status != 404:
            raise Refusal(f"reserved backend path {path} answered HTTP {status} instead of a "
                          "404; the hosted site must not look like a backend")


def check_auth_settings(profile: dict) -> list[str]:
    """Hosted sign-in must really be reachable with only the public browser key.

    This reads the Auth project's own published settings. It proves a sign-in
    provider is enabled and the project answers the browser key; it claims
    nothing about an OAuth consent screen or email delivery, which no read-only
    check can establish.
    """
    headers = {"apikey": profile["supabase_publishable_key"], "accept": "application/json"}
    with httpx.Client(base_url=profile["supabase_origin"], follow_redirects=False,
                      trust_env=False, timeout=REQUEST_TIMEOUT_SECONDS,
                      headers=headers) as client:
        status, _, body = fetch(client, AUTH_SETTINGS_PATH, MAX_SETTINGS_BYTES)
    if status != 200:
        raise Refusal(f"the production Auth settings answered HTTP {status} to the public "
                      "browser key")
    try:
        settings = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise Refusal("the production Auth settings are not readable JSON") from None
    external = settings.get("external") if isinstance(settings, dict) else None
    if not isinstance(external, dict):
        raise Refusal("the production Auth project publishes no sign-in providers")
    available = [name for name in SIGN_IN_PROVIDERS if external.get(name) is True]
    if not available:
        raise Refusal("no supported sign-in provider is enabled on the production Auth project, so the "
                      "deployed sign-in page cannot work")
    return available


def verify(profile: dict, commit: str, wait_seconds: int) -> None:
    """Read-only production verification. Nothing here writes, deploys or starts."""
    bypass = os.environ.get(BYPASS_ENVIRONMENT) or ""
    with site_client(profile["site_origin"], bypass) as client:
        manifest, waited = await_release(client, commit, wait_seconds)
        check_manifest(manifest, profile, commit)
        check_routes(client, profile["supabase_origin"])
    providers = check_auth_settings(profile)
    print(f"PASS production frontend {commit[:12]} served on {profile['site_origin']} after "
          f"{waited}s: reviewed backend {profile['supabase_project_ref']}, "
          f"execution_enabled={str(profile['execution_enabled']).lower()}, "
          f"{len(PUBLIC_ROUTES)} public routes with the exact-origin CSP, "
          f"{len(RESERVED_PATHS)} reserved paths absent, sign-in providers "
          f"{', '.join(providers)}. Nothing was deployed, mutated or started.")


# ---------------------------------------------------------------------------
# The one manual helper for the separately operated execution canary
# ---------------------------------------------------------------------------

def execution_credentials(profile: dict, output: Path, environment: dict[str, str]) -> None:
    """Write the approved canary identity, only while execution policy is on.

    Production execution is deliberately off, so this refuses before it reads
    the operator secret, touches the engine or creates any file.
    """
    if profile["execution_enabled"] is not True:
        raise Refusal("production execution is off in the reviewed profile; no canary identity "
                      "was prepared and nothing was written")
    payload = environment.get(CREDENTIALS_ENVIRONMENT) or ""
    if not payload:
        raise Refusal(f"{CREDENTIALS_ENVIRONMENT} is not configured for this operator run")
    if len(payload.encode("utf-8")) > MAX_CREDENTIAL_BYTES:
        raise Refusal("the canary credential document is larger than this helper accepts")
    try:
        credentials = json.loads(payload)
    except ValueError:
        # Never echo the parse error: it quotes the operator's own secret.
        raise Refusal("the canary credential document is not readable JSON") from None
    if not isinstance(credentials, dict):
        raise Refusal("the canary credential document must be a JSON object")
    if credentials.get("publishable_key") != profile["supabase_publishable_key"]:
        raise Refusal("the canary identity does not hold the reviewed production publishable "
                      "key, so it would exercise another project")
    from oryveta_engine.coding_runtime import implementation_identity

    if credentials.get("implementation_sha256") != implementation_identity()["sha256"]:
        raise Refusal("the canary must verify the protected engine implementation in this "
                      "checkout, not an older one")
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(payload)
    print("PASS a private 0600 canary identity for the reviewed production profile. "
          "No worker was started and nothing was deployed.")


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="release_frontend.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    verification = commands.add_parser(
        "verify", help="Read-only check that production already serves one reviewed release")
    verification.add_argument("--profile", type=Path, required=True,
                              help="Path of the reviewed public production profile")
    verification.add_argument("--commit", required=True,
                              help="40-character lowercase commit the deployment must serve")
    verification.add_argument("--wait-seconds", type=int, default=0,
                              help=f"Bounded wait for Git promotion (0-{MAX_WAIT_SECONDS})")
    helper = commands.add_parser(
        "execution-credentials",
        help="Write the approved canary identity, only while execution policy is on")
    helper.add_argument("--profile", type=Path, required=True)
    helper.add_argument("--output", type=Path, required=True,
                        help="Path of the private 0600 credentials file to create")
    args = parser.parse_args(argv)
    if args.command == "verify":
        if not COMMIT.match(args.commit):
            parser.error("--commit must be a 40-character lowercase hexadecimal commit SHA")
        if not 0 <= args.wait_seconds <= MAX_WAIT_SECONDS:
            parser.error(f"--wait-seconds must be between 0 and {MAX_WAIT_SECONDS}")
    try:
        profile = load_profile(args.profile)
        if args.command == "verify":
            verify(profile, args.commit, args.wait_seconds)
        else:
            execution_credentials(profile, args.output, dict(os.environ))
    except Refusal as refusal:
        print("FAIL " + sanitize(refusal.message), file=sys.stderr)
        return 1
    except (OSError, ValueError, httpx.HTTPError) as error:
        # Upstream text can quote a page, a response body or an operator secret.
        print(f"FAIL {args.command} did not complete ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
