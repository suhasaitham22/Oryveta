"""Staged delivery canary: one real work item through one deployed Oryveta stage.

What this is. A bounded, fail-closed check that a *deployed* stage (dev or
production) is wired to the Supabase project it claims, that the stage really
has execution enabled, that the signed-in browser flow really submits durable
work, that a separately operated worker really completes it, and that the
private evidence a human decides on is exactly the evidence the worker produced.

What this is not. It is not a provisioning tool, a migration, an identity
factory or a worker. It creates no account, applies no SQL, starts no worker
process and deploys nothing. Completion must come from a worker an operator is
already running; a queue with no worker is a canary failure, never a skip.

Credentials. A private 0600 JSON file holding an ordinary canary identity:
a publishable (browser) key, the canary email and password, the UUID of a
pre-existing dedicated canary project, that project's exact public GitHub
source URL, and for --kind evolve the goal plus the operator's configured
engine/configuration digests. A service-role, secret or personal access key is
refused: this canary only ever holds authority an ordinary signed-in person has.

Stage targeting. The known production Supabase project is a deny target for dev
and a requirement for production; dev and production are the only stages there
are. dev may use loopback origins; production must be https. The deployed
/release.json manifest must already be schema version 2 and already agree with
--stage, --commit, --supabase-origin and the project reference derived from it,
and it must declare execution_enabled - a stage whose reviewed policy has
execution off is refused before any Auth call, session or submission. The
manifest is re-read at the end so a deployment swapped underneath the canary is
reported as a stale identity rather than a pass.

Privacy. Credentials are sent to the configured Supabase origin only, never
through a redirect, and the optional ORYVETA_VERCEL_BYPASS_SECRET is attached
only to requests whose origin is exactly the configured site. Error text carries
operations, HTTP status codes and server error codes - never response bodies,
page content, repository source or secrets. The result file is bounded sanitized
JSON: digests, counts and identifiers, no artifact content and no trace.

Usage:
    python scripts/stage_smoke.py --stage dev --site-origin http://127.0.0.1:4173 \
        --supabase-origin http://127.0.0.1:54321 --commit "$SHA" --kind analysis \
        --credentials /private/canary.json --output /tmp/stage-result.json
"""
from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from urllib.parse import urlsplit
import uuid

import httpx

# The deployed production Supabase project. A deny target everywhere except the
# production stage, and never a fallback: no stage infers it from a default.
PRODUCTION_PROJECT_REF = "nydtmiseclkwauiepqxn"
# The only product stages there are. Vercel's provider terminology 'preview'
# maps to logical dev; it is not an accepted stage value here.
STAGES = ("dev", "production")
KINDS = ("analysis", "evolve")

# The reviewed Evolve pipeline, in the order the server admits it.
EVOLVE_STAGE_ORDER = ("requirements", "plan", "implementation", "verification", "audit",
                      "learning", "learning_review")
EVOLVE_ARTIFACT_KINDS = ("candidate", "patch", "receipt", "trace")
ARTIFACT_BUCKET = "evolve-artifacts"

RELEASE_FIELDS = ("schema_version", "stage", "commit", "supabase_origin",
                  "supabase_project_ref", "auth_configured", "execution_enabled")
RELEASE_SCHEMA_VERSION = 2
RELEASE_PATH = "/release.json"

CREDENTIAL_FIELDS = frozenset({"publishable_key", "email", "password", "project_id",
                               "source_url", "goal", "configuration_sha256",
                               "implementation_sha256"})
REQUIRED_CREDENTIALS = ("publishable_key", "email", "password", "project_id", "source_url")
EVOLVE_CREDENTIALS = ("goal", "configuration_sha256", "implementation_sha256")

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SUPABASE_HOST = re.compile(r"^([a-z0-9]{20})\.supabase\.co$")
GITHUB_SOURCE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100})$")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Vercel deployment protection. Sent to the configured site origin only.
BYPASS_HEADER = "x-vercel-protection-bypass"
BYPASS_ENVIRONMENT = "ORYVETA_VERCEL_BYPASS_SECRET"

TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
OPEN_STATUSES = frozenset({"queued", "running", "awaiting_approval"})

MAX_CREDENTIAL_BYTES = 8192
MAX_RELEASE_BYTES = 4096
MAX_RECEIPT_BYTES = 262_144
MAX_ARTIFACT_BYTES = 33_554_432
MAX_RESULT_BYTES = 65_536
MAX_MESSAGE_CHARS = 400
GOAL_LIMIT = 4000

MIN_TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 3600
DEFAULT_TIMEOUT_SECONDS = 900
REQUEST_TIMEOUT_SECONDS = 30.0
POLL_SECONDS = 2.0
BROWSER_TIMEOUT_MS = 45_000

# Supabase API paths that must only ever be reached on the configured project.
API_PREFIXES = ("/rest/v1", "/auth/v1", "/storage/v1", "/realtime/v1", "/functions/v1")


class CanaryError(Exception):
    """A fail-closed canary refusal, carrying an operational code and safe text."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class Secrets:
    """Values that must never reach the result file, stdout or stderr.

    Registered by purpose rather than by value, so a leak is named without
    being reprinted.
    """

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def add(self, name: str, value: object) -> None:
        if isinstance(value, str) and value:
            self._values[name] = value

    def assert_absent(self, label: str, text: str) -> None:
        for name, value in self._values.items():
            if value in text:
                raise CanaryError("disclosure", f"{label} disclosed {name}")

    def scrub(self, text: str) -> str:
        for name, value in self._values.items():
            text = text.replace(value, f"<{name} redacted>")
        return text


class Deadline:
    """One bounded wall-clock budget shared by every wait after submission."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._expires = time.monotonic() + seconds

    def remaining(self) -> float:
        return max(0.0, self._expires - time.monotonic())

    def expired(self) -> bool:
        return self.remaining() <= 0.0


def short(value: object, limit: int = 64) -> str:
    """A bounded printable rendering of an untrusted value, for error text."""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    text = "".join(character for character in text if character == " " or character.isprintable())
    return text[:limit]


# ---------------------------------------------------------------------------
# Origins and stage targeting
# ---------------------------------------------------------------------------

def origin_of(url: object) -> str:
    """Normalize one bare http(s) origin, refusing anything that carries more."""
    if not isinstance(url, str) or not url.strip():
        raise CanaryError("invalid_origin", "an http(s) origin is required")
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CanaryError("invalid_origin", f"{short(url)} is not an http(s) origin")
    if parts.username or parts.password:
        raise CanaryError("invalid_origin", "an origin must not carry embedded credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise CanaryError("invalid_origin", "an origin must not carry a path, query or fragment")
    port = f":{parts.port}" if parts.port else ""
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}{port}"


def is_loopback(origin: str) -> bool:
    return urlsplit(origin).hostname in LOOPBACK_HOSTS


def supabase_project_ref(origin: str) -> str | None:
    """The project reference of a hosted Supabase origin; None for loopback."""
    if is_loopback(origin):
        return None
    match = SUPABASE_HOST.match(urlsplit(origin).hostname or "")
    if not match:
        raise CanaryError("stage_target",
                          "a hosted Supabase origin must be https://<ref>.supabase.co")
    return match.group(1)


def check_stage_target(stage: str, site_origin: object,
                       supabase_origin: object) -> tuple[str, str, str | None]:
    """Authorize the exact pair of origins this stage is allowed to touch."""
    if stage not in STAGES:
        raise CanaryError("stage_target", f"unknown stage {short(stage, 24)}")
    site = origin_of(site_origin)
    api = origin_of(supabase_origin)
    for label, origin in (("site", site), ("Supabase", api)):
        if is_loopback(origin):
            if stage != "dev":
                raise CanaryError("stage_target",
                                  f"the {stage} stage must target a deployed {label} origin, "
                                  "not loopback")
        elif urlsplit(origin).scheme != "https":
            raise CanaryError("stage_target", f"a deployed {label} origin must use https")
    ref = supabase_project_ref(api)
    if stage == "production":
        if ref != PRODUCTION_PROJECT_REF:
            raise CanaryError("stage_target",
                              "the production stage must target the production Supabase project")
    elif ref == PRODUCTION_PROJECT_REF:
        raise CanaryError("stage_target",
                          f"the {stage} stage must never target the production Supabase project")
    if site == api:
        raise CanaryError("stage_target", "the site and Supabase origins must be distinct")
    return site, api, ref


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------

def jwt_role(token: str) -> str | None:
    """The `role` claim of a Supabase legacy API key, or None if it is not one."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1]
    try:
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        claims = json.loads(raw.decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeError):
        return None
    role = claims.get("role") if isinstance(claims, dict) else None
    return role if isinstance(role, str) else None


def check_browser_key(key: str) -> None:
    """Refuse anything but the anonymous/publishable key a browser may hold."""
    for prefix in ("sb_secret_", "sbp_", "service_role"):
        if key.startswith(prefix):
            raise CanaryError("credentials",
                              "a secret, service-role or personal access key must never be "
                              "used by this canary")
    if key.startswith("sb_publishable_"):
        return
    role = jwt_role(key)
    if role is None:
        raise CanaryError("credentials",
                          "publishable_key is not a recognizable Supabase browser key")
    if role != "anon":
        raise CanaryError("credentials",
                          f"publishable_key carries the '{short(role, 24)}' role; this canary "
                          "may only hold an anonymous browser key")


def goal_text(value: object) -> str:
    """The same bounds the browser and the server enforce on an Evolve goal."""
    if not isinstance(value, str):
        raise CanaryError("credentials", "goal must be text")
    clean = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        raise CanaryError("credentials", "goal must be nonblank")
    if len(clean) > GOAL_LIMIT:
        raise CanaryError("credentials", f"goal must be at most {GOAL_LIMIT} characters")
    if any(character not in "\n\t" and not character.isprintable() for character in clean):
        raise CanaryError("credentials", "goal must be printable text")
    return clean


def _credential_text(values: dict, field: str, limit: int) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value.strip():
        raise CanaryError("credentials", f"{field} must be nonempty text")
    if len(value) > limit:
        raise CanaryError("credentials", f"{field} is longer than this canary will accept")
    return value


def load_credentials(path: Path, kind: str) -> dict:
    """Read the private canary identity, refusing anything privileged or shared."""
    if path.is_symlink():
        raise CanaryError("credentials", "the credentials path must not be a symlink")
    try:
        info = path.lstat()
    except OSError:
        raise CanaryError("credentials", "the credentials file could not be read") from None
    if not stat.S_ISREG(info.st_mode):
        raise CanaryError("credentials", "the credentials file must be a regular file")
    if info.st_uid != os.getuid():
        raise CanaryError("credentials", "the credentials file must be owned by this operator")
    if stat.S_IMODE(info.st_mode) != 0o600:
        raise CanaryError("credentials", "the credentials file must be mode 0600")
    if info.st_size > MAX_CREDENTIAL_BYTES:
        raise CanaryError("credentials", "the credentials file is larger than expected")
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        # Never echo the parse error: it quotes the file's own contents.
        raise CanaryError("credentials", "the credentials file is not readable JSON") from None
    if not isinstance(values, dict):
        raise CanaryError("credentials", "the credentials file must hold a JSON object")
    unexpected = sorted(set(values) - CREDENTIAL_FIELDS)
    if unexpected:
        raise CanaryError("credentials",
                          "unexpected credential fields: " + ", ".join(unexpected[:5]))
    for field in REQUIRED_CREDENTIALS:
        if field not in values:
            raise CanaryError("credentials", f"{field} is required")
    if kind == "evolve":
        for field in EVOLVE_CREDENTIALS:
            if field not in values:
                raise CanaryError("credentials", f"{field} is required for --kind evolve")
    key = _credential_text(values, "publishable_key", 512)
    check_browser_key(key)
    email = _credential_text(values, "email", 254)
    if "@" not in email or any(character.isspace() for character in email):
        raise CanaryError("credentials", "email must be one address")
    password = _credential_text(values, "password", 256)
    project_id = _credential_text(values, "project_id", 64)
    if not UUID4.match(project_id):
        raise CanaryError("credentials", "project_id must be the canary project's UUID")
    source_url = _credential_text(values, "source_url", 500)
    if not GITHUB_SOURCE.match(source_url):
        raise CanaryError("credentials",
                          "source_url must be a public https://github.com/owner/repository URL")
    loaded = {"publishable_key": key, "email": email, "password": password,
              "project_id": project_id, "source_url": source_url}
    for field in ("configuration_sha256", "implementation_sha256"):
        if field in values:
            digest = _credential_text(values, field, 64)
            if not HEX64.match(digest):
                raise CanaryError("credentials", f"{field} must be a 64-character sha256 digest")
            loaded[field] = digest
    if "goal" in values:
        loaded["goal"] = goal_text(values["goal"])
    return loaded


# ---------------------------------------------------------------------------
# Bounded, redirect-free HTTP
# ---------------------------------------------------------------------------

def string_origin(url: str) -> str:
    """The scheme/host/port origin of a URL string, for exact comparison."""
    parts = urlsplit(url)
    port = f":{parts.port}" if parts.port else ""
    host = parts.hostname or ""
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host}{port}"


def httpx_origin(url: httpx.URL) -> str:
    port = url.port
    host = f"[{url.host}]" if ":" in url.host else url.host
    return f"{url.scheme}://{host}" + (f":{port}" if port else "")


def site_header_guard(origin: str):
    """Refuse to send the site-only bypass header anywhere but that exact origin."""

    def hook(request: httpx.Request) -> None:
        if BYPASS_HEADER in request.headers and httpx_origin(request.url) != origin:
            raise CanaryError("cross_origin",
                              "a site-only header was about to be sent to another origin")

    return hook


def no_redirect(response: httpx.Response, subject: str) -> httpx.Response:
    if response.is_redirect:
        raise CanaryError("cross_origin",
                          f"{subject} answered with an HTTP {response.status_code} redirect; "
                          "this canary never follows one")
    return response


def send(client: httpx.Client, method: str, path: str, subject: str, **kwargs) -> httpx.Response:
    """One request to an already-authorized origin, with no redirect following."""
    try:
        response = client.request(method, path, **kwargs)
    except httpx.HTTPError as error:
        raise CanaryError("transport",
                          f"{subject} could not be reached ({type(error).__name__})") from None
    return no_redirect(response, subject)


def ok(response: httpx.Response, subject: str):
    """The parsed body of a successful response; never the body of a failure."""
    if response.is_error:
        raise CanaryError("http", f"{subject} failed: HTTP {response.status_code}")
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        raise CanaryError("http", f"{subject} did not answer with JSON") from None


def refused(response: httpx.Response, subject: str) -> None:
    """A request that must be refused by the server, not merely fail to parse."""
    if not 400 <= response.status_code < 500:
        raise CanaryError("authorization",
                          f"{subject} was expected to be refused, got HTTP "
                          f"{response.status_code}")


def rows(client: httpx.Client, table: str, subject: str, **params):
    result = ok(send(client, "GET", f"/rest/v1/{table}", subject, params=params), subject)
    if not isinstance(result, list):
        raise CanaryError("missing_record", f"{subject} did not answer with rows")
    return result


def one(result, subject: str) -> dict:
    if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict):
        count = len(result) if isinstance(result, list) else "a non-list result"
        raise CanaryError("missing_record", f"expected exactly one {subject}, got {count}")
    return result[0]


def first(value):
    return value[0] if isinstance(value, list) and value else value


def rpc(client: httpx.Client, name: str, values: dict, subject: str):
    response = send(client, "POST", f"/rest/v1/rpc/{name}", subject, json=values)
    return ok(response, subject)


def stream_bytes(client: httpx.Client, path: str, limit: int, subject: str,
                 keep: bool = False) -> tuple[str, int, bytes | None]:
    """Hash a bounded response body, keeping the bytes only when asked."""
    digest = hashlib.sha256()
    total = 0
    chunks: list[bytes] = []
    try:
        with client.stream("GET", path) as response:
            no_redirect(response, subject)
            if response.is_error:
                raise CanaryError("http", f"{subject} failed: HTTP {response.status_code}")
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > limit:
                    raise CanaryError("bounded_response",
                                      f"{subject} exceeded the {limit} byte bound")
                digest.update(chunk)
                if keep:
                    chunks.append(chunk)
    except httpx.HTTPError as error:
        raise CanaryError("transport",
                          f"{subject} could not be read ({type(error).__name__})") from None
    return digest.hexdigest(), total, b"".join(chunks) if keep else None


def file_digest(path: Path, limit: int, subject: str) -> tuple[str, int]:
    """Hash a bounded local file - a browser download - without retaining it."""
    try:
        size = path.stat().st_size
    except OSError:
        raise CanaryError("missing_record", f"{subject} produced no file") from None
    if size > limit:
        raise CanaryError("bounded_response", f"{subject} exceeded the {limit} byte bound")
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        raise CanaryError("missing_record", f"{subject} could not be read") from None
    return digest.hexdigest(), size


# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------

def site_client(site_origin: str, bypass: str) -> httpx.Client:
    headers = {"accept": "application/json"}
    if bypass:
        headers[BYPASS_HEADER] = bypass
    return httpx.Client(base_url=site_origin, trust_env=False, follow_redirects=False,
                        timeout=REQUEST_TIMEOUT_SECONDS, headers=headers,
                        event_hooks={"request": [site_header_guard(site_origin)]})


def api_client(api_origin: str, publishable_key: str, session: dict | None = None) -> httpx.Client:
    headers = {"apikey": publishable_key, "Prefer": "return=representation"}
    if session is not None:
        headers["Authorization"] = "Bearer " + session["access_token"]
    return httpx.Client(base_url=api_origin, trust_env=False, follow_redirects=False,
                        timeout=REQUEST_TIMEOUT_SECONDS, headers=headers)


# ---------------------------------------------------------------------------
# Deployed release manifest
# ---------------------------------------------------------------------------

def read_release(client: httpx.Client) -> tuple[dict, str]:
    """The deployed manifest, read under a hard size bound."""
    subject = "the deployed release manifest"
    digest, total, body = stream_bytes(client, RELEASE_PATH, MAX_RELEASE_BYTES, subject, keep=True)
    if total == 0:
        raise CanaryError("release_manifest", f"{subject} is empty")
    try:
        manifest = json.loads((body or b"").decode("utf-8"))
    except (ValueError, UnicodeError):
        raise CanaryError("release_manifest", f"{subject} is not JSON") from None
    if not isinstance(manifest, dict):
        raise CanaryError("release_manifest", f"{subject} must be a JSON object")
    return manifest, digest


def check_release(manifest: dict, *, stage: str, commit: str, supabase_origin: str,
                  project_ref: str | None) -> None:
    """Refuse a deployment that does not already describe this exact target.

    Everything here is decided from public configuration, before any Auth call,
    session or submission exists: an old manifest version, an old stage name or
    a stage whose reviewed policy has execution off never reaches a mutation.
    """
    unexpected = sorted(set(manifest) - set(RELEASE_FIELDS))
    if unexpected:
        # A manifest is public. An extra field is a packaging defect that may be
        # carrying configuration the browser was never meant to publish.
        raise CanaryError("release_manifest",
                          "the deployed manifest carries unexpected fields: "
                          + ", ".join(short(name, 32) for name in unexpected[:5]))
    missing = [name for name in RELEASE_FIELDS if name not in manifest]
    if missing:
        raise CanaryError("release_manifest",
                          "the deployed manifest is missing: " + ", ".join(missing))
    if manifest["schema_version"] != RELEASE_SCHEMA_VERSION:
        version = short(manifest["schema_version"], 16)
        raise CanaryError("release_manifest",
                          f"unsupported manifest schema_version {version}; this canary reads "
                          f"only version {RELEASE_SCHEMA_VERSION}")
    if manifest["stage"] != stage:
        raise CanaryError("release_manifest",
                          f"the deployed manifest names stage {short(manifest['stage'], 24)}, "
                          f"not {stage}")
    if manifest["commit"] != commit:
        raise CanaryError("stale_identity",
                          "the deployed manifest was built from a different commit than "
                          "--commit names")
    if manifest["supabase_origin"] != supabase_origin:
        raise CanaryError("release_manifest",
                          "the deployed manifest names a different Supabase origin than "
                          "--supabase-origin")
    if manifest["supabase_project_ref"] != project_ref:
        raise CanaryError("release_manifest",
                          "the deployed manifest names a different Supabase project reference "
                          "than its own origin")
    if manifest["auth_configured"] is not True:
        raise CanaryError("release_manifest",
                          "the deployed manifest reports hosted auth is not configured, so no "
                          "signed-in flow exists to canary")
    if manifest["execution_enabled"] is not True:
        raise CanaryError("execution_disabled",
                          f"the deployed {stage} release declares execution is disabled, so "
                          "there is no submission path to canary; enabling it is a reviewed "
                          "policy change, not something this canary may work around")


# ---------------------------------------------------------------------------
# Identity and project preflight
# ---------------------------------------------------------------------------

def password_session(api_origin: str, publishable_key: str, credentials: dict,
                     secrets: Secrets) -> dict:
    """An ordinary password grant: exactly the session a browser would receive."""
    subject = "the canary Auth password grant"
    with api_client(api_origin, publishable_key) as anonymous:
        session = ok(send(anonymous, "POST", "/auth/v1/token", subject,
                          params={"grant_type": "password"},
                          json={"email": credentials["email"],
                                "password": credentials["password"]}), subject)
    if not isinstance(session, dict):
        raise CanaryError("auth", "Auth did not answer with a session")
    for field in ("access_token", "refresh_token"):
        if not isinstance(session.get(field), str) or not session[field]:
            raise CanaryError("auth", f"Auth returned no {field}")
        secrets.add(f"the canary {field}", session[field])
    user = session.get("user") if isinstance(session.get("user"), dict) else {}
    if str(user.get("email", "")).lower() != credentials["email"].lower():
        raise CanaryError("auth", "Auth issued a session for a different identity")
    if not UUID4.match(str(user.get("id", ""))):
        raise CanaryError("auth", "Auth returned no identity id")
    return session


def confirm_identity(client: httpx.Client, session: dict) -> str:
    subject = "the canary identity"
    user = ok(send(client, "GET", "/auth/v1/user", subject), subject)
    expected = (session.get("user") or {}).get("id")
    if not isinstance(user, dict) or user.get("id") != expected:
        raise CanaryError("auth", "the configured Supabase project does not recognize this "
                                  "session's identity")
    return str(expected)


def preflight(client: httpx.Client, credentials: dict, user_id: str,
              kind: str) -> tuple[dict, list[dict]]:
    """Everything that must already be true before any work item is submitted."""
    project_id = credentials["project_id"]
    project = one(rows(client, "projects", "the canary project", id=f"eq.{project_id}",
                       select="id,name,kind,source_url,workspace_id"), "canary project")
    if project.get("source_url") != credentials["source_url"]:
        raise CanaryError("source_mismatch",
                          "the canary project's configured source URL is not the source URL "
                          "these credentials authorize")
    membership = one(rows(client, "project_memberships", "the canary project membership",
                          project_id=f"eq.{project_id}", user_id=f"eq.{user_id}", select="role"),
                     "canary project membership")
    allowed = ("owner", "admin") if kind == "evolve" else ("owner", "admin", "engineer")
    if membership.get("role") not in allowed:
        raise CanaryError("authority",
                          f"the canary identity holds the '{short(membership.get('role'), 24)}' "
                          f"role; --kind {kind} needs one of {', '.join(allowed)}")
    workers = rows(client, "project_workers", "the canary project's worker registrations",
                   project_id=f"eq.{project_id}", enabled="is.true",
                   select="id,worker_user_id,enabled")
    if not workers:
        raise CanaryError("no_worker",
                          "no enabled worker identity is registered for the canary project, so "
                          "submitted work could never complete")
    if any(worker.get("worker_user_id") == user_id for worker in workers):
        raise CanaryError("no_worker",
                          "the canary identity is itself a registered worker; completion must "
                          "come from a separately operated worker")
    inflight = rows(client, "work_items", "the canary project's open work",
                    project_id=f"eq.{project_id}",
                    status=f"in.({','.join(sorted(OPEN_STATUSES))})", select="id,status")
    if inflight:
        raise CanaryError("isolation",
                          f"the canary project already has {len(inflight)} open work items; this "
                          "canary runs exactly one and will not share a queue")
    return project, workers


def check_anonymous_isolation(anonymous: httpx.Client, project_id: str,
                              work_item_id: str) -> None:
    """The publishable key alone must reveal nothing about this private work."""
    for table, params in (("projects", {"id": f"eq.{project_id}"}),
                          ("work_items", {"id": f"eq.{work_item_id}"}),
                          ("factory_runs", {"work_item_id": f"eq.{work_item_id}"})):
        subject = f"an unauthenticated read of {table}"
        response = send(anonymous, "GET", f"/rest/v1/{table}", subject,
                        params={**params, "select": "id"})
        if response.is_error:
            refused(response, subject)
            continue
        body = ok(response, subject)
        if body:
            raise CanaryError("isolation", f"{subject} returned {len(body)} private rows")


# ---------------------------------------------------------------------------
# Durable work
# ---------------------------------------------------------------------------

def work_item(client: httpx.Client, work_item_id: str) -> dict:
    return one(rows(client, "work_items", "the canary work item", id=f"eq.{work_item_id}",
                    select="*"), "canary work item")


def newest_run(client: httpx.Client, work_item_id: str) -> dict | None:
    found = rows(client, "factory_runs", "the canary work item's attempts",
                 work_item_id=f"eq.{work_item_id}", select="*", order="attempt.desc")
    return found[0] if found else None


def wait_for(description: str, deadline: Deadline, probe):
    while True:
        value = probe()
        if value is not None:
            return value
        if deadline.expired():
            raise CanaryError("timeout",
                              f"{description} did not happen within the bounded "
                              f"{int(deadline.seconds)} second canary budget")
        time.sleep(min(POLL_SECONDS, max(0.05, deadline.remaining())))


def await_status(client: httpx.Client, work_item_id: str, wanted: frozenset[str],
                 deadline: Deadline) -> dict:
    """Wait for one of the wanted statuses; any other settled status is a failure."""
    def probe():
        item = work_item(client, work_item_id)
        status = item.get("status")
        if status in wanted:
            return item
        if status in TERMINAL_STATUSES:
            code = item.get("error_code")
            raise CanaryError("work_failed",
                              f"the canary work item settled as {short(status, 24)}"
                              + (f" ({short(code, 48)})" if code else ""))
        return None

    description = "the canary work item reaching " + "/".join(sorted(wanted))
    try:
        return wait_for(description, deadline, probe)
    except CanaryError as error:
        if error.code != "timeout":
            raise
        item = work_item(client, work_item_id)
        if item.get("attempts") == 0 and newest_run(client, work_item_id) is None:
            # A queue nobody is serving is a canary failure, not a skip.
            raise CanaryError("no_worker",
                              "no registered worker claimed the submitted work item within "
                              "the bounded budget") from None
        raise


def cancel_own_work(client: httpx.Client, work_item_id: str, user_id: str) -> str:
    """Cancel this invocation's own work item, and nothing else, after a failure."""
    try:
        item = work_item(client, work_item_id)
    except CanaryError:
        return "unreadable"
    if item.get("created_by") != user_id:
        return "not_owned"
    if item.get("status") in TERMINAL_STATUSES:
        return "already_terminal"
    try:
        outcome = first(rpc(client, "cancel_work_item", {"p_work_item_id": work_item_id},
                            "cancelling this canary's own work item"))
    except CanaryError:
        return "refused"
    if isinstance(outcome, dict) and outcome.get("already_terminal"):
        return "already_terminal"
    return "cancelled"


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------

class BrowserRequests:
    """Origins the deployed page actually talked to, by purpose. No URLs kept."""

    def __init__(self) -> None:
        self.origins: set[str] = set()
        self.api_origins: set[str] = set()

    def record(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return
        origin = string_origin(url)
        if len(self.origins) < 32:
            self.origins.add(origin)
        if parts.path.startswith(API_PREFIXES) and len(self.api_origins) < 32:
            self.api_origins.add(origin)

    def check(self, stage: str, api_origin: str) -> None:
        strays = sorted(self.api_origins - {api_origin})
        if strays:
            raise CanaryError("cross_origin",
                              "the deployed page called a Supabase API on "
                              + ", ".join(short(origin, 48) for origin in strays[:3]))
        production = f"https://{PRODUCTION_PROJECT_REF}.supabase.co"
        if stage != "production" and production in self.origins:
            raise CanaryError("cross_origin",
                              f"the deployed {stage} page contacted the production Supabase "
                              "project")


def bypass_route(site_origin: str, secret: str):
    """Attach the site bypass header to site-origin requests only.

    Deployment protection is a property of the site, so the secret travels per
    request origin. A context-wide extra header would also be sent to Supabase.
    """
    def handler(route, request) -> None:
        if string_origin(request.url) == site_origin:
            route.continue_(headers={**request.headers, BYPASS_HEADER: secret})
        else:
            route.continue_()

    return handler


@contextlib.contextmanager
def signed_in_page(playwright, *, site_origin: str, api_origin: str, session: dict,
                   bypass: str, requests: BrowserRequests, project_name: str):
    """One real signed-in browser page on the deployed site, and nothing else.

    The Auth-issued session is installed once into this origin's own storage,
    exactly as the production harness does. No init script can reauthenticate a
    later page, and the bypass header is routed per origin instead of being set
    as a context-wide header that would also reach Supabase.
    """
    browser = playwright.chromium.launch()
    try:
        context = browser.new_context(viewport={"width": 1280, "height": 900},
                                      accept_downloads=True)
        context.set_default_timeout(BROWSER_TIMEOUT_MS)
        context.on("request", lambda request: requests.record(request.url))
        if bypass:
            context.route("**/*", bypass_route(site_origin, bypass))
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(short(type(error).__name__, 48)))
        page.goto(site_origin + "/workspace/projects", wait_until="domcontentloaded")
        if not page.url.startswith(site_origin + "/"):
            raise CanaryError("cross_origin",
                              "the deployed site redirected this canary to another origin "
                              "before any session was installed")
        storage_key = f"sb-{urlsplit(api_origin).hostname.split('.')[0]}-auth-token"
        page.evaluate("state => localStorage.setItem(state.key, JSON.stringify(state.session))",
                      {"key": storage_key, "session": session})
        open_project(page, site_origin, project_name)
        yield page
        if errors:
            raise CanaryError("browser",
                              "the deployed application raised browser errors: "
                              + ", ".join(sorted(set(errors))[:3]))
    finally:
        browser.close()


def open_project(page, site_origin: str, name: str) -> None:
    page.goto(site_origin + "/workspace/projects", wait_until="domcontentloaded")
    if not page.url.startswith(site_origin + "/"):
        raise CanaryError("cross_origin", "the deployed projects page left the site origin")
    page.get_by_role("button", name=re.compile("^" + re.escape(name))).first.click()
    page.get_by_label("Project name", exact=True).wait_for(state="visible")


def expect_rpc(page, method: str):
    return page.expect_response(
        lambda response: urlsplit(response.url).path == f"/rest/v1/rpc/{method}")


def submitted_row(response, api_origin: str, method: str) -> tuple[dict, str]:
    """One accepted submission, confirmed to have gone to the configured project."""
    if string_origin(response.url) != api_origin:
        raise CanaryError("cross_origin",
                          f"the deployed UI sent {method} to an unconfigured origin")
    if not response.ok:
        raise CanaryError("submission",
                          f"the deployed UI submission was refused: HTTP {response.status}")
    row = first(response.json())
    if not isinstance(row, dict):
        raise CanaryError("submission", f"{method} did not answer with a row")
    if row.get("replayed"):
        raise CanaryError("isolation",
                          "the deployed UI replayed an existing submission instead of creating "
                          "this canary's own work item")
    request_body = response.request.post_data_json or {}
    key = request_body.get("p_idempotency_key")
    if not isinstance(key, str) or not key:
        raise CanaryError("submission", f"{method} was submitted without an idempotency key")
    return row, key


# ---------------------------------------------------------------------------
# Analysis verification
# ---------------------------------------------------------------------------

def check_analysis_run(item: dict, run: dict, credentials: dict,
                       workers: list[dict]) -> dict:
    """Everything a completed repository analysis must already say about itself."""
    if run.get("status") != "succeeded":
        raise CanaryError("work_failed",
                          f"the analysis attempt ended {short(run.get('status'), 24)}")
    exposed = sorted(key for key in run if "token" in key.lower())
    if exposed:
        raise CanaryError("disclosure", "the attempt row exposed " + ", ".join(exposed[:3]))
    registered = {worker.get("worker_user_id") for worker in workers}
    if run.get("worker_user_id") not in registered:
        raise CanaryError("no_worker",
                          "the completing worker identity is not one of the project's enabled "
                          "registrations")
    match = GITHUB_SOURCE.match(credentials["source_url"])
    expected_ref = f"github.com/{match.group(1)}/{match.group(2)}"
    if run.get("source_ref") != expected_ref:
        raise CanaryError("source_mismatch",
                          "the attempt analysed a different repository than the credentials "
                          "authorize")
    commit = str(run.get("source_commit") or "")
    if not HEX40.match(commit):
        raise CanaryError("missing_record", "the attempt recorded no resolved source commit")
    if item.get("pinned_source_commit") != commit:
        raise CanaryError("stale_identity",
                          "the work item's pinned commit is not the commit the attempt analysed")
    result = run.get("result")
    summary = result.get("summary") if isinstance(result, dict) else None
    if not isinstance(summary, dict):
        raise CanaryError("missing_record", "the attempt stored no analysis summary")
    analysed = summary.get("source_files_analyzed")
    if not isinstance(analysed, int) or analysed <= 0:
        raise CanaryError("work_failed", "the attempt analysed no source files")
    return {"source_files_analyzed": analysed,
            "files_skipped": summary.get("files_skipped"),
            "findings_count": summary.get("findings_count")}


def verify_analysis_download(page, run: dict) -> None:
    """The reopened UI must hand back exactly the stored result, byte for byte."""
    panel = page.get_by_role("region", name="Repository analysis", exact=True)
    button = panel.get_by_role("button", name="Download analysis JSON", exact=True)
    button.wait_for(state="visible")
    with page.expect_download() as transfer:
        button.click()
    path = Path(transfer.value.path())
    _, size = file_digest(path, MAX_RECEIPT_BYTES, "the analysis JSON download")
    if size == 0:
        raise CanaryError("missing_record", "the analysis JSON download was empty")
    try:
        downloaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        raise CanaryError("wrong_hash", "the analysis JSON download was not readable JSON") \
            from None
    if downloaded != run.get("result"):
        raise CanaryError("wrong_hash",
                          "the downloaded analysis JSON is not the result the worker stored")


# ---------------------------------------------------------------------------
# Evolve verification
# ---------------------------------------------------------------------------

def artifact_storage_path(artifact: dict) -> str:
    """Recompute a registered artifact's path, as the browser library does."""
    kind = str(artifact.get("kind") or "")
    sha = str(artifact.get("sha256") or "")
    run_id = str(artifact.get("run_id") or "")
    if not UUID4.match(run_id) or not HEX64.match(sha) or not re.fullmatch(r"[a-z]{4,16}", kind):
        raise CanaryError("missing_record", "an artifact record is not a recognizable artifact")
    expected = f"{run_id}/{kind}/{sha}"
    if str(artifact.get("storage_path") or "") != expected:
        raise CanaryError("wrong_hash",
                          f"the {kind} artifact record does not match its private storage path")
    return expected


def check_evolve_stages(stages: list[dict], credentials: dict) -> dict:
    """The recorded pipeline: complete, passing, and bound to one configuration."""
    recorded = {}
    for stage in stages:
        name = stage.get("stage")
        if name in recorded:
            raise CanaryError("missing_record", f"the {short(name, 24)} stage was recorded twice")
        recorded[name] = stage
    missing = [name for name in EVOLVE_STAGE_ORDER if name not in recorded]
    if missing:
        raise CanaryError("missing_record",
                          "the attempt recorded no " + ", ".join(missing) + " stage")
    unexpected = sorted(set(recorded) - set(EVOLVE_STAGE_ORDER))
    if unexpected:
        raise CanaryError("missing_record",
                          "unexpected recorded stages: "
                          + ", ".join(short(name, 24) for name in unexpected[:3]))
    configuration = credentials["configuration_sha256"]
    for name in EVOLVE_STAGE_ORDER:
        payload = recorded[name].get("payload")
        if not isinstance(payload, dict):
            raise CanaryError("missing_record", f"the {name} stage recorded no payload")
        verdict = (payload.get("review") or {}).get("verdict")
        if verdict != "pass":
            raise CanaryError("review_failed",
                              f"the {name} review recorded {short(verdict, 24)}, not pass")
        if payload.get("config_sha256") != configuration:
            raise CanaryError("wrong_hash",
                              f"the {name} stage was produced under a different operator "
                              "configuration than these credentials name")
    verification = recorded["verification"]["payload"].get("artifact")
    if not isinstance(verification, dict):
        raise CanaryError("missing_record", "the verification stage recorded no artifact")
    if verification.get("verification") != "passed":
        raise CanaryError("review_failed", "the verification stage does not record a pass")
    if verification.get("baseline_reproduced") is not True:
        raise CanaryError("review_failed", "the verification stage did not reproduce a baseline")
    if verification.get("preservation_passed") is not True:
        raise CanaryError("review_failed", "the verification stage did not preserve behavior")
    checks = verification.get("checks")
    if not isinstance(checks, list) or not checks:
        raise CanaryError("review_failed", "the verification stage ran no configured checks")
    failed = [short(check.get("name"), 48) for check in checks
              if not (isinstance(check, dict) and check.get("passed") is True)]
    if failed:
        raise CanaryError("review_failed",
                          "configured checks did not pass: " + ", ".join(failed[:5]))
    implementation = recorded["implementation"]["payload"].get("artifact")
    if not isinstance(implementation, dict):
        raise CanaryError("missing_record", "the implementation stage recorded no artifact")
    candidate = implementation.get("candidate_sha256")
    if not isinstance(candidate, str) or not HEX64.match(candidate):
        raise CanaryError("missing_record",
                          "the implementation stage recorded no candidate archive digest")
    if verification.get("candidate_sha256") != candidate:
        raise CanaryError("wrong_hash",
                          "the verification stage names a different candidate than the "
                          "implementation stage produced")
    return {"candidate_sha256": candidate, "verification_checks": len(checks),
            "changed_paths": len(implementation.get("changed_paths") or [])}


def check_stage_immutability(client: httpx.Client, stage: dict) -> None:
    """Recorded review evidence must be unwritable by the signed-in human too."""
    path = f"/rest/v1/evolve_stages?id=eq.{stage['id']}"
    before = stage.get("payload", {}).get("artifact_sha256")
    refused(send(client, "PATCH", path, "rewriting a recorded Evolve stage",
                 json={"stage": "plan"}), "rewriting a recorded Evolve stage")
    refused(send(client, "DELETE", path, "deleting a recorded Evolve stage"),
            "deleting a recorded Evolve stage")
    after = one(rows(client, "evolve_stages", "the recorded Evolve stage",
                     id=f"eq.{stage['id']}", select="id,stage,payload"), "recorded Evolve stage")
    after_digest = after.get("payload", {}).get("artifact_sha256")
    if after.get("stage") != stage.get("stage") or after_digest != before:
        raise CanaryError("immutability", "a recorded Evolve stage changed after a refused write")


def check_receipt(manifest: object, credentials: dict, *, candidate_sha256: str,
                  run_id: str) -> dict:
    """The sanitized receipt must name this run's configured identities and no model.

    `implementation_sha256` is published by evolve_contract.sanitize_receipt from
    the engine's own implementation identity, so this compares the operator's
    configured digests against what the worker actually ran - it does not
    recompute or re-derive either digest here.
    """
    if not isinstance(manifest, dict):
        raise CanaryError("missing_record", "the run receipt is not a JSON object")
    if manifest.get("schema_version") != 1:
        version = short(manifest.get("schema_version"), 16)
        raise CanaryError("missing_record", f"unsupported receipt schema_version {version}")
    if manifest.get("run_id") != run_id:
        raise CanaryError("wrong_hash", "the run receipt names a different attempt")
    configuration = credentials["configuration_sha256"]
    implementation = credentials["implementation_sha256"]
    if manifest.get("config_sha256") != configuration:
        raise CanaryError("wrong_hash",
                          "the run receipt names a different operator configuration than these "
                          "credentials")
    if manifest.get("candidate_sha256") != candidate_sha256:
        raise CanaryError("wrong_hash",
                          "the run receipt names a different candidate than the implementation "
                          "stage produced")
    stages = manifest.get("stages")
    if not isinstance(stages, dict):
        raise CanaryError("missing_record", "the run receipt carries no stage receipts")
    for name in ("implementation", "verification"):
        receipt = stages.get(name)
        if not isinstance(receipt, dict):
            raise CanaryError("missing_record", f"the run receipt has no {name} receipt")
        if receipt.get("configuration_sha256") != configuration:
            raise CanaryError("wrong_hash",
                              f"the {name} receipt names a different operator configuration")
        if receipt.get("implementation_sha256") != implementation:
            raise CanaryError("wrong_hash",
                              f"the {name} receipt names a different engine implementation than "
                              "these credentials pin")
        if receipt.get("verification") != "passed":
            raise CanaryError("review_failed", f"the {name} receipt does not record a pass")
    verification = stages["verification"]
    if verification.get("mode") != "verification":
        raise CanaryError("missing_record",
                          "the verification receipt was not produced by a verification run")
    if verification.get("status") != "needs_review":
        raise CanaryError("review_failed",
                          f"the verification receipt records status "
                          f"{short(verification.get('status'), 24)}")
    for field in ("model_calls", "tokens_observed"):
        value = verification.get(field)
        if value != 0:
            raise CanaryError("verification",
                              f"the verification receipt records {field}={short(value, 16)}; "
                              "verification must re-run the configured checks with no model")
    passed = verification.get("checks_passed")
    if not isinstance(passed, int) or passed <= 0:
        raise CanaryError("review_failed", "the verification receipt passed no configured checks")
    tree = verification.get("candidate_tree_sha256")
    if not isinstance(tree, str) or not HEX64.match(tree):
        raise CanaryError("missing_record",
                          "the verification receipt records no candidate tree digest")
    if stages["implementation"].get("candidate_tree_sha256") != tree:
        raise CanaryError("wrong_hash",
                          "the verification receipt verified a different candidate tree than the "
                          "implementation receipt produced")
    return {"configuration_sha256": configuration, "implementation_sha256": implementation,
            "candidate_tree_sha256": tree, "verification_checks_passed": passed,
            "verification_model_calls": 0, "verification_tokens_observed": 0}


def download_evolve_artifacts(client: httpx.Client, anonymous: httpx.Client,
                              artifacts: list[dict]) -> tuple[list[dict], dict]:
    """Hash every registered artifact, and prove the bucket stays private."""
    kinds = [artifact.get("kind") for artifact in artifacts]
    missing = [kind for kind in EVOLVE_ARTIFACT_KINDS if kind not in kinds]
    if missing:
        raise CanaryError("missing_record",
                          "the attempt registered no " + ", ".join(missing) + " artifact")
    if kinds.count("candidate") != 1:
        raise CanaryError("missing_record",
                          f"the attempt registered {kinds.count('candidate')} candidate archives; "
                          "a decision needs exactly one")
    records, receipt = [], None
    for artifact in artifacts:
        kind = str(artifact.get("kind"))
        path = artifact_storage_path(artifact)
        subject = f"the private {kind} artifact"
        object_path = f"/storage/v1/object/authenticated/{ARTIFACT_BUCKET}/{path}"
        # The receipt is the only artifact this canary reads, so it gets the
        # tight manifest bound. Everything else is hashed and discarded.
        limit = MAX_RECEIPT_BYTES if kind == "receipt" else MAX_ARTIFACT_BYTES
        digest, size, body = stream_bytes(client, object_path, limit, subject,
                                          keep=kind == "receipt")
        if digest != artifact.get("sha256"):
            raise CanaryError("wrong_hash", f"{subject} does not hash to its registered digest")
        if size != artifact.get("bytes"):
            raise CanaryError("wrong_hash", f"{subject} is not its registered length")
        public = send(anonymous, "GET", object_path, f"an unauthenticated read of {subject}")
        refused(public, f"an unauthenticated read of {subject}")
        if kind == "receipt":
            try:
                receipt = json.loads((body or b"").decode("utf-8"))
            except (ValueError, UnicodeError):
                raise CanaryError("missing_record", "the run receipt is not JSON") from None
        records.append({"kind": kind, "sha256": artifact.get("sha256"), "bytes": size})
    if receipt is None:
        raise CanaryError("missing_record", "the attempt registered no readable run receipt")
    return records, receipt


def verify_evolve_downloads(page, artifacts: list[dict]) -> None:
    """The reopened UI must hand back the exact registered private artifacts."""
    panel = page.get_by_role("region", name="Reviewed Evolve", exact=True)
    labels = {"candidate": "Download candidate ZIP", "patch": "Download patch"}
    expected = {record["kind"]: record["sha256"] for record in artifacts}
    for kind, label in labels.items():
        button = panel.get_by_role("button", name=label, exact=True)
        button.wait_for(state="visible")
        with page.expect_download() as transfer:
            button.click()
        digest, _ = file_digest(Path(transfer.value.path()), MAX_ARTIFACT_BYTES,
                               f"the browser {kind} download")
        if digest != expected.get(kind):
            raise CanaryError("wrong_hash",
                              f"the browser {kind} download does not hash to the registered "
                              "artifact digest")


def decide_candidate(page, client: httpx.Client, *, work_item_id: str, run_id: str,
                     candidate_sha256: str, user_id: str) -> str:
    """The exact-candidate human decision, refused for anything but this archive."""
    stale = send(client, "POST", "/rest/v1/rpc/decide_evolve_work",
                 "approving a stale candidate digest",
                 json={"p_work_item_id": work_item_id, "p_run_id": run_id,
                       "p_candidate_sha256": "0" * 64, "p_approve": True})
    refused(stale, "approving a stale candidate digest")
    panel = page.get_by_role("region", name="Reviewed Evolve", exact=True)
    button = panel.get_by_role("button", name="Approve candidate", exact=True)
    button.wait_for(state="visible")
    with expect_rpc(page, "decide_evolve_work") as pending:
        button.click()
    response = pending.value
    if not response.ok:
        raise CanaryError("decision",
                          f"the deployed approval was refused: HTTP {response.status}")
    row = first(response.json())
    if not isinstance(row, dict) or row.get("approved") is not True:
        raise CanaryError("decision", "the deployed approval recorded no approval")
    if row.get("candidate_sha256") != candidate_sha256 or row.get("run_id") != run_id:
        raise CanaryError("decision", "the approval named a different attempt or candidate")
    item = work_item(client, work_item_id)
    if item.get("status") != "succeeded":
        raise CanaryError("decision",
                          f"the approved work item is {short(item.get('status'), 24)}")
    if item.get("decided_by") != user_id or not item.get("decided_at"):
        raise CanaryError("decision", "the approval was not attributed to the canary identity")
    repeated = first(rpc(client, "decide_evolve_work",
                         {"p_work_item_id": work_item_id, "p_run_id": run_id,
                          "p_candidate_sha256": candidate_sha256, "p_approve": True},
                         "repeating the identical approval"))
    if not isinstance(repeated, dict) or repeated.get("reason") != "already_decided":
        raise CanaryError("decision", "repeating the identical approval was not idempotent")
    conflicting = send(client, "POST", "/rest/v1/rpc/decide_evolve_work",
                       "reversing a recorded approval",
                       json={"p_work_item_id": work_item_id, "p_run_id": run_id,
                             "p_candidate_sha256": candidate_sha256, "p_approve": False})
    refused(conflicting, "reversing a recorded approval")
    return "approved"


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------

def write_result(path: Path, payload: dict, secrets: Secrets) -> None:
    """One bounded sanitized JSON file: digests, counts and identifiers only."""
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if len(text.encode("utf-8")) > MAX_RESULT_BYTES:
        raise CanaryError("result_limit", "the canary result exceeded its bounded size")
    secrets.assert_absent("the canary result", text)
    if path.is_symlink():
        raise CanaryError("result_path", "the result path must not be a symlink")
    if path.is_dir():
        raise CanaryError("result_path", "--output names a JSON file, not a directory")
    parent = path.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


# ---------------------------------------------------------------------------
# The canary
# ---------------------------------------------------------------------------

def run(args, site_origin: str, api_origin: str, project_ref: str | None,
        credentials: dict, secrets: Secrets, bypass: str, result: dict) -> None:
    """One work item, end to end, against one already-deployed stage.

    Facts are recorded into `result` as they are established, so a refusal
    halfway through still tells the operator which work item it created and
    whether that work item was cancelled.
    """
    deadline = Deadline(float(args.timeout_seconds))
    result.update({"site_origin": site_origin, "supabase_origin": api_origin,
                   "supabase_project_ref": project_ref, "commit": args.commit,
                   "project_id": credentials["project_id"],
                   "source_url": credentials["source_url"],
                   "timeout_seconds": args.timeout_seconds, "published": False})
    with contextlib.ExitStack() as resources:
        site = resources.enter_context(site_client(site_origin, bypass))
        manifest, manifest_digest = read_release(site)
        check_release(manifest, stage=args.stage, commit=args.commit,
                      supabase_origin=api_origin, project_ref=project_ref)
        result["release_manifest_sha256"] = manifest_digest

        session = password_session(api_origin, credentials["publishable_key"], credentials,
                                   secrets)
        client = resources.enter_context(api_client(api_origin, credentials["publishable_key"],
                                                    session))
        anonymous = resources.enter_context(api_client(api_origin,
                                                       credentials["publishable_key"]))
        user_id = confirm_identity(client, session)
        project, workers = preflight(client, credentials, user_id, args.kind)
        result["worker_registrations"] = len(workers)
        result["project_kind"] = project.get("kind")

        requests = BrowserRequests()
        # The browser driver is loaded only once the deployment has been admitted,
        # so a disabled or miswired stage is refused before any of it starts.
        from playwright.sync_api import sync_playwright

        playwright = resources.enter_context(sync_playwright())
        work_item_id = None
        try:
            # Submission happens in a real signed-in browser, then the browser is
            # closed: the work must complete without it.
            with signed_in_page(playwright, site_origin=site_origin, api_origin=api_origin,
                                session=session, bypass=bypass, requests=requests,
                                project_name=project["name"]) as page:
                if args.kind == "analysis":
                    panel = page.get_by_role("region", name="Repository analysis", exact=True)
                    button = panel.get_by_role("button", name="Analyze public repository",
                                               exact=True)
                    button.wait_for(state="visible")
                    with expect_rpc(page, "submit_repository_analysis") as pending:
                        button.click()
                    row, key = submitted_row(pending.value, api_origin,
                                             "submit_repository_analysis")
                    work_item_id = row["work_item_id"]
                    replay_rpc, replay_values = "submit_repository_analysis", {
                        "p_project_id": credentials["project_id"], "p_idempotency_key": key}
                else:
                    panel = page.get_by_role("region", name="Reviewed Evolve", exact=True)
                    panel.get_by_role("textbox", name="Change goal", exact=True) \
                        .fill(credentials["goal"])
                    button = panel.get_by_role("button", name="Submit Evolve work", exact=True)
                    button.wait_for(state="visible")
                    with expect_rpc(page, "submit_evolve_work") as pending:
                        button.click()
                    row, key = submitted_row(pending.value, api_origin, "submit_evolve_work")
                    work_item_id = row["id"]
                    replay_rpc, replay_values = "submit_evolve_work", {
                        "p_project_id": credentials["project_id"], "p_goal": credentials["goal"],
                        "p_idempotency_key": key}
            requests.check(args.stage, api_origin)
            result["work_item_id"] = work_item_id
            result["browser_submitted"] = True

            # The row must already be committed and attributed to this identity.
            # A worker may legitimately have claimed it between the click and
            # this read, so only a settled refusal is a durability failure here.
            queued = work_item(client, work_item_id)
            if queued.get("created_by") != user_id:
                raise CanaryError("submission",
                                  "the browser submission is not attributed to this canary's "
                                  "own identity")
            if queued.get("status") in ("failed", "cancelled"):
                raise CanaryError("submission",
                                  f"the browser submission was already "
                                  f"{short(queued.get('status'), 24)} when it was read back")
            check_anonymous_isolation(anonymous, credentials["project_id"], work_item_id)
            replay = first(rpc(client, replay_rpc, replay_values,
                               "replaying the browser submission"))
            replayed_id = replay.get("work_item_id") or replay.get("id")
            if not replay.get("replayed") or replayed_id != work_item_id:
                raise CanaryError("isolation",
                                  "replaying the submission queued a second work item instead of "
                                  "returning the first")
            result["idempotent_replay"] = True

            if args.kind == "analysis":
                item = await_status(client, work_item_id, frozenset({"succeeded"}), deadline)
                attempt = newest_run(client, work_item_id)
                if attempt is None:
                    raise CanaryError("missing_record", "the completed work item has no attempt")
                result["run_id"] = attempt["id"]
                result["source_commit"] = attempt.get("source_commit")
                result["source_ref"] = attempt.get("source_ref")
                result["analysis_summary"] = check_analysis_run(item, attempt, credentials,
                                                                workers)
                with signed_in_page(playwright, site_origin=site_origin, api_origin=api_origin,
                                    session=session, bypass=bypass, requests=requests,
                                    project_name=project["name"]) as page:
                    verify_analysis_download(page, attempt)
                result["browser_verified_download"] = True
            else:
                await_status(client, work_item_id, frozenset({"awaiting_approval"}), deadline)
                attempt = newest_run(client, work_item_id)
                if attempt is None:
                    raise CanaryError("missing_record", "the awaiting work item has no attempt")
                if attempt.get("status") != "awaiting_approval":
                    raise CanaryError("work_failed",
                                      f"the attempt is {short(attempt.get('status'), 24)}, not "
                                      "awaiting approval")
                run_id = attempt["id"]
                result["run_id"] = run_id
                result["source_commit"] = attempt.get("source_commit")
                result["source_ref"] = attempt.get("source_ref")
                item = work_item(client, work_item_id)
                if item.get("evolve_config_sha256") != credentials["configuration_sha256"]:
                    raise CanaryError("wrong_hash",
                                      "the work item was accepted under a different operator "
                                      "configuration than these credentials name")
                stages = rows(client, "evolve_stages", "the recorded Evolve stages",
                              run_id=f"eq.{run_id}", select="id,stage,payload",
                              order="created_at")
                evidence = check_evolve_stages(stages, credentials)
                check_stage_immutability(client, stages[0])
                artifacts = rows(client, "evolve_artifacts", "the registered Evolve artifacts",
                                 run_id=f"eq.{run_id}",
                                 select="id,run_id,kind,sha256,bytes,storage_path",
                                 order="created_at")
                records, receipt = download_evolve_artifacts(client, anonymous, artifacts)
                candidate = next(record for record in records if record["kind"] == "candidate")
                if candidate["sha256"] != evidence["candidate_sha256"]:
                    raise CanaryError("wrong_hash",
                                      "the registered candidate archive is not the candidate the "
                                      "implementation stage recorded")
                result["stages"] = list(EVOLVE_STAGE_ORDER)
                result["reviews_passed"] = True
                result["stages_immutable"] = True
                result["artifacts"] = records
                result["candidate_sha256"] = candidate["sha256"]
                result["verification_checks"] = evidence["verification_checks"]
                result["changed_paths"] = evidence["changed_paths"]
                result["receipt"] = check_receipt(receipt, credentials,
                                                  candidate_sha256=candidate["sha256"],
                                                  run_id=run_id)
                with signed_in_page(playwright, site_origin=site_origin, api_origin=api_origin,
                                    session=session, bypass=bypass, requests=requests,
                                    project_name=project["name"]) as page:
                    verify_evolve_downloads(page, records)
                    result["decision"] = decide_candidate(
                        page, client, work_item_id=work_item_id, run_id=run_id,
                        candidate_sha256=candidate["sha256"], user_id=user_id)
                result["browser_verified_download"] = True
            requests.check(args.stage, api_origin)
            result["observed_origins"] = sorted(requests.origins)[:8]

            # A deployment swapped underneath this canary invalidates everything
            # above it: the identity that was checked is no longer the one served.
            later, later_digest = read_release(site)
            if later_digest != manifest_digest or later != manifest:
                raise CanaryError("stale_identity",
                                  "the deployed release manifest changed while this canary ran")
        except Exception:
            # Only this invocation's own work item, and only while it is open.
            if work_item_id:
                result["cancelled_own_work"] = cancel_own_work(client, work_item_id, user_id)
            raise


def arguments(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        prog="stage_smoke.py", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", required=True, choices=STAGES)
    parser.add_argument("--site-origin", required=True,
                        help="Deployed site origin, exactly as configured for this stage")
    parser.add_argument("--supabase-origin", required=True,
                        help="Supabase origin this stage must be wired to")
    parser.add_argument("--commit", required=True,
                        help="40-character lowercase source commit the deployment must name")
    parser.add_argument("--kind", required=True, choices=KINDS)
    parser.add_argument("--credentials", required=True,
                        help="Private 0600 JSON canary identity; never a service-role key")
    parser.add_argument("--output", required=True,
                        help="Path of the bounded sanitized result JSON file to write")
    parser.add_argument("--timeout-seconds", type=int, default=DEFAULT_TIMEOUT_SECONDS,
                        help=f"Bounded completion budget "
                             f"({MIN_TIMEOUT_SECONDS}-{MAX_TIMEOUT_SECONDS} seconds)")
    args = parser.parse_args(argv)
    if not HEX40.match(args.commit):
        parser.error("--commit must be a 40-character lowercase hexadecimal commit SHA")
    if not MIN_TIMEOUT_SECONDS <= args.timeout_seconds <= MAX_TIMEOUT_SECONDS:
        parser.error(f"--timeout-seconds must be between {MIN_TIMEOUT_SECONDS} and "
                     f"{MAX_TIMEOUT_SECONDS}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    secrets = Secrets()
    bypass = os.environ.get(BYPASS_ENVIRONMENT) or ""
    secrets.add("the site protection bypass secret", bypass)
    started = time.monotonic()
    outcome: dict = {"schema_version": 1, "status": "failed", "stage": args.stage,
                     "kind": args.kind, "canary_id": uuid.uuid4().hex[:12]}
    code = 1
    try:
        credentials = load_credentials(Path(args.credentials), args.kind)
        secrets.add("the canary password", credentials["password"])
        site, api, ref = check_stage_target(args.stage, args.site_origin, args.supabase_origin)
        run(args, site, api, ref, credentials, secrets, bypass, outcome)
        outcome["status"] = "passed"
        code = 0
    except CanaryError as error:
        outcome["failure"] = {"code": error.code,
                              "message": short(secrets.scrub(error.message), MAX_MESSAGE_CHARS)}
    except Exception as error:
        # Only the type: a third-party failure can quote a page, a body or a file.
        outcome["failure"] = {"code": "unexpected_error", "message": type(error).__name__}
    outcome["elapsed_seconds"] = round(time.monotonic() - started, 1)
    try:
        write_result(Path(args.output), outcome, secrets)
    except CanaryError as error:
        print(f"FAIL {error.code}: {secrets.scrub(error.message)}", file=sys.stderr)
        return 1
    if code:
        failure = outcome["failure"]
        print(f"FAIL {args.stage} {args.kind} canary - {failure['code']}: {failure['message']}",
              file=sys.stderr)
    else:
        print(f"PASS {args.stage} {args.kind} canary: deployed manifest matched "
              f"{args.commit[:12]} on {outcome['supabase_origin']}, a real signed-in browser "
              f"submission completed through a separately operated worker, and the private "
              f"evidence verified. Nothing was deployed or published.")
    return code


if __name__ == "__main__":
    sys.exit(main())
