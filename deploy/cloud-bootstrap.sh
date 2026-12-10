#!/usr/bin/env bash
# Provision one disposable Linux x86_64 cloud VM for a single Oryveta Evolve
# attempt. The supervisor runs this AFTER it has fetched the exact trusted
# Oryveta commit into /opt/oryveta, so this script installs software and
# identities only: it fetches no source, takes no arguments, reads no stdin and
# never sees a credential. Every secret arrives later, over stdin, on the
# `oryveta_engine.cloud_worker receive` call.
#
# What it guarantees, or fails closed without starting anything:
#   * Linux on x86_64, because the reviewed runner image is linux/amd64 and a
#     foreign architecture would silently emulate the operator's checks.
#   * A real Docker daemon that identifies itself as linux/amd64. The daemon is
#     taken as it ships: no insecure registry, no TCP socket, no relaxed
#     iptables and no privileged bypass is configured here or anywhere else.
#   * A dedicated unprivileged `oryveta` account in the `docker` group, whose
#     home and only writable tree is /var/lib/oryveta (0700).
#   * A root-owned virtualenv at /opt/oryveta/venv holding the installed
#     engine, so the account that runs untrusted candidates cannot rewrite the
#     code that supervises them.
#
# Idempotent: re-running it on an already provisioned VM re-proves the same
# facts and changes nothing else.
set -euo pipefail
umask 022

PACKAGE_ROOT=/opt/oryveta
VENV="$PACKAGE_ROOT/venv"
STATE=/var/lib/oryveta
WORKER=oryveta
REQUIRED_PLATFORM=linux/amd64
DOCKER_WAIT_SECONDS=90
DOCKER_POLL_SECONDS=3

fail() {
  # A fixed reason code only: this output is read by a supervisor, and an
  # upstream message could carry a host path or an environment value.
  printf 'cloud_bootstrap_failed: %s\n' "$1" >&2
  exit 1
}

# -- the machine ------------------------------------------------------------

if [ "$#" -ne 0 ]; then fail unexpected_argument; fi
if [ "$(uname -s)" != Linux ]; then fail linux_required; fi
if [ "$(uname -m)" != x86_64 ]; then fail amd64_required; fi

# Provisioning needs root. sudo is accepted non-interactively so the supervisor
# can run this as an ordinary account, and is used for provisioning only: the
# worker itself is never invoked through it.
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  if ! command -v sudo >/dev/null 2>&1; then fail root_required; fi
  if ! sudo -n true >/dev/null 2>&1; then fail root_required; fi
  SUDO="sudo -n"
fi

# -- the trusted source ------------------------------------------------------

if [ -L "$PACKAGE_ROOT" ]; then fail trusted_source_invalid; fi
if [ ! -f "$PACKAGE_ROOT/pyproject.toml" ]; then fail trusted_source_missing; fi
if [ ! -d "$PACKAGE_ROOT/engine/oryveta_engine" ]; then fail trusted_source_missing; fi

# -- software --------------------------------------------------------------

missing=""
if ! command -v docker >/dev/null 2>&1; then missing="$missing docker.io"; fi
if ! command -v git >/dev/null 2>&1; then missing="$missing git"; fi
if ! command -v runuser >/dev/null 2>&1; then missing="$missing util-linux"; fi
if ! python3 -c 'import ensurepip, venv' >/dev/null 2>&1; then missing="$missing python3-venv"; fi

if [ -n "$missing" ]; then
  if ! command -v apt-get >/dev/null 2>&1; then fail package_manager_unavailable; fi
  # shellcheck disable=SC2086
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get update -qq
  # shellcheck disable=SC2086
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends $missing
fi

if ! command -v docker >/dev/null 2>&1; then fail docker_cli_missing; fi
if ! command -v runuser >/dev/null 2>&1; then fail runuser_missing; fi
if ! python3 -c 'import ensurepip, venv' >/dev/null 2>&1; then fail python_venv_missing; fi

# -- a real Docker daemon ---------------------------------------------------

observed="$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}' 2>/dev/null || true)"
if [ -z "$observed" ]; then
  # Start it the way the distribution ships it. Nothing here passes a daemon
  # flag, so no isolation or network default can be weakened from this script.
  if command -v systemctl >/dev/null 2>&1; then
    $SUDO systemctl start docker >/dev/null 2>&1 || true
  fi
  if command -v service >/dev/null 2>&1; then
    $SUDO service docker start >/dev/null 2>&1 || true
  fi
  if command -v dockerd >/dev/null 2>&1; then
    $SUDO sh -c 'nohup dockerd >/var/log/oryveta-dockerd.log 2>&1 &' || true
  fi
  waited=0
  while [ "$waited" -lt "$DOCKER_WAIT_SECONDS" ]; do
    observed="$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}' 2>/dev/null || true)"
    if [ -n "$observed" ]; then break; fi
    sleep "$DOCKER_POLL_SECONDS"
    waited=$((waited + DOCKER_POLL_SECONDS))
  done
fi
# An absent, emulated or non-Linux daemon is refused here rather than at the
# first container: the operator's checks only mean what they claim on the
# architecture the reviewed image was built for.
if [ "$observed" != "$REQUIRED_PLATFORM" ]; then fail docker_daemon_unavailable; fi

# -- the dedicated worker account -------------------------------------------

if ! getent group docker >/dev/null 2>&1; then fail docker_group_missing; fi
if ! id -u "$WORKER" >/dev/null 2>&1; then
  # No --create-home: the state directory is created below with the exact
  # ownership and mode this deployment requires, and useradd fails outright
  # when the directory it would create already exists.
  $SUDO useradd --system --no-create-home --home-dir "$STATE" \
    --shell /usr/sbin/nologin --comment "Oryveta cloud Evolve worker" "$WORKER"
fi
$SUDO usermod -aG docker "$WORKER"

# The worker's only writable tree, and its home: credentials, the reviewed
# configuration and the private evidence all live here and nowhere else.
$SUDO install -d -m 0700 -o "$WORKER" -g "$WORKER" "$STATE"
$SUDO install -d -m 0700 -o "$WORKER" -g "$WORKER" "$STATE/runs"

# -- the root-owned engine ---------------------------------------------------

if [ ! -x "$VENV/bin/python" ]; then
  $SUDO python3 -m venv "$VENV"
fi
$SUDO "$VENV/bin/python" -m pip install --quiet --no-input --disable-pip-version-check \
  --upgrade pip
$SUDO "$VENV/bin/python" -m pip install --quiet --no-input --disable-pip-version-check \
  "$PACKAGE_ROOT"
# Root owns the supervising code; the account that will run model output and
# untrusted candidates may read and execute it but never modify it.
$SUDO chown -R root:root "$PACKAGE_ROOT"
$SUDO chmod -R go-w "$PACKAGE_ROOT"
$SUDO chmod 0755 "$PACKAGE_ROOT" "$VENV"

# -- prove the entrypoint as the account that will use it --------------------

if ! $SUDO runuser -u "$WORKER" -- "$VENV/bin/python" -c \
    'import oryveta_engine.cloud_worker' >/dev/null 2>&1; then
  fail worker_entrypoint_unavailable
fi

version="$("$VENV/bin/python" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
printf '{"bootstrap":"ready","docker":"%s","worker":"%s","state":"%s","python":"%s"}\n' \
  "$observed" "$WORKER" "$STATE" "$version"
