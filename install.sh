#!/usr/bin/env bash
set -euo pipefail

REPO="${AGY_OMO_REPO:-islee23520/agy-omo-plugins}"
BRANCH="${AGY_OMO_BRANCH:-main}"
INSTALL_DIR="${AGY_OMO_DIR:-$HOME/.agy-omo}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
GIT_ASKPASS_SCRIPT=""

cleanup() {
  if [ -n "$GIT_ASKPASS_SCRIPT" ]; then
    rm -f "$GIT_ASKPASS_SCRIPT"
  fi
}
trap cleanup EXIT

export PATH="$HOME/.bun/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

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

has_omo_ai() {
  local root="${OMO_AI_ROOT:-$HOME/.bun/install/global/node_modules/omo-ai}"
  [ -f "$root/package.json" ] && [ -d "$root/plugin/skills" ]
}

check_prereqs_readonly() {
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/install.py" ]; then
    python3 "$SCRIPT_DIR/install.py" --check
    return $?
  fi
  if [ -f "$INSTALL_DIR/install.py" ]; then
    python3 "$INSTALL_DIR/install.py" --check
    return $?
  fi
  python3 - << 'PY'
import json, os, shutil, sys
home = os.path.expanduser("~")
root = os.environ.get("OMO_AI_ROOT", "").strip() or os.path.join(home, ".bun", "install", "global", "node_modules", "omo-ai")
ver = None
try:
    with open(os.path.join(root, "package.json"), encoding="utf-8") as f:
        v = json.load(f).get("version")
        if isinstance(v, str) and v.strip():
            ver = v.strip()
except (OSError, json.JSONDecodeError):
    ver = None
ok = bool(ver and os.path.isdir(os.path.join(root, "plugin", "skills")))
print(json.dumps({
    "omo_ai_installed": ok, "omo_ai_version": ver, "omo_ai_root": root,
    "bun": shutil.which("bun"), "agy": shutil.which("agy"),
    "codex": bool(shutil.which("codex")), "claude": bool(shutil.which("claude")), "hc": bool(shutil.which("hc")),
}, indent=2, ensure_ascii=False))
sys.exit(0 if ok else 2)
PY
}

ensure_bun() {
  if command -v bun >/dev/null 2>&1; then
    return 0
  fi
  log "Bun not found; installing Bun..."
  curl -fsSL https://bun.sh/install | bash
  export PATH="$HOME/.bun/bin:$PATH"
}

ensure_omo_ai() {
  if has_omo_ai; then
    return 0
  fi
  local want_install="0"
  if has_arg "--install-omo" "$@" || has_arg "--upgrade-omo" "$@"; then
    want_install="1"
  fi
  if [ "$want_install" = "0" ] && [ -r /dev/tty ]; then
    printf '[agy-omo install] `omo.dev` (`omo-ai`) is required and not installed yet. Install now? [Y/n]: ' >/dev/tty
    local ans=""
    read -r ans </dev/tty || ans=""
    case "${ans:-y}" in
      [yY]|[yY][eE][sS]|"") want_install="1" ;;
    esac
  fi
  if [ "$want_install" = "1" ]; then
    ensure_bun
    log "Installing omo.dev (omo-ai) globally via bun..."
    bun add -g omo-ai@latest
    return 0
  fi
  log "ERROR: omo.dev (omo-ai) is required. Install it via: curl -fsSL https://omo.dev/install.sh | bash (or pass --install-omo)."
  exit 2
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
    check_prereqs_readonly
    return $?
  fi
  ensure_omo_ai "$@"
  sync_repo
  log "Installing plugins, hc templates, statusline, agy-omo CLI, and full-permissions..."
  python3 "$INSTALL_DIR/install.py" --with-hc-templates --with-statusline --install-cli --with-full-permissions "$@"
  log "Done! Ensure $HOME/.local/bin is in your PATH (reload shell rc), then run: agy-omo status  (or: agy-omo)"
}

main "$@"
