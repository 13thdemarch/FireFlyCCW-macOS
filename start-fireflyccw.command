#!/bin/bash
# Primary FireFlyCCW desktop launcher for a macOS source checkout.
# POSIX twin of start-fireflyccw.cmd: it uses uv to provision Python 3.12 and
# the locked dependencies in .venv, then starts the Live2D pet and conversation
# window. Double-clicking this file opens Terminal.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

# Keep launcher output out of the checkout (and out of the .app bundle): a
# double-clicked source launch logs to the user's Logs folder, with TMPDIR as
# the fallback when HOME is missing or unwritable.
LOG_DIR="${HOME:-}/Library/Logs/FireFlyCCW"
if [ -z "${HOME:-}" ] || ! mkdir -p "$LOG_DIR" 2>/dev/null; then
    LOG_DIR="${TMPDIR:-/tmp}/fireflyccw"
    mkdir -p "$LOG_DIR"
fi
LOG="$LOG_DIR/launcher.log"
: >"$LOG"

log() { printf '%s\n' "$*" | tee -a "$LOG"; }
say() { printf '%s\n' "$*"; }

log "=== FireFlyCCW Desktop Launcher (macOS) ==="
log "Time: $(date)"
log "Directory: $ROOT"
log "macOS: $(sw_vers -productVersion 2>/dev/null || echo unknown) ($(uname -m))"

if [ ! -f "pyproject.toml" ]; then
    log "[FireFlyCCW] pyproject.toml was not found in the launcher directory."
    log "Please keep start-fireflyccw.command next to the repository files."
    exit 1
fi
if [ ! -f "uv.lock" ]; then
    log "[FireFlyCCW] uv.lock was not found in the launcher directory."
    log "Please keep start-fireflyccw.command next to the repository files."
    exit 1
fi

find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return 0
    fi
    for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" "/opt/homebrew/bin/uv" "/usr/local/bin/uv"; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

say "[FireFlyCCW] [1/3] Checking uv..."
if ! UV="$(find_uv)"; then
    log "[FireFlyCCW] uv was not found in PATH or the usual install locations."
    log "Install uv (this launcher never runs installers for you), then reopen this file:"
    # Printed, never executed. Split so no tool mistakes this for a pipe-to-shell.
    say "    curl -LsSf https://astral.sh/uv/install.sh |" "sh"
    log "See https://docs.astral.sh/uv/getting-started/installation/ for alternatives."
    exit 1
fi

log "Using uv: $UV"
"$UV" --version >>"$LOG" 2>&1 || true

say "[FireFlyCCW] [2/3] Syncing Python 3.12 and locked dependencies (first launch may take a few minutes)..."
log "[FireFlyCCW] Running uv sync --locked --inexact --extra macos --python 3.12"
if ! UV_PYTHON_DOWNLOADS="${UV_PYTHON_DOWNLOADS:-automatic}" "$UV" sync --locked --inexact --extra macos --python 3.12 >>"$LOG" 2>&1; then
    log "[FireFlyCCW] Failed to sync Python 3.12 or the locked dependencies."
    log "Check the network connection, or set HTTPS_PROXY / UV_DEFAULT_INDEX."
    say "[FireFlyCCW] Launch failed. Full log: $LOG"
    exit 1
fi

say "[FireFlyCCW] [3/3] Starting fireflyccw desktop..."
log "[FireFlyCCW] Running uv run --locked --no-sync fireflyccw desktop"
if ! "$UV" run --locked --no-sync fireflyccw desktop "$@" >>"$LOG" 2>&1; then
    log "[FireFlyCCW] fireflyccw desktop exited with an error."
    say "[FireFlyCCW] Launch failed. Full log: $LOG"
    exit 1
fi
