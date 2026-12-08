#!/bin/bash
# Shared macOS runtime launcher for the FireFlyCCW .app bundle.
#
# Mirrors packaging/windows/runtime-launcher.cmd: uses the bundled uv and the
# bundled standalone Python 3.12 (both under Contents/Resources/runtime), then
# creates a private virtualenv on first launch and installs the locked
# dependencies plus the application wheel from Contents/Resources.
#
# Everything is appended to ~/.fireflycw/logs/launcher.log so a Finder launch
# that fails leaves a diagnosable trace.
set -euo pipefail

SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
RESOURCES="$(cd "$SELF_DIR/../Resources" 2>/dev/null && pwd)" || RESOURCES="$SELF_DIR/../Resources"
RUNTIME="$RESOURCES/runtime"
UV="$RUNTIME/uv"
PY="$RUNTIME/python/bin/python3.12"

DATA_ROOT="${FIREFLY_DATA_DIR:-${HOME:-${TMPDIR:-/tmp}}}"
LOG_DIR="$DATA_ROOT/.fireflycw/logs"
if ! mkdir -p "$LOG_DIR" 2>/dev/null; then
    # A Finder launch has no terminal: never die before a log exists.
    LOG_DIR="${TMPDIR:-/tmp}/fireflyccw-logs"
    if ! mkdir -p "$LOG_DIR" 2>/dev/null; then
        printf '[FireFlyCCW] Could not create a log directory under %s or %s.\n' \
            "$DATA_ROOT/.fireflycw/logs" "${TMPDIR:-/tmp}/fireflyccw-logs" >&2
        exit 1
    fi
fi
LOG="$LOG_DIR/launcher.log"
exec >>"$LOG" 2>&1

log() { printf '%s\n' "$*"; }
fail() {
    log "[FireFlyCCW] $*"
    log "[FireFlyCCW] Launcher log: $LOG"
    exit 1
}

log "=== FireFlyCCW macOS Runtime Launcher ==="
date
log "Bundle: $SELF_DIR"

[ -x "$UV" ] || fail "The bundled runtime is incomplete: $UV is missing or not executable. Reinstall FireFlyCCW."
[ -x "$PY" ] || fail "The bundled runtime is incomplete: Python 3.12 is missing at $PY. Reinstall FireFlyCCW."
[ -f "$RESOURCES/requirements.lock.txt" ] || fail "The bundled runtime is incomplete: requirements.lock.txt is missing. Reinstall FireFlyCCW."
compgen -G "$RESOURCES/wheel/fireflyccw-*.whl" >/dev/null || fail "The bundled runtime is incomplete: the FireFlyCCW wheel is missing. Reinstall FireFlyCCW."

# Refuse to run on anything but the Python 3.12 this bundle was built for.
if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)'; then
    fail "The bundled Python is $( "$PY" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' ), but FireFlyCCW requires Python 3.12. Reinstall FireFlyCCW."
fi

VENV="$DATA_ROOT/.fireflycw/venv"
VENV_PYTHON="$VENV/bin/python"
VENV_STAMP="$VENV/.fireflyccw-env-stamp"
STAMP_FILE="$RESOURCES/package-stamp.txt"
WHEEL="$(compgen -G "$RESOURCES/wheel/fireflyccw-*.whl" | head -n 1)"

NEED_SETUP=0
if [ ! -x "$VENV_PYTHON" ]; then
    NEED_SETUP=1
elif ! "$VENV_PYTHON" -c "import fireflyccw" >/dev/null 2>&1; then
    NEED_SETUP=1
elif [ -f "$STAMP_FILE" ] && ! cmp -s "$STAMP_FILE" "$VENV_STAMP"; then
    # A new bundle was installed over an older one; refresh the environment.
    NEED_SETUP=1
fi

if [ "$NEED_SETUP" = 1 ]; then
    log "[FireFlyCCW] Preparing the private environment at $VENV"
    if [ -e "$VENV" ]; then
        log "[FireFlyCCW] Existing environment is broken, incomplete or stale; recreating it."
        rm -rf "$VENV"
    fi
    "$UV" venv --python "$PY" --no-python-downloads "$VENV" || fail "Could not create the virtual environment."
    "$UV" pip install --python "$VENV_PYTHON" --no-cache-dir -r "$RESOURCES/requirements.lock.txt" \
        || fail "Could not install the locked dependencies (check the network, or set UV_DEFAULT_INDEX / HTTPS_PROXY)."
    "$UV" pip install --python "$VENV_PYTHON" --no-deps --force-reinstall "$WHEEL" \
        || fail "Could not install the FireFlyCCW wheel."
    if [ -f "$STAMP_FILE" ]; then
        cp "$STAMP_FILE" "$VENV_STAMP"
    fi
    log "[FireFlyCCW] Environment ready."
fi

log "[FireFlyCCW] Starting fireflyccw desktop"
exec "$VENV_PYTHON" -m fireflyccw.cli desktop "$@"
