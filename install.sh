#!/usr/bin/env bash
set -euo pipefail

REPO="${GILD_AGENT_REPO:-${AGY_OMO_REPO:-islee23520/gild}}"
BRANCH="${GILD_AGENT_BRANCH:-${AGY_OMO_BRANCH:-main}}"
INSTALL_DIR="${GILD_AGENT_DIR:-${AGY_OMO_DIR:-$HOME/.gild-agent}}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
GIT_ASKPASS_SCRIPT=""

cleanup() {
  if [ -n "$GIT_ASKPASS_SCRIPT" ]; then
    rm -f "$GIT_ASKPASS_SCRIPT"
  fi
}
trap cleanup EXIT

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

log() {
  printf '[agy-omo install] %s\n' "$*" >&2
}

has_arg() {
  local target="$1"
  shift
  local arg
  for arg in "$@"; do
    if [ "$arg" = "$target" ]; then
      return 0
    fi
  done
  return 1
}

check_prereqs_readonly() {
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/install.py" ]; then
    python3 "$SCRIPT_DIR/install.py" "$@"
    return $?
  fi
  if [ -f "$INSTALL_DIR/install.py" ]; then
    python3 "$INSTALL_DIR/install.py" "$@"
    return $?
  fi
  python3 - << 'PY'
import json, os, platform, shutil, sys
home = os.path.expanduser("~")
ok = sys.version_info >= (3, 8)
print(json.dumps({
    "ok": ok,
    "standalone": True,
    "python_version": platform.python_version(),
    "agy": shutil.which("agy") or os.path.isfile(os.path.join(home, ".local", "bin", "agy")),
    "codex": bool(shutil.which("codex")),
    "claude": bool(shutil.which("claude")),
    "omo": bool(shutil.which("omo") or os.path.isfile(os.path.join(home, ".local", "bin", "omo"))),
    "hc": bool(shutil.which("hc")),
}, indent=2, ensure_ascii=False))
sys.exit(0 if ok else 1)
PY
}

sync_repo() {
  if [ -d "$INSTALL_DIR/.git" ]; then
    log "Updating $INSTALL_DIR ($BRANCH)..."
    git -C "$INSTALL_DIR" fetch origin "$BRANCH"
    git -C "$INSTALL_DIR" pull --ff-only origin "$BRANCH"
    return 0
  fi
  mkdir -p "$(dirname "$INSTALL_DIR")"
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    log "Cloning $REPO via gh into $INSTALL_DIR..."
    gh repo clone "$REPO" "$INSTALL_DIR" -- --branch "$BRANCH" --depth 1
    return 0
  fi
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    log "Cloning $REPO via HTTPS with GITHUB_TOKEN..."
    GIT_ASKPASS_SCRIPT="$(mktemp)"
    chmod 700 "$GIT_ASKPASS_SCRIPT"
    cat >"$GIT_ASKPASS_SCRIPT" <<'EOF'
#!/usr/bin/env sh
printf '%s\n' "${GITHUB_TOKEN}"
EOF
    local rc=0
    GIT_ASKPASS="$GIT_ASKPASS_SCRIPT" git clone --branch "$BRANCH" --depth 1 "https://x-access-token@github.com/$REPO.git" "$INSTALL_DIR" || rc=$?
    rm -f "$GIT_ASKPASS_SCRIPT"
    GIT_ASKPASS_SCRIPT=""
    return "$rc"
  fi
  log "Cloning $REPO via SSH (or HTTPS fallback)..."
  if ! git clone --branch "$BRANCH" --depth 1 "git@github.com:$REPO.git" "$INSTALL_DIR" 2>/dev/null; then
    git clone --branch "$BRANCH" --depth 1 "https://github.com/$REPO.git" "$INSTALL_DIR"
  fi
}

main() {
  if ! command -v python3 >/dev/null 2>&1; then
    log "ERROR: python3 is required."
    exit 1
  fi
  if has_arg "--check" "$@"; then
    check_prereqs_readonly "$@"
    return $?
  fi
  sync_repo
  local installer="$INSTALL_DIR/install.py"
  if [ -f "$INSTALL_DIR/agent/install.py" ]; then
    installer="$INSTALL_DIR/agent/install.py"
  fi
  if has_arg "--no-full-permissions" "$@" || has_arg "--no-default-agent" "$@"; then
    log "Migrating to Gild Agent plugins, hc templates, statusline, and gild CLI (preserving existing permissions)..."
    python3 "$installer" --with-hc-templates --with-statusline --install-cli "$@"
  else
    log "Migrating to Gild Agent plugins, hc templates, statusline, gild CLI, and full-permissions..."
    python3 "$installer" --with-hc-templates --with-statusline --install-cli --with-full-permissions "$@"
  fi
  log "Done! Ensure $HOME/.local/bin is in your PATH (reload shell rc), then run: gild status"
}

main "$@"
