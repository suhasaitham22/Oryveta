"""Trusted VM entrypoint for one disposable cloud Evolve attempt.

This module is the only thing the cloud supervisor runs inside a sandbox VM,
as the dedicated unprivileged account `deploy/cloud-bootstrap.sh` provisions:

    runuser -u oryveta -- /opt/oryveta/venv/bin/python \
        -m oryveta_engine.cloud_worker {receive|run|evidence-info|evidence-chunk}

It adds no authority. The reviewed Evolve controller, the Docker isolation, the
model boundary and the Supabase metadata authority are exactly the ones the
local worker uses; what is new here is a bounded, one-shot handover of secrets
into a machine that is destroyed afterwards:

* `receive` is the only way a credential enters the VM, and it arrives on
  stdin - never in argv, never in an environment value, never in a log. The
  payload is validated completely, the pinned runner image is pulled and proved
  to be the exact reviewed bytes on linux/amd64, and only then is anything
  written to disk. A malformed payload therefore leaves no file and claims no
  work. No Supabase or Groq request is made: admission is a local decision.
* `run` takes at most one claimed work item with the ordinary
  `EvolveRuntimeWorker`, with a single addition - the operator's Groq
  credential *reference* - and removes the session and the key in a `finally`.
  Everything the worker and its children print stays in the private work root;
  the only thing on stdout is one small JSON object whose status is read back
  from the run row this process owned, never inferred from an exit code.
* `evidence-info` and `evidence-chunk` export the private evidence as one
  bounded opaque archive the supervisor can store before destroying the VM.
  The archive carries the work root only, so the session, the API key and the
  reviewed operator configuration are excluded by construction; symlinks are
  never followed and nothing is ever extracted here.

Two deliberate refusals. The Evolve work root holds the only complete record of
what ran, so this module never sweeps it and never deletes a previous attempt's
raw evidence; instead a one-shot marker makes a second `run` on the same VM
refuse outright, which is also how "one attempt per sandbox" is enforced. And
an access-only session cannot be refreshed, so a payload whose session would
expire before the attempt could finish is refused before the VM is used at all.

Failure codes (`CloudWorkerRefused`; messages are fixed literals and short
enumerated codes, never a secret, a path or an upstream body):

* ``payload_too_large`` / ``payload_invalid``  the admission payload is not the
  one bounded strict object this entrypoint accepts.
* ``privileged_credential``  a service-role, secret or personal key was offered
  where only a browser key or a worker session may appear.
* ``session_too_short``  the access-only session could not outlive the attempt.
* ``invalid_config``  the reviewed operator configuration is not one this
  deployment runs: a hosted Groq model in the default local Docker context.
* ``runner_image_unavailable`` / ``runner_image_mismatch`` /
  ``runner_daemon_unsupported`` / ``runner_preflight_failed``  the pinned image
  could not be pulled, is not the reviewed immutable image, or the local daemon
  is not the linux/amd64 one the reviewed checks assume.
* ``already_initialized`` / ``not_initialized`` / ``attempt_already_started``
  the VM is not in the state this command requires.
* ``platform_unsupported`` / ``privileged_process``  the host or the identity
  running this command is not the one the isolation assumes.
* ``worker_credentials`` / ``worker_setup_failed``  the stored session or the
  stored configuration cannot start a worker at all.
* ``evidence_unavailable`` / ``evidence_offset_invalid``  the private archive is
  missing, oversized, or was asked for outside its deterministic bounds.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import contextlib
import datetime
import gzip
import hashlib
import io
import json
import math
import os
import platform
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .cloud_model import GROQ_KEY_FILE_ENV, checked_api_key
from .coding_config import load_spec, parse_spec
from .coding_contract import CodingError, FactorySpec, GroqModelSpec, canonical_json, strict_json
from .coding_sandbox import DockerRunner, control_environment
from .evolve_runtime import (
    EvolveRuntimeWorker, _private_directory, _private_file, evolve_error_code,
)
from .factory_runtime import (
    SESSION_ACCESS_ONLY, CredentialError, FactoryRuntimeClient, FactoryRuntimeError,
    WorkerCredentials,
)

# The one fixed root. A cloud VM serves a single project and a single attempt,
# so nothing here is configurable: a path argument would be one more thing a
# compromised supervisor call could point somewhere else.
STATE_ROOT = Path("/var/lib/oryveta")
WORK_ROOT_NAME = "runs"
CREDENTIALS_NAME = "credentials.json"
MODEL_KEY_NAME = "model.key"
CONFIG_NAME = "config.json"
CONTROL_NAME = "control.json"
EVIDENCE_NAME = "evidence.tar.gz"
WORKER_LOG_NAME = "worker.log"
ATTEMPT_MARKER_NAME = ".oryveta-cloud-attempt.json"
EXPORT_MANIFEST_NAME = "export.json"
EVIDENCE_PREFIX = "evidence"

# Never exported and never archived, wherever they are found. The layout
# already keeps them outside the exported tree; this is the second fence.
PRIVATE_NAMES = frozenset({CREDENTIALS_NAME, MODEL_KEY_NAME, CONFIG_NAME, CONTROL_NAME,
                           EVIDENCE_NAME})

PAYLOAD_SCHEMA_VERSION = 1
MAX_PAYLOAD_BYTES = 256 * 1024
PAYLOAD_KEYS = frozenset({"schema_version", "project_id", "supabase_url", "publishable_key",
                          "access_token", "expires_at", "model_key", "config",
                          "runner_pull_ref", "max_run_seconds"})

MIN_RUN_SECONDS = 60
MAX_RUN_SECONDS = 1800
# An access-only session cannot be refreshed, so it has to outlive the whole
# attempt plus the final authoritative status read, with room for the client's
# own 60 second refresh skew.
SESSION_MARGIN_SECONDS = 180

MAX_ORIGIN_LENGTH = 256
MAX_BROWSER_KEY_LENGTH = 512
MAX_ACCESS_TOKEN_LENGTH = 8192
MAX_PULL_REF_LENGTH = 512
MAX_DOCKER_OUTPUT_CHARS = 65_536

REQUIRED_PLATFORM = "linux/amd64"
REQUIRED_OS = "linux"
REQUIRED_ARCH = "amd64"
DOCKER_PULL_TIMEOUT_SECONDS = 600.0
DOCKER_INSPECT_TIMEOUT_SECONDS = 30.0

EVIDENCE_MAX_BYTES = 32 * 1024 * 1024
EVIDENCE_CHUNK_BYTES = 256 * 1024
# tar writes a 512 byte header per member, pads content to the block size and
# ends with two zero blocks. Selecting members against that exact cost is what
# bounds the archive instead of hoping compression is enough.
TAR_BLOCK_BYTES = 512
TAR_TRAILER_BYTES = 2 * TAR_BLOCK_BYTES
EXPORT_MANIFEST_RESERVE_BYTES = 4 * TAR_BLOCK_BYTES

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The same project host shape the browser configuration accepts.
SUPABASE_HOST_PATTERN = re.compile(r"[a-z0-9]{20}\.supabase\.co")
PUBLISHABLE_PREFIX = "sb_publishable_"
MIN_PUBLISHABLE_SUFFIX = 16
# A secret API key, a personal access token, or a legacy service key pasted
# into a field that may only ever hold a public or a user credential.
PRIVILEGED_PREFIXES = ("sb_secret_", "sbp_", "service_role")
PRIVILEGED_ROLES = frozenset({"service_role", "supabase_admin", "postgres", "dashboard_user"})
JWT_PATTERN = re.compile(r"[A-Za-z0-9_-]{4,2048}\.[A-Za-z0-9_-]{4,8192}\.[A-Za-z0-9_-]{4,2048}")

# A digest-pinned image reference: an optional registry host, a bounded
# repository path, and the manifest digest that makes the reference immutable.
# A tag is deliberately unrepresentable here.
RUNNER_PULL_REF_PATTERN = re.compile(
    r"(?:[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]{1,5})?/)?"
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*"
    r"@sha256:[0-9a-f]{64}")

# The metadata authority's own vocabulary, re-used rather than re-invented:
# `factory_runs.status` and `factory_runs.error_code` are what a run row holds.
RUN_STATUS_PATTERN = re.compile(r"[a-z][a-z_]{2,31}")
ERROR_CODE_PATTERN = re.compile(r"[a-z][a-z0-9_]{2,47}")
UNKNOWN_STATUS = "unknown"
STATUS_UNREADABLE_CODE = "run_status_unreadable"


class CloudWorkerRefused(Exception):
    """A refusal carrying a fixed code and a fixed detail, and nothing else.

    Every construction site passes literals or an already-enumerated short
    code, so printing this exception cannot disclose a credential, a host path,
    an upstream body or an operator value.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _refuse(code: str, detail: str) -> CloudWorkerRefused:
    return CloudWorkerRefused(code, detail)


# -- the admission payload ---------------------------------------------------


def jwt_claims(token: str) -> dict[str, Any] | None:
    """The unverified claim set of a JWT-shaped token, or None.

    No signature is checked and nothing here is evidence that a token is
    valid: this exists only so a *privileged* token can be refused on sight
    instead of being handed to a disposable machine. A token that is not
    JWT-shaped is not an error, it is simply opaque.
    """
    if not JWT_PATTERN.fullmatch(token):
        return None
    segment = token.split(".")[1]
    try:
        raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
        claims = json.loads(raw.decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeError):
        return None
    return claims if isinstance(claims, dict) else None


def _opaque_token(value: object, key: str, maximum: int) -> str:
    """One bounded printable token, refused without echoing its value."""
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or any(not 0x21 <= ord(character) <= 0x7E for character in value)):
        raise _refuse("payload_invalid", f"{key} is not one bounded opaque token")
    return value


def _unprivileged(value: str, key: str) -> str:
    for prefix in PRIVILEGED_PREFIXES:
        if value.startswith(prefix):
            raise _refuse("privileged_credential",
                          f"{key} is a secret, service-role or personal access key")
    return value


def browser_key(value: object) -> str:
    """Accept only the key a browser already publishes for this project."""
    key = _unprivileged(_opaque_token(value, "publishable_key", MAX_BROWSER_KEY_LENGTH),
                        "publishable_key")
    if key.startswith(PUBLISHABLE_PREFIX):
        if len(key) < len(PUBLISHABLE_PREFIX) + MIN_PUBLISHABLE_SUFFIX:
            raise _refuse("payload_invalid", "publishable_key is not a usable publishable key")
        return key
    claims = jwt_claims(key)
    role = claims.get("role") if claims else None
    if role != "anon":
        raise _refuse("privileged_credential",
                      "publishable_key is not an anonymous browser key")
    return key


def worker_access_token(value: object, expires_at: int) -> tuple[str, int]:
    """Accept one worker session token and the expiry it can actually honour.

    The token is opaque by contract, exactly as the credential file treats it.
    When it happens to be JWT-shaped, two further refusals apply - a privileged
    role, and an unreadable expiry - and the session's effective expiry is
    clamped to the token's own `exp`. The clamp only ever shortens: a supervisor
    computing `time.time() + expires_in` lands a fraction of a second past the
    server's integer `exp`, and believing that fraction is how an access-only
    session gets used after it has stopped working.
    """
    token = _unprivileged(_opaque_token(value, "access_token", MAX_ACCESS_TOKEN_LENGTH),
                          "access_token")
    claims = jwt_claims(token)
    if claims is None:
        return token, expires_at
    if claims.get("role") in PRIVILEGED_ROLES:
        raise _refuse("privileged_credential",
                      "access_token carries a privileged Supabase role")
    expiry = claims.get("exp")
    if type(expiry) is not int or expiry <= 0:
        raise _refuse("payload_invalid", "access_token declares no bounded expiry")
    return token, min(expiry, expires_at)


def supabase_origin(value: object) -> str:
    """One fixed HTTPS Supabase project origin, with nothing else attached."""
    text = _opaque_token(value, "supabase_url", MAX_ORIGIN_LENGTH)
    url = urlsplit(text)
    try:
        port = url.port
    except ValueError:
        raise _refuse("payload_invalid", "supabase_url does not name a usable host") from None
    if (url.scheme != "https" or not url.hostname
            or not SUPABASE_HOST_PATTERN.fullmatch(url.hostname) or port is not None
            or url.username or url.password or url.path not in {"", "/"}
            or url.query or url.fragment):
        raise _refuse("payload_invalid",
                      "supabase_url must be one https://<ref>.supabase.co origin")
    return f"https://{url.hostname}"


def _whole_seconds(value: object, key: str) -> int:
    """A finite positive instant, floored: rounding up would extend a session."""
    if type(value) not in {int, float} or not math.isfinite(value) or value <= 0:
        raise _refuse("payload_invalid", f"{key} must be a finite positive epoch second")
    return int(math.floor(value))


@dataclass(frozen=True)
class Admission:
    """One validated handover, with every secret excluded from `repr`."""

    project_id: str
    supabase_url: str
    runner_pull_ref: str
    max_run_seconds: int
    expires_at: int
    publishable_key: str = field(repr=False)
    access_token: str = field(repr=False)
    model_key: str = field(repr=False)
    config: dict[str, Any] = field(repr=False)
    spec: FactorySpec = field(repr=False)


def admit_payload(raw: bytes) -> Admission:
    """Validate one supervisor payload completely, before anything is written.

    Order matters: nothing in here touches the filesystem, the control plane or
    the provider, so a malformed or privileged payload cannot leave a file
    behind, cannot pull an image and cannot claim work.
    """
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise _refuse("payload_too_large", "the admission payload exceeds its bound")
    try:
        data = strict_json(raw)
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError):
        raise _refuse("payload_invalid",
                      "the admission payload must be unambiguous UTF-8 JSON") from None
    if not isinstance(data, dict) or set(data) != PAYLOAD_KEYS:
        raise _refuse("payload_invalid",
                      "the admission payload has missing or unsupported fields")
    if type(data["schema_version"]) is not int or data["schema_version"] != PAYLOAD_SCHEMA_VERSION:
        raise _refuse("payload_invalid", "unsupported admission payload version")

    seconds = data["max_run_seconds"]
    if type(seconds) is not int or not MIN_RUN_SECONDS <= seconds <= MAX_RUN_SECONDS:
        raise _refuse("payload_invalid", "max_run_seconds is outside its allowed range")
    project = data["project_id"]
    if not isinstance(project, str) or not UUID_PATTERN.fullmatch(project):
        raise _refuse("payload_invalid", "project_id is not one canonical lowercase UUID")

    config = data["config"]
    if not isinstance(config, dict):
        raise _refuse("payload_invalid", "config must be the reviewed operator object")
    try:
        spec = parse_spec(config)
    except CodingError as exception:
        # Only the enumerated code travels: a configuration message could
        # repeat an operator value.
        raise _refuse("invalid_config", exception.code) from None
    if not isinstance(spec.model, GroqModelSpec):
        raise _refuse("invalid_config",
                      "a cloud attempt runs only the reviewed hosted Groq model")
    if spec.runner.docker_context != "default":
        raise _refuse("invalid_config",
                      "a cloud attempt runs only the default local Docker context")

    pull_ref = data["runner_pull_ref"]
    if (not isinstance(pull_ref, str) or len(pull_ref) > MAX_PULL_REF_LENGTH
            or not RUNNER_PULL_REF_PATTERN.fullmatch(pull_ref)):
        raise _refuse("payload_invalid",
                      "runner_pull_ref must be a digest-pinned image reference")

    try:
        model_key = checked_api_key(data["model_key"])
    except CodingError:
        raise _refuse("model_credentials",
                      "model_key is not one bounded opaque API key") from None

    # Shape and privilege before the clock, so a refusal names the credential
    # that is wrong rather than the deadline it would also have missed.
    origin = supabase_origin(data["supabase_url"])
    publishable_key = browser_key(data["publishable_key"])
    declared = _whole_seconds(data["expires_at"], "expires_at")
    access_token, effective = worker_access_token(data["access_token"], declared)
    if effective - time.time() < seconds + SESSION_MARGIN_SECONDS:
        raise _refuse("session_too_short",
                      "the worker session expires before this attempt could finish")
    return Admission(
        project_id=project, supabase_url=origin, runner_pull_ref=pull_ref,
        max_run_seconds=seconds, expires_at=effective, publishable_key=publishable_key,
        access_token=access_token, model_key=model_key, config=config, spec=spec)


# -- the pinned runner image -------------------------------------------------


def _docker(arguments: list[str], *, timeout: float, code: str) -> str:
    """One bounded trusted Docker CLI call, whose output is never echoed back."""
    try:
        completed = subprocess.run(
            ["docker", *arguments], capture_output=True, check=False,
            env=control_environment(), timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        raise _refuse(code, "the local Docker CLI could not be run") from None
    if completed.returncode != 0:
        raise _refuse(code, "the local Docker CLI refused this trusted command")
    return completed.stdout.decode("utf-8", "replace")[:MAX_DOCKER_OUTPUT_CHARS]


def provision_runner(spec: FactorySpec, pull_ref: str) -> dict[str, str]:
    """Pull the pinned reference and prove it is the reviewed image, locally.

    A pull is the one network action admission takes. It proves three separate
    things, because a digest alone proves none of them on its own machine: the
    reference resolved to the immutable image ID the reviewed configuration
    names, that image is linux/amd64, and the local daemon that will run it
    agrees. The reviewed configuration and its pins are read, never rewritten.
    """
    _docker(["pull", "--platform", REQUIRED_PLATFORM, "--quiet", pull_ref],
            timeout=DOCKER_PULL_TIMEOUT_SECONDS, code="runner_image_unavailable")
    raw = _docker(["image", "inspect", pull_ref, "--format", "{{json .}}"],
                  timeout=DOCKER_INSPECT_TIMEOUT_SECONDS, code="runner_image_unavailable")
    try:
        payload = strict_json(raw.strip() or "null")
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError):
        raise _refuse("runner_image_unavailable",
                      "the Docker CLI returned unreadable JSON") from None
    if isinstance(payload, list) and len(payload) == 1:
        payload = payload[0]
    if not isinstance(payload, dict):
        raise _refuse("runner_image_unavailable", "the Docker CLI returned an unexpected object")
    if payload.get("Id") != spec.runner.image:
        raise _refuse("runner_image_mismatch",
                      "the pulled reference is not the reviewed immutable image ID")
    if payload.get("Os") != REQUIRED_OS or payload.get("Architecture") != REQUIRED_ARCH:
        raise _refuse("runner_image_mismatch", "the pulled image is not a linux/amd64 image")
    digests = payload.get("RepoDigests")
    if not isinstance(digests, list) or pull_ref not in digests:
        raise _refuse("runner_image_mismatch",
                      "the local image does not carry the pinned repository digest")
    # The reviewed sandbox's own observation: context endpoint, daemon and
    # image, checked by the same code the local deployment uses.
    try:
        observed = asyncio.run(DockerRunner(spec.runner).preflight())
    except CodingError as exception:
        raise _refuse("runner_preflight_failed", exception.code) from None
    if observed.get("daemon_os") != REQUIRED_OS or observed.get("daemon_arch") != REQUIRED_ARCH:
        raise _refuse("runner_daemon_unsupported",
                      "the local Docker daemon is not the linux/amd64 one the checks assume")
    return {"image_id": spec.runner.image, "daemon_arch": REQUIRED_ARCH,
            "daemon_os": REQUIRED_OS}


# -- private state -----------------------------------------------------------


def _write_private(path: Path, payload: bytes) -> None:
    """Publish one owner-private file atomically, never group or world readable."""
    descriptor, temporary = tempfile.mkstemp(prefix=".oryveta-cloud-", dir=str(path.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _read_private_json(path: Path, code: str, detail: str) -> dict[str, Any]:
    """Read one owner-private JSON object this account owns, or refuse."""
    try:
        if path.is_symlink():
            raise ValueError("symlink")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
                raise ValueError("not owner private")
            data = strict_json(handle.read(MAX_PAYLOAD_BYTES + 1))
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        raise _refuse(code, detail) from None
    if not isinstance(data, dict):
        raise _refuse(code, detail)
    return data


def _normalize_environment(root: Path) -> None:
    """Keep an inherited environment from redirecting the Docker CLI.

    `runuser` hands this process the caller's environment, which on a freshly
    provisioned VM is root's. A `HOME` or `DOCKER_CONFIG` this account cannot
    read - or one that names another endpoint - would be the supervisor's
    machine deciding where containers run, so both are reset to this account's
    own private root before any Docker call.
    """
    os.environ["HOME"] = str(root)
    for name in ("DOCKER_CONFIG", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY",
                 "DOCKER_CERT_PATH"):
        os.environ.pop(name, None)


def _require_linux() -> None:
    if platform.system() != "Linux":
        raise _refuse("platform_unsupported",
                      "a cloud Evolve attempt runs only on a Linux host")


def _require_unprivileged() -> None:
    """The attempt runs model output and untrusted candidates, never as root.

    The container user is derived from this process's identity, so a root
    worker would also be the one case the sandbox has to substitute an
    identity for. Refusing here keeps the isolation the reviewed one.
    """
    if os.geteuid() == 0:
        raise _refuse("privileged_process",
                      "the cloud worker must run as its own unprivileged account")


# -- receive -----------------------------------------------------------------


def receive(root: Path, raw: bytes) -> dict[str, Any]:
    """Admit one attempt: validate, provision, then store the handover privately.

    Nothing is written until the payload has been fully validated and the pinned
    image has been proved, so a refusal leaves the VM exactly as it was. The
    reviewed configuration is stored verbatim and re-read from disk, so the
    worker that runs later loads the same fingerprint admission approved.
    """
    _require_linux()
    # The private root exists before anything else so the normalized `HOME`
    # names a real directory this account owns; it stays empty until the
    # payload and the image have both been proved.
    _private_directory(root)
    _normalize_environment(root)
    if (root / CONTROL_NAME).exists() or (root / WORK_ROOT_NAME / ATTEMPT_MARKER_NAME).exists():
        raise _refuse("already_initialized", "this cloud VM has already admitted an attempt")
    admission = admit_payload(raw)
    observed = provision_runner(admission.spec, admission.runner_pull_ref)

    _private_directory(root / WORK_ROOT_NAME)
    _write_private(root / CONFIG_NAME, (canonical_json(admission.config) + "\n").encode("utf-8"))
    try:
        stored = load_spec(root / CONFIG_NAME)
    except CodingError as exception:
        raise _refuse("invalid_config", exception.code) from None
    if stored.digest != admission.spec.digest:
        raise _refuse("invalid_config",
                      "the stored configuration is not the one admission approved")
    _write_private(root / MODEL_KEY_NAME, admission.model_key.encode("ascii"))
    # An access-only session: the refresh token stays with the supervisor, so a
    # compromised VM cannot mint a new session for this project.
    _write_private(root / CREDENTIALS_NAME, (json.dumps({
        "supabase_url": admission.supabase_url,
        "publishable_key": admission.publishable_key,
        "project_id": admission.project_id,
        "session_kind": SESSION_ACCESS_ONLY,
        "access_token": admission.access_token,
        "expires_at": admission.expires_at,
    }, indent=2) + "\n").encode("utf-8"))
    # Non-secret limits only, so `run` needs no payload and no argument of its
    # own to know what it was admitted for.
    _write_private(root / CONTROL_NAME, (json.dumps({
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "project_id": admission.project_id,
        "max_run_seconds": admission.max_run_seconds,
        "runner_pull_ref": admission.runner_pull_ref,
        "image_id": admission.spec.runner.image,
        "config_sha256": admission.spec.digest,
        "session_expires_at": admission.expires_at,
        "admitted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }, indent=2) + "\n").encode("utf-8"))
    return {"ready": True, "project_id": admission.project_id,
            "config_sha256": admission.spec.digest, "image_id": admission.spec.runner.image,
            "daemon_arch": observed["daemon_arch"],
            "max_run_seconds": admission.max_run_seconds,
            "session_expires_at": admission.expires_at}


# -- run ---------------------------------------------------------------------


class _OwnedRunWorker(EvolveRuntimeWorker):
    """The ordinary worker, which also remembers the attempt it owned.

    `claim` is the existing seam where authority over one run is acquired, so
    recording it there is enough to read that run's authoritative status back
    afterwards - without a second claim, a lease transfer or any new privilege.
    """

    def __post_init__(self) -> None:
        super().__post_init__()
        self.claimed: dict[str, Any] | None = None

    def claim(self) -> dict | None:
        claim = super().claim()
        if isinstance(claim, dict) and claim.get("run_id"):
            self.claimed = claim
        return claim


@contextlib.contextmanager
def _captured_output(path: Path):
    """Keep every byte the worker and its children print in private evidence.

    A check's output is the operator's protected expected output and a trace
    can name a customer's source, so neither may reach the supervisor's
    transcript. The file descriptors are replaced, not just `sys.stdout`, so
    supervised child processes are captured too.
    """
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    os.fchmod(descriptor, 0o600)
    saved_out, saved_error = os.dup(1), os.dup(2)
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(descriptor, 1)
        os.dup2(descriptor, 2)
        # Embedded callers may wrap Python's streams around descriptors other
        # than 1/2. Redirect both layers; children still inherit the private FDs.
        with os.fdopen(os.dup(descriptor), "w", encoding="utf-8", buffering=1) as stream:
            with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                yield
    finally:
        with contextlib.suppress(ValueError, OSError):
            sys.stdout.flush()
        with contextlib.suppress(ValueError, OSError):
            sys.stderr.flush()
        os.dup2(saved_out, 1)
        os.dup2(saved_error, 2)
        for handle in (saved_out, saved_error, descriptor):
            with contextlib.suppress(OSError):
                os.close(handle)


def read_control(root: Path) -> dict[str, Any]:
    """The non-secret limits this VM was admitted for."""
    data = _read_private_json(root / CONTROL_NAME, "not_initialized",
                              "this cloud VM has not admitted an attempt")
    if (data.get("schema_version") != PAYLOAD_SCHEMA_VERSION
            or not isinstance(data.get("project_id"), str)
            or not UUID_PATTERN.fullmatch(data["project_id"])
            or type(data.get("max_run_seconds")) is not int
            or not MIN_RUN_SECONDS <= data["max_run_seconds"] <= MAX_RUN_SECONDS
            or not isinstance(data.get("config_sha256"), str)):
        raise _refuse("not_initialized", "the stored attempt control file is not usable")
    return data


def _owned_run_outcome(client: Any, run_id: str) -> tuple[str, str | None]:
    """The status of the run this process owned, as the authority recorded it."""
    try:
        rows = client.select("factory_runs", {"id": f"eq.{run_id}",
                                              "select": "status,error_code"})
    except (FactoryRuntimeError, CredentialError, CodingError, OSError):
        return UNKNOWN_STATUS, STATUS_UNREADABLE_CODE
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        status = row.get("status")
        if not isinstance(status, str) or not RUN_STATUS_PATTERN.fullmatch(status):
            continue
        code = row.get("error_code")
        if not isinstance(code, str) or not ERROR_CODE_PATTERN.fullmatch(code):
            code = None
        return status, code
    return UNKNOWN_STATUS, STATUS_UNREADABLE_CODE


def _attempt(control: dict[str, Any], root: Path, work_root: Path) -> dict[str, Any]:
    """One claim, taken with the ordinary worker, reported from its run row."""
    try:
        credentials = WorkerCredentials.load(root / CREDENTIALS_NAME)
    except CredentialError:
        raise _refuse("worker_credentials", "the stored worker session is unusable") from None
    with FactoryRuntimeClient(credentials) as client:
        try:
            worker = _OwnedRunWorker(
                client=client, project_id=control["project_id"],
                config_path=root / CONFIG_NAME, work_root=work_root,
                max_run_seconds=control["max_run_seconds"])
        except (CodingError, ValueError) as exception:
            raise _refuse("worker_setup_failed", evolve_error_code(exception)) from None
        code: str | None = None
        with _captured_output(work_root / WORKER_LOG_NAME):
            try:
                worker.verify_registration()
                # Exactly one attempt. A cloud VM is disposable and its
                # admission was granted for one work item, so there is no
                # polling loop to stop and nothing to claim afterwards.
                worker.run_once()
            except KeyboardInterrupt:
                code = "worker_interrupted"
            except Exception as exception:
                # The traceback is operator-only private evidence. Only the
                # short enumerated code is allowed to reach stdout, and the
                # run row remains the authority on what the attempt did.
                traceback.print_exc()
                code = evolve_error_code(exception)
            finally:
                if worker.store is not None:
                    worker.store.close()
        claim = worker.claimed
        if claim is None:
            # Nothing was claimed, so there is no run row to read and no
            # outcome to report beyond why this process stopped.
            return {"worked": False, "status": None, "error_code": code}
        status, recorded = _owned_run_outcome(client, str(claim["run_id"]))
        return {"worked": True, "status": status, "error_code": recorded or code}


def run(root: Path) -> dict[str, Any]:
    """Take at most one claimed Evolve work item, then report what was recorded.

    The session and the API key are removed on every path out, including a
    crash inside the attempt: the VM is destroyed afterwards, but a credential
    that outlives its one use is still a credential someone can reach.
    """
    _require_linux()
    _require_unprivileged()
    _normalize_environment(root)
    control = read_control(root)
    try:
        spec = load_spec(root / CONFIG_NAME)
    except CodingError as exception:
        raise _refuse("invalid_config", exception.code) from None
    if spec.digest != control["config_sha256"]:
        raise _refuse("invalid_config",
                      "the stored configuration is not the one this VM was admitted for")
    work_root = _private_directory(root / WORK_ROOT_NAME)
    try:
        # One attempt per sandbox, and the reason this module never sweeps the
        # work root: a second invocation must refuse rather than start again
        # over the only complete record of what the first one did.
        _private_file(work_root / ATTEMPT_MARKER_NAME, (json.dumps({
            "schema_version": PAYLOAD_SCHEMA_VERSION,
            "project_id": control["project_id"],
            "worker_pid": os.getpid(),
            "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }) + "\n").encode("utf-8"))
    except FileExistsError:
        raise _refuse("attempt_already_started",
                      "this cloud VM has already spent its single attempt") from None
    # The one addition to this process's environment: where the operator's own
    # credential file is, never what is in it. The supervised stage children
    # receive the reference and nothing else of this process's environment.
    os.environ[GROQ_KEY_FILE_ENV] = str(root / MODEL_KEY_NAME)
    try:
        return _attempt(control, root, work_root)
    finally:
        for name in (CREDENTIALS_NAME, MODEL_KEY_NAME):
            with contextlib.suppress(OSError):
                os.unlink(root / name)


# -- private evidence export -------------------------------------------------


def _tar_cost(size: int) -> int:
    """Exactly what one member costs in a tar stream, header and padding."""
    return TAR_BLOCK_BYTES + ((size + TAR_BLOCK_BYTES - 1) // TAR_BLOCK_BYTES) * TAR_BLOCK_BYTES


def _members(work_root: Path) -> list[tuple[str, Path, int]]:
    """Every real evidence file, in one deterministic order, links excluded.

    A symlink is never followed and never recorded: the archive has to be
    exactly the bytes this account produced, and a link out of the work root is
    how a credential or an operator configuration would otherwise travel.
    """
    found: list[tuple[str, Path, int]] = []
    for directory, subdirectories, names in os.walk(work_root, followlinks=False):
        here = Path(directory)
        subdirectories[:] = sorted(
            name for name in subdirectories if not (here / name).is_symlink())
        for name in sorted(names):
            path = here / name
            if name in PRIVATE_NAMES:
                continue
            try:
                info = path.lstat()
            except OSError:
                raise _refuse("evidence_unavailable", "an evidence file is unreadable") from None
            if not stat.S_ISREG(info.st_mode):
                continue
            found.append((path.relative_to(work_root).as_posix(), path, info.st_size))
    return found


def _add_member(archive: tarfile.TarFile, name: str, payload: bytes) -> None:
    """One member with fixed metadata, so equal content archives identically."""
    info = tarfile.TarInfo(name)
    info.size = len(payload)
    info.mtime = 0
    info.mode = 0o600
    info.type = tarfile.REGTYPE
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    archive.addfile(info, io.BytesIO(payload))


def _pack(selected: list[tuple[str, Path, int]], manifest: bytes) -> bytes:
    """Pack eligible evidence; refuse changes instead of silently omitting bytes."""
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for name, path, size in selected:
                try:
                    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                    with os.fdopen(descriptor, "rb") as handle:
                        info = os.fstat(handle.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                            raise _refuse("evidence_unavailable", "an evidence file changed")
                        payload = handle.read(size + 1)
                        if len(payload) != size:
                            raise _refuse("evidence_unavailable", "an evidence file changed")
                except OSError:
                    raise _refuse("evidence_unavailable", "an evidence file is unreadable") from None
                _add_member(archive, f"{EVIDENCE_PREFIX}/{name}", payload)
            _add_member(archive, EXPORT_MANIFEST_NAME, manifest)
    return buffer.getvalue()


def _write_archive(root: Path, archive: Path) -> None:
    """Bound selection and record incompleteness; verify the final gzip size."""
    work_root = _private_directory(root / WORK_ROOT_NAME)
    budget = EVIDENCE_MAX_BYTES - TAR_TRAILER_BYTES - EXPORT_MANIFEST_RESERVE_BYTES
    selected: list[tuple[str, Path, int]] = []
    skipped = 0
    used = 0
    for name, path, size in _members(work_root):
        cost = _tar_cost(size)
        if used + cost > budget:
            skipped += 1
            continue
        selected.append((name, path, size))
        used += cost
    manifest = (canonical_json({
        "schema_version": PAYLOAD_SCHEMA_VERSION,
        "complete": skipped == 0,
        "files_exported": len(selected),
        "files_skipped": skipped,
        "bytes_exported": sum(size for _, _, size in selected),
        "chunk_bytes": EVIDENCE_CHUNK_BYTES,
        "max_bytes": EVIDENCE_MAX_BYTES,
    }) + "\n").encode("utf-8")
    payload = _pack(selected, manifest)
    if len(payload) > EVIDENCE_MAX_BYTES:
        raise _refuse("evidence_unavailable", "the encoded evidence archive exceeds its bound")
    _write_private(archive, payload)


def _archive_size(archive: Path) -> int:
    if archive.is_symlink():
        raise _refuse("evidence_unavailable", "the evidence archive is not a regular file")
    try:
        info = archive.lstat()
    except OSError:
        raise _refuse("evidence_unavailable", "no evidence archive has been exported") from None
    if not stat.S_ISREG(info.st_mode):
        raise _refuse("evidence_unavailable", "the evidence archive is not a regular file")
    if info.st_size > EVIDENCE_MAX_BYTES:
        raise _refuse("evidence_unavailable", "the evidence archive exceeds its bound")
    return info.st_size


def evidence_info(root: Path) -> dict[str, Any]:
    """Export the private evidence once, and name the bytes to be fetched.

    Built on first request and then immutable, so the digest a supervisor
    verifies describes the same archive every later chunk comes from. It works
    after a failed attempt, and after no attempt at all: a VM that is about to
    be destroyed is the last place this evidence exists.
    """
    archive = root / EVIDENCE_NAME
    if archive.is_symlink():
        raise _refuse("evidence_unavailable", "the evidence archive is not a regular file")
    if not archive.exists():
        _private_directory(root)
        _write_archive(root, archive)
    size = _archive_size(archive)
    digest = hashlib.sha256()
    descriptor = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as handle:
        for block in iter(lambda: handle.read(EVIDENCE_CHUNK_BYTES), b""):
            digest.update(block)
    try:
        with tarfile.open(archive, "r:gz") as bundle:
            member = bundle.getmember(EXPORT_MANIFEST_NAME)
            if not member.isfile() or member.size > 2048:
                raise ValueError()
            with bundle.extractfile(member) as handle:
                manifest = strict_json(handle.read(2049))
            if not isinstance(manifest, dict) or type(manifest.get("complete")) is not bool:
                raise ValueError()
    except (OSError, ValueError, KeyError, tarfile.TarError):
        raise _refuse("evidence_unavailable", "the evidence manifest is unusable") from None
    return {"size": size, "sha256": digest.hexdigest(), "chunk_bytes": EVIDENCE_CHUNK_BYTES,
            "complete": manifest["complete"]}


def evidence_chunk(root: Path, offset: object) -> bytes:
    """One chunk of the exported archive, at a whole-chunk boundary inside it."""
    archive = root / EVIDENCE_NAME
    size = _archive_size(archive)
    if type(offset) is not int or offset < 0 or offset % EVIDENCE_CHUNK_BYTES:
        raise _refuse("evidence_offset_invalid",
                      "an evidence offset must be a whole chunk boundary")
    if offset >= size and not (offset == 0 and size == 0):
        raise _refuse("evidence_offset_invalid", "the evidence offset is past the archive")
    descriptor = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as handle:
        handle.seek(offset)
        return handle.read(EVIDENCE_CHUNK_BYTES)


# -- the command line --------------------------------------------------------


def read_payload() -> bytes:
    """Read the bounded admission payload from stdin: never argv, never env."""
    data = sys.stdin.buffer.read(MAX_PAYLOAD_BYTES + 1)
    if len(data) > MAX_PAYLOAD_BYTES:
        raise _refuse("payload_too_large", "the admission payload exceeds its bound")
    return data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m oryveta_engine.cloud_worker", allow_abbrev=False,
        description="Trusted entrypoint for one disposable cloud Evolve attempt")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("receive", help="admit one bounded supervisor payload from stdin")
    commands.add_parser("run", help="take at most one claimed Evolve work item")
    commands.add_parser("evidence-info", help="size and digest of the bounded private archive")
    chunk = commands.add_parser("evidence-chunk", help="one base64 chunk of that archive")
    chunk.add_argument("--offset", type=int, required=True,
                       help=f"whole-chunk byte offset, a multiple of {EVIDENCE_CHUNK_BYTES}")
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        if arguments.command == "evidence-chunk":
            # Raw bytes, base64 for transport: the supervisor stores an opaque
            # archive and never extracts it.
            sys.stdout.buffer.write(
                base64.b64encode(evidence_chunk(STATE_ROOT, arguments.offset)) + b"\n")
            sys.stdout.buffer.flush()
            return 0
        if arguments.command == "receive":
            result = receive(STATE_ROOT, read_payload())
        elif arguments.command == "run":
            result = run(STATE_ROOT)
        else:
            result = evidence_info(STATE_ROOT)
    except CloudWorkerRefused as refusal:
        # Fixed codes only, on stderr, so stdout stays exactly one JSON object.
        print(str(refusal), file=sys.stderr, flush=True)
        return 2
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
