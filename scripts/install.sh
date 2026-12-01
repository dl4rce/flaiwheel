#!/bin/bash
# Flaiwheel – Self-improving knowledge base for AI coding agents
# Copyright (c) 2026 4rce.com Digital Technologies GmbH. All rights reserved.
# BSL 1.1. See LICENSE. Commercial licensing: info@4rce.com
#
# One-command installer: sets up Flaiwheel for any project.
# Usage: bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)
set -euo pipefail

# ── Sudo guard (MUST be first — before re-exec, before everything) ──────────
# 'sudo curl|bash' causes curl: (23) pipe write failure AND stores gh auth
# credentials under /root instead of the real user's home.
# Check both SUDO_USER (set by sudo) and id -u so we catch it even when the
# re-exec child process no longer has SUDO_USER in its environment.
if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ]; then
    echo ""
    echo -e "\033[1;33m╔══════════════════════════════════════════════════════════╗\033[0m"
    echo -e "\033[1;33m║  ⚠️  Do NOT run this installer with sudo                 ║\033[0m"
    echo -e "\033[1;33m╚══════════════════════════════════════════════════════════╝\033[0m"
    echo ""
    echo -e "  \033[1mRemove 'sudo' from the front of the command.\033[0m"
    echo -e "  The installer uses sudo internally only where needed."
    echo ""
    echo -e "  Run this instead:"
    echo ""
    echo -e "  \033[0;32mbash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)\033[0m"
    echo ""
    exit 1
fi

# ── Version (keep in sync with src/flaiwheel/__init__.py) ───────────────────
_FW_VERSION="3.19.0"
# raw.githubusercontent.com can serve a stale `install.sh` on branch `main` while
# other files (e.g. pyproject.toml) update sooner. Resolve the canonical release
# version from main so Docker rebuild / "already running" checks match PyPI + tags.
_FW_VERSION_REMOTE="$(
    curl -sf --max-time 8 "https://raw.githubusercontent.com/dl4rce/flaiwheel/main/pyproject.toml" 2>/dev/null \
        | sed -n 's/^version[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' | head -1
)" || true
if [[ "${_FW_VERSION_REMOTE}" =~ ^[0-9]+\.[0-9]+\.[0-9]+ ]]; then
    _FW_VERSION="${_FW_VERSION_REMOTE}"
fi

# ── Detect curl | bash (stdin is a pipe, not a terminal) ────────────────────
# curl | bash connects stdin to the pipe — interactive read prompts break.
# Re-exec from a temp file so stdin is the terminal again.
# IMPORTANT: re-exec from THIS script's own path (already on disk or $0),
# never re-download — that would fetch a potentially stale CDN-cached version.
if [ ! -t 0 ]; then
    # Clean up any stale temp files from previous crashed runs before creating a new one
    rm -f /tmp/flaiwheel-install-*.sh 2>/dev/null || true
    # Include PID in name to avoid collisions when multiple installs run concurrently
    _TMP_SCRIPT=$(mktemp "/tmp/flaiwheel-install-$$-XXXXXX.sh")
    # If we were piped in, $0 is "bash" — read ourselves from stdin via /proc or re-download pinned tag
    if [ -f "$0" ] && [ "$0" != "bash" ] && [ "$0" != "/bin/bash" ]; then
        # Running as a file (e.g. bash /tmp/fw-install.sh) — just re-exec with stdin from /dev/tty
        exec bash "$0" "$@" </dev/tty
    else
        # Truly piped via curl | bash — re-download from main (always latest; tag can be CDN-cached)
        _PINNED_URL="https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh"
        # Try /tmp first; fall back to $HOME on WSL2 where /tmp writes may fail
        for _TMP_DIR in /tmp "$HOME" "${TMPDIR:-/tmp}"; do
            _TMP_SCRIPT=$(mktemp "${_TMP_DIR}/flaiwheel-install-$$-XXXXXX.sh" 2>/dev/null) && break || true
        done
        if curl -sSL "$_PINNED_URL" -o "$_TMP_SCRIPT" 2>/dev/null && [ -s "$_TMP_SCRIPT" ]; then
            chmod +x "$_TMP_SCRIPT"
            # Remove the temp file after exec loads it into memory — the running process
            # holds an open fd so it continues fine; this prevents stale-file buildup.
            { sleep 1 && rm -f "$_TMP_SCRIPT" 2>/dev/null; } &
            exec bash "$_TMP_SCRIPT" "$@" </dev/tty
        else
            rm -f "$_TMP_SCRIPT" 2>/dev/null || true
            echo "" >&2
            echo "  If you see 'curl: (23)' errors, use this form instead (recommended for WSL2):" >&2
            echo "" >&2
            echo "  bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)" >&2
            echo "" >&2
            exit 1
        fi
    fi
fi

# ── Colors ──────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

# Sequential numbering for the conditional "What to do next" lists. Entries
# appear only when the matching client was detected (Claude Desktop, Claude
# Code, VS Code), so hardcoded numbers skipped values: a run with just Cursor
# and Claude Code printed "1. ... 3. ... 5.". Call _step first, then read
# $_STEP. It must NOT be called as $( _step ) — command substitution runs in a
# subshell and the increment would be discarded.
_STEP=0
_step() { _STEP=$((_STEP + 1)); }

info()  { echo -e "${BLUE}[flaiwheel]${NC} $1"; }
ok()    { echo -e "${GREEN}[✓]${NC} $1"; }
warn()  { echo -e "${YELLOW}[!]${NC} $1"; }

fail()  { echo -e "${RED}[✗]${NC} $1"; exit 1; }

# Knowledge hosting is independent of the public GitHub installer/image source.
# FLAIWHEEL_GIT_PROVIDER=auto|github|gitlab (default auto). Unknown hosts require
# an explicit provider, e.g. FLAIWHEEL_GIT_PROVIDER=gitlab for self-managed GitLab.
# FLAIWHEEL_GIT_HOST supplies the host for namespace/repo clone input.
# GitLab requires glab installed and authenticated with an API-capable token:
#   glab auth login --hostname gitlab.example
#   FLAIWHEEL_GIT_PROVIDER=gitlab bash scripts/install.sh
# Creation uses the source namespace (including subgroups), private visibility
# and a main default branch; the token must allow project creation and Git push.
# GitLab CLI is not auto-installed. Installer downloads still come from GitHub.
_parse_project_remote() {
    local parsed
    parsed=$(python3 - "$1" <<'REMOTE_PY'
import re, sys
from urllib.parse import urlsplit
value = sys.argv[1]
if "://" in value:
    url = urlsplit(value)
    if url.scheme not in ("https", "ssh") or url.password or (url.scheme == "https" and url.username):
        sys.exit("Use a credential-free HTTPS or SSH remote")
    host = url.hostname if url.scheme == "ssh" else url.netloc
    path = url.path.lstrip("/")
else:
    match = re.fullmatch(r"(?:[^@/]+@)?([^/:]+):(.+)", value)
    if not match:
        sys.exit("Use a full HTTPS or SSH remote")
    host, path = match.groups()
path = path.removesuffix(".git").rstrip("/")
parts = path.split("/")
if not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", host) or len(parts) < 2 or any(
    not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) or part in (".", "..") for part in parts
):
    sys.exit("Invalid repository host or namespace/path")
print(host.lower(), "/".join(parts[:-1]), parts[-1], sep="\n")
REMOTE_PY
    ) || fail "Invalid repository remote: use a credential-free HTTPS or SSH URL."
    GIT_HOST=$(printf '%s\n' "$parsed" | sed -n '1p')
    OWNER=$(printf '%s\n' "$parsed" | sed -n '2p')
    REPO_NAME=$(printf '%s\n' "$parsed" | sed -n '3p')
    GIT_PROVIDER="${FLAIWHEEL_GIT_PROVIDER:-auto}"
    case "$GIT_PROVIDER" in
        auto)
            case "$GIT_HOST" in
                github.com) GIT_PROVIDER=github ;;
                gitlab.com) GIT_PROVIDER=gitlab ;;
                *) fail "Unknown Git host. Set FLAIWHEEL_GIT_PROVIDER=github or gitlab explicitly." ;;
            esac ;;
        github|gitlab) ;;
        *) fail "FLAIWHEEL_GIT_PROVIDER must be auto, github or gitlab." ;;
    esac
    case "$GIT_HOST:$GIT_PROVIDER" in
        github.com:gitlab|gitlab.com:github) fail "Provider does not match the repository host." ;;
    esac
    GIT_BASE_URL="https://${GIT_HOST}"
    GIT_USERNAME=oauth2
    [ "$GIT_PROVIDER" != github ] || GIT_USERNAME=x-access-token
}

_ensure_provider_auth() {
    if [ "$GIT_PROVIDER" = github ]; then
        _ensure_github_auth
        GIT_TOKEN=$(gh auth token --hostname "$GIT_HOST" 2>/dev/null || true)
    else
        command -v glab &>/dev/null || fail "Install GitLab CLI (glab), then run: glab auth login --hostname ${GIT_HOST} (without sudo)."
        glab auth status --hostname "$GIT_HOST" &>/dev/null || fail "Run: glab auth login --hostname ${GIT_HOST} (without sudo)."
        # glab has no `auth token` command. Match its documented environment
        # token precedence, otherwise read the selected host's stored token.
        GIT_TOKEN="${GITLAB_TOKEN:-${GITLAB_ACCESS_TOKEN:-${OAUTH_TOKEN:-}}}"
        if [ -z "$GIT_TOKEN" ]; then
            GIT_TOKEN=$(glab config get token --host "$GIT_HOST" 2>/dev/null || true)
        fi
    fi
    [ -n "$GIT_TOKEN" ] || fail "Could not retrieve ${GIT_PROVIDER} token for ${GIT_HOST}."
}

# Keep credentials out of argv and clone remotes. Restrict the header to one
# repository and refuse redirects so an authenticated request cannot migrate.
_provider_git() {
    local auth repo_url
    if [ "${1:-}" = clone ]; then
        repo_url="$2"
    else
        repo_url=$(git remote get-url origin) || return 1
    fi
    case "$repo_url" in
        "${GIT_BASE_URL}/"*) ;;
        *) fail "Repository URL does not match the authenticated provider host." ;;
    esac
    auth=$(printf '%s' "${GIT_USERNAME}:${GIT_TOKEN}" | base64 | tr -d '\r\n')
    GIT_CONFIG_COUNT=3 \
    GIT_CONFIG_KEY_0="http.${repo_url}.extraHeader" \
    GIT_CONFIG_VALUE_0="Authorization: Basic ${auth}" \
    GIT_CONFIG_KEY_1=http.followRedirects GIT_CONFIG_VALUE_1=false \
    GIT_CONFIG_KEY_2=credential.helper GIT_CONFIG_VALUE_2= \
        git "$@"
}

_repo_exists() {
    if [ "$GIT_PROVIDER" = github ]; then
        gh repo view "${GIT_HOST}/${OWNER}/${KNOWLEDGE_REPO}"
    else
        local encoded
        encoded=$(python3 -c 'import sys; from urllib.parse import quote; print(quote(sys.argv[1], safe=""))' "${OWNER}/${KNOWLEDGE_REPO}")
        glab api --hostname "$GIT_HOST" "projects/${encoded}"
    fi
}

_create_knowledge_repo() {
    if [ "$GIT_PROVIDER" = github ]; then
        gh repo create "${GIT_HOST}/${OWNER}/${KNOWLEDGE_REPO}" --private --description "Knowledge base for ${PROJECT} (managed by Flaiwheel)"
    else
        local encoded namespace_id username user_json group_json
        user_json=$(glab api --hostname "$GIT_HOST" user) || return 1
        username=$(printf '%s' "$user_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["username"])') || return 1
        if [ "$OWNER" = "$username" ]; then
            namespace_id=""
        else
            encoded=$(python3 -c 'import sys; from urllib.parse import quote; print(quote(sys.argv[1], safe=""))' "$OWNER")
            group_json=$(glab api --hostname "$GIT_HOST" "groups/${encoded}") || return 1
            namespace_id=$(printf '%s' "$group_json" | python3 -c 'import json,sys; value=json.load(sys.stdin)["id"]; assert isinstance(value, int) and value > 0; print(value)') || return 1
            [ -n "$namespace_id" ] || return 1
        fi
        local args=()
        [ -z "$namespace_id" ] || args=(-f "namespace_id=${namespace_id}")
        glab api --hostname "$GIT_HOST" --method POST projects \
            -f "name=${KNOWLEDGE_REPO}" -f "path=${KNOWLEDGE_REPO}" \
            -f visibility=private \
            -f "description=Knowledge base for ${PROJECT} (managed by Flaiwheel)" "${args[@]}"
    fi
}

# Empty remotes inherit the host/user default branch, not necessarily main.
# Runtime registration always uses main, so establish it before the first commit.
_initialize_knowledge_repo() {
    git checkout -B main || return 1
    git add README.md FLAIWHEEL_TOOLS.md architecture/ api/ bugfix-log/ best-practices/ setup/ changelog/ tests/ || return 1
    git commit -m "init: knowledge base structure (created by Flaiwheel installer)" || return 1
    _provider_git push --set-upstream origin main
}

# ── Cold-Start functions (defined early — called from all paths) ──────────

_do_coldstart_analysis() {
    local _SRC_PATH="$1"
    local _CACHE_FILE="$2"
    info "Running cold-start analysis inside container (this may take 30-120s on first run) ..."
    local _REPORT
    _REPORT=$(docker exec "${CONTAINER_NAME}" python3 -c "
from pathlib import Path
from flaiwheel.config import Config
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
from flaiwheel.code_analyzer import CodebaseAnalyzer, format_codebase_report
cfg = Config.load()
ef = SentenceTransformerEmbeddingFunction(model_name=cfg.embedding_model)
a = CodebaseAnalyzer(embedding_fn=ef)
report = format_codebase_report(a.analyze('${_SRC_PATH}'))
Path('${_CACHE_FILE}').write_text(report, encoding='utf-8')
print(report)
" 2>/dev/null || true)

    if [ -n "$_REPORT" ]; then
        echo ""
        echo -e "${BOLD}── Cold-Start Report ────────────────────────────────${NC}"
        echo "$_REPORT"
        echo -e "${BOLD}─────────────────────────────────────────────────────${NC}"
        echo ""
        ok "analyze_codebase complete. Call analyze_codebase(\"${_SRC_PATH}\") anytime via MCP."
    else
        warn "Analysis failed. Run manually:"
        echo -e "  ${GREEN}analyze_codebase(\"${_SRC_PATH}\")${NC} via MCP"
    fi
}

_run_coldstart() {
    local _SRC_PATH="/src/${PROJECT}"
    local _CACHE_FILE="/data/coldstart-${PROJECT}.md"
    local _SOURCE_REPO_URL="${GIT_BASE_URL}/${OWNER}/${PROJECT}.git"

    local _SOURCE_AUTH
    _SOURCE_AUTH=$(printf '%s' "${GIT_USERNAME}:${GIT_TOKEN}" | base64 | tr -d '\r\n')

    local _SRC_EXISTS=false
    local _CACHE_EXISTS=false
    docker exec "${CONTAINER_NAME}" test -d "$_SRC_PATH" 2>/dev/null && _SRC_EXISTS=true
    docker exec "${CONTAINER_NAME}" test -f "$_CACHE_FILE" 2>/dev/null && _CACHE_EXISTS=true

    # Resolve the answer:
    #   y   → always run (explicit re-run request, ignore cache)
    #   n   → always skip (user said no)
    #   ""  → smart: cache→skip, src→run, nothing→ask
    local _ANSWER="${_COLDSTART_ANSWER:-}"

    if [[ "${_ANSWER,,}" == "n" ]]; then
        # User explicitly said no — skip entirely
        echo -e "  Skipped. To run later:"
        echo -e "    ${GREEN}docker exec ${CONTAINER_NAME} git clone --depth 1 ${_SOURCE_REPO_URL} ${_SRC_PATH}${NC}"
        echo -e "  Then: ${GREEN}analyze_codebase(\"${_SRC_PATH}\")${NC} via MCP"
        echo ""
        return
    fi

    if [[ "${_ANSWER,,}" != "y" ]]; then
        # Not asked upfront (fast-path) — always ask, phrasing depends on state
        echo ""
        if [ "$_CACHE_EXISTS" = true ]; then
            echo -e "  ${BOLD}Cold-Start Analysis${NC} — cached report found for ${GREEN}${PROJECT}${NC}"
            echo -e "  Call ${GREEN}analyze_codebase(\"${_SRC_PATH}\")${NC} via MCP for instant results."
            echo -e "  Re-run to refresh the report with the latest code."
            echo ""
            printf "  Re-run cold-start analysis? (y/N): "
        elif [ "$_SRC_EXISTS" = true ]; then
            echo -e "  ${BOLD}Cold-Start Analysis${NC} — source cloned, no report yet."
            echo ""
            printf "  Run cold-start analysis now? (y/N): "
        else
            echo -e "  ${BOLD}Cold-Start Analysis${NC} (optional, one-time source repo scan)"
            echo -e "  Clones source repo into container and runs ${GREEN}analyze_codebase()${NC}"
            echo -e "  Report cached for instant reads on every future agent session."
            echo ""
            printf "  Run cold-start source code analysis? (y/N): "
        fi
        read -r _ANSWER </dev/tty || _ANSWER="n"
        echo ""
        if [[ "${_ANSWER,,}" != "y" ]]; then
            if [ "$_CACHE_EXISTS" = true ]; then
                ok "Using cached report. Call ${GREEN}analyze_codebase(\"${_SRC_PATH}\")${NC} via MCP."
            else
                echo -e "  Skipped. To run later:"
                echo -e "    ${GREEN}docker exec ${CONTAINER_NAME} git clone --depth 1 ${_SOURCE_REPO_URL} ${_SRC_PATH}${NC}"
                echo -e "  Then: ${GREEN}analyze_codebase(\"${_SRC_PATH}\")${NC} via MCP"
            fi
            echo ""
            return
        fi
    fi

    # _ANSWER is y — run (re-)analysis regardless of cache
    info "Cloning ${OWNER}/${PROJECT} into container at ${_SRC_PATH} ..."
    docker exec "${CONTAINER_NAME}" rm -rf "$_SRC_PATH" 2>/dev/null || true
    if GIT_CONFIG_COUNT=3 \
        GIT_CONFIG_KEY_0="http.${_SOURCE_REPO_URL}.extraHeader" \
        GIT_CONFIG_VALUE_0="Authorization: Basic ${_SOURCE_AUTH}" \
        GIT_CONFIG_KEY_1=http.followRedirects GIT_CONFIG_VALUE_1=false \
        GIT_CONFIG_KEY_2=credential.helper GIT_CONFIG_VALUE_2= \
        docker exec -e GIT_CONFIG_COUNT \
            -e GIT_CONFIG_KEY_0 -e GIT_CONFIG_VALUE_0 \
            -e GIT_CONFIG_KEY_1 -e GIT_CONFIG_VALUE_1 \
            -e GIT_CONFIG_KEY_2 -e GIT_CONFIG_VALUE_2 "${CONTAINER_NAME}" \
        git clone --depth 1 "$_SOURCE_REPO_URL" "$_SRC_PATH" 2>/dev/null; then
        ok "Source repo cloned to ${_SRC_PATH} inside container"
        _do_coldstart_analysis "$_SRC_PATH" "$_CACHE_FILE"
    else
        warn "Could not clone ${OWNER}/${PROJECT}. Check repo visibility and provider authentication."
        echo -e "  Run manually later:"
        echo -e "    ${GREEN}docker exec ${CONTAINER_NAME} git clone --depth 1 ${_SOURCE_REPO_URL} ${_SRC_PATH}${NC}"
        echo -e "  Then: ${GREEN}analyze_codebase(\"${_SRC_PATH}\")${NC} via MCP"
    fi
    echo ""
}

# ── Parallel job helpers ─────────────────────────────
# Usage:
#   run_parallel job_name "commands..." &
#   _PIDS+=($!)  _PJOBS+=("job_name")
#   wait_all
_PIDS=()
_PJOBS=()

# Run a named block in a subshell; on failure print its log and exit 1
run_parallel() {
    local _name="$1"; shift
    local _log; _log=$(mktemp /tmp/fw-job-XXXXXX.log)
    (
        # Subshell inherits all exported vars; capture stdout+stderr to log
        exec > "$_log" 2>&1
        "$@"
    )
    local _rc=$?
    cat "$_log"          # merge output into main stream (already serialised per-job)
    rm -f "$_log"
    if [ $_rc -ne 0 ]; then
        echo -e "${RED}[✗]${NC} Parallel job '${_name}' failed (exit ${_rc})" >&2
        exit $_rc
    fi
}

wait_all() {
    local _failed=0
    for i in "${!_PIDS[@]}"; do
        if ! wait "${_PIDS[$i]}"; then
            echo -e "${RED}[✗]${NC} Job '${_PJOBS[$i]}' failed" >&2
            _failed=1
        fi
    done
    _PIDS=(); _PJOBS=()
    [ $_failed -eq 0 ] || exit 1
}

# ── Banner ──────────────────────────────────────────
echo ""
echo -e "${BOLD}╔══════════════════════════════════════════════╗${NC}"
echo -e "${BOLD}║         Flaiwheel Install / Update            ║${NC}"
echo -e "${BOLD}║   Flywheel with AI, for AI                   ║${NC}"
echo -e "${BOLD}╚══════════════════════════════════════════════╝${NC}"
echo ""

# ══════════════════════════════════════════════════════
#  WSL2 PRE-FLIGHT
#  Runs automatically when WSL2 is detected.
#  Handles everything Docker needs on WSL2 before the
#  main installer flow — no manual steps required.
# ══════════════════════════════════════════════════════

_IS_WSL=false
grep -qi microsoft /proc/version 2>/dev/null && _IS_WSL=true

if [ "$_IS_WSL" = true ]; then
    echo -e "${BOLD}╔══════════════════════════════════════════════╗${NC}"
    echo -e "${BOLD}║  WSL2 detected — running pre-flight setup    ║${NC}"
    echo -e "${BOLD}╚══════════════════════════════════════════════╝${NC}"
    echo ""

    if [ "$(id -u)" -eq 0 ]; then _SUDO=""; else _SUDO="sudo"; fi

    # 1. Switch iptables to legacy backend
    #    WSL2 kernel does not support nftables — Docker networking
    #    silently fails (DNAT errors) unless legacy backend is used.
    if command -v update-alternatives &>/dev/null; then
        if update-alternatives --query iptables 2>/dev/null | grep -q "Value: .*legacy" ||
           update-alternatives --query iptables 2>/dev/null | grep -q "best.*legacy"; then
            ok "iptables-legacy already active"
        else
            info "Switching iptables to legacy backend (required for Docker on WSL2)..."
            ${_SUDO} update-alternatives --set iptables  /usr/sbin/iptables-legacy  2>/dev/null && \
            ${_SUDO} update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy 2>/dev/null && \
            ok "iptables-legacy activated"
        fi
    fi

    # 2. Add current user to the docker group
    #    Without this, every docker command requires sudo.
    if groups "$(whoami)" 2>/dev/null | grep -q '\bdocker\b'; then
        ok "User '$(whoami)' already in docker group"
    else
        info "Adding '$(whoami)' to docker group..."
        ${_SUDO} groupadd docker 2>/dev/null || true
        ${_SUDO} usermod -aG docker "$(whoami)" && \
            ok "User added to docker group"
        warn "Docker group membership takes effect in new shells."
        warn "If docker commands fail with 'permission denied', run: newgrp docker"
    fi

    # 3. Start Docker daemon via service (not systemctl — no systemd on WSL2)
    if docker info &>/dev/null 2>&1; then
        ok "Docker daemon already running"
    else
        info "Starting Docker daemon (WSL2)..."
        ${_SUDO} service docker start 2>&1 | grep -Ev "^[[:space:]]*$" || true
        # Poll up to 30s
        _DOCKER_READY=false
        for _i in $(seq 1 15); do
            if docker info &>/dev/null 2>&1; then
                _DOCKER_READY=true; break
            fi
            # Try with sudo in case group membership not yet active
            if ${_SUDO} docker info &>/dev/null 2>&1; then
                _DOCKER_READY=true; break
            fi
            sleep 2
        done
        if [ "$_DOCKER_READY" = true ]; then
            ok "Docker daemon started"
        else
            echo ""
            echo -e "  ${RED}${BOLD}Docker daemon failed to start on WSL2.${NC}"
            echo ""
            echo -e "  Run these commands, then re-run the installer:"
            echo -e "  ${GREEN}sudo iptables -t nat -F && sudo iptables -t filter -F${NC}"
            echo -e "  ${GREEN}sudo service docker start${NC}"
            echo -e "  ${GREEN}bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)${NC}"
            echo ""
            exit 1
        fi
    fi

    # 4. Add Docker auto-start to ~/.bashrc (silent, idempotent)
    _BASHRC="${HOME}/.bashrc"
    _AUTOSTART_MARKER="# flaiwheel: auto-start docker on WSL2"
    if [ -f "$_BASHRC" ] && grep -q "$_AUTOSTART_MARKER" "$_BASHRC" 2>/dev/null; then
        ok "Docker auto-start already in ~/.bashrc"
    else
        {
            echo ""
            echo "$_AUTOSTART_MARKER"
            echo 'if grep -qi microsoft /proc/version 2>/dev/null; then'
            echo '  service docker status > /dev/null 2>&1 || sudo service docker start > /dev/null 2>&1'
            echo 'fi'
        } >> "$_BASHRC"
        ok "Docker auto-start added to ~/.bashrc (runs on every WSL2 login)"
    fi

    echo ""
    ok "WSL2 pre-flight complete"
    echo ""
fi

# ══════════════════════════════════════════════════════
#  PHASE 1: Prerequisites (fail fast)
# ══════════════════════════════════════════════════════

info "Checking prerequisites..."

# 0. python3 — required for JSON manipulation throughout the installer
if ! command -v python3 &>/dev/null; then
    warn "python3 not found. Attempting auto-install..."
    if [ "$(id -u)" -eq 0 ]; then _SUDO=""; else _SUDO="sudo"; fi
    if command -v apt-get &>/dev/null; then
        ${_SUDO} apt-get update -qq && ${_SUDO} apt-get install -y python3 && ok "python3 installed"
    elif command -v dnf &>/dev/null; then
        ${_SUDO} dnf install -y python3 && ok "python3 installed"
    elif command -v yum &>/dev/null; then
        ${_SUDO} yum install -y python3 && ok "python3 installed"
    elif command -v pacman &>/dev/null; then
        ${_SUDO} pacman -Sy --noconfirm python && ok "python3 installed"
    elif command -v brew &>/dev/null; then
        brew install python3 && ok "python3 installed"
    else
        echo ""
        echo -e "  ${RED}${BOLD}python3 is required but could not be auto-installed.${NC}"
        echo -e "  Install it manually (e.g. sudo apt-get install python3) then re-run."
        echo ""
        exit 1
    fi
    if ! command -v python3 &>/dev/null; then
        echo ""
        echo -e "  ${RED}${BOLD}python3 install failed.${NC}"
        echo -e "  Install it manually (e.g. sudo apt-get install python3) then re-run."
        echo ""
        exit 1
    fi
fi

_ensure_github_auth() {
# 1. gh CLI installed — auto-install if missing
if ! command -v gh &>/dev/null; then
    warn "GitHub CLI (gh) not found. Attempting auto-install..."

    _OS="$(uname -s)"
    _ARCH="$(uname -m)"
    _GH_INSTALLED=false

    if [ "$_OS" = "Darwin" ]; then
        # macOS — use Homebrew if available, otherwise install Homebrew first
        if command -v brew &>/dev/null; then
            info "Installing gh via Homebrew..."
            brew install gh && _GH_INSTALLED=true
        else
            info "Homebrew not found. Installing Homebrew first..."
            /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" && \
                eval "$(/opt/homebrew/bin/brew shellenv 2>/dev/null || /usr/local/bin/brew shellenv 2>/dev/null)" && \
                brew install gh && _GH_INSTALLED=true
        fi

    elif [ "$_OS" = "Linux" ]; then
        # Use sudo when not running as root (WSL, regular Linux users, etc.)
        if [ "$(id -u)" -eq 0 ]; then _SUDO=""; else _SUDO="sudo"; fi

        if command -v apt-get &>/dev/null; then
            # Debian / Ubuntu
            info "Installing gh via apt (Debian/Ubuntu)..."
            (type -p wget >/dev/null || (${_SUDO} apt-get update && ${_SUDO} apt-get install -y wget)) &&
                ${_SUDO} mkdir -p -m 755 /etc/apt/keyrings &&
                wget -qO- https://cli.github.com/packages/githubcli-archive-keyring.gpg \
                    | ${_SUDO} tee /etc/apt/keyrings/githubcli-archive-keyring.gpg >/dev/null &&
                ${_SUDO} chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg &&
                echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
                    | ${_SUDO} tee /etc/apt/sources.list.d/github-cli.list >/dev/null &&
                ${_SUDO} apt-get update &&
                ${_SUDO} apt-get install -y gh && _GH_INSTALLED=true

        elif command -v dnf &>/dev/null; then
            # Fedora / RHEL 8+
            info "Installing gh via dnf (Fedora/RHEL)..."
            ${_SUDO} dnf install -y 'dnf-command(config-manager)' &&
                ${_SUDO} dnf config-manager --add-repo https://cli.github.com/packages/rpm/gh-cli.repo &&
                ${_SUDO} dnf install -y gh && _GH_INSTALLED=true

        elif command -v yum &>/dev/null; then
            # CentOS / RHEL 7
            info "Installing gh via yum (CentOS/RHEL)..."
            ${_SUDO} yum install -y yum-utils &&
                ${_SUDO} yum-config-manager --add-repo https://cli.github.com/packages/rpm/gh-cli.repo &&
                ${_SUDO} yum install -y gh && _GH_INSTALLED=true

        elif command -v zypper &>/dev/null; then
            # openSUSE
            info "Installing gh via zypper (openSUSE)..."
            ${_SUDO} zypper addrepo https://cli.github.com/packages/rpm/gh-cli.repo &&
                ${_SUDO} zypper ref &&
                ${_SUDO} zypper install -y gh && _GH_INSTALLED=true

        elif command -v pacman &>/dev/null; then
            # Arch Linux
            info "Installing gh via pacman (Arch)..."
            ${_SUDO} pacman -Sy --noconfirm github-cli && _GH_INSTALLED=true

        else
            # Generic Linux fallback: download binary directly
            info "Trying generic binary install for Linux (${_ARCH})..."
            _GH_VERSION=$(curl -sf https://api.github.com/repos/cli/cli/releases/latest \
                | python3 -c "import sys,json; print(json.load(sys.stdin)['tag_name'].lstrip('v'))" 2>/dev/null || echo "")
            if [ -n "$_GH_VERSION" ]; then
                case "$_ARCH" in
                    x86_64)  _GH_ARCH="amd64" ;;
                    aarch64) _GH_ARCH="arm64" ;;
                    armv6*)  _GH_ARCH="armv6" ;;
                    *)       _GH_ARCH="amd64" ;;
                esac
                _GH_URL="https://github.com/cli/cli/releases/download/v${_GH_VERSION}/gh_${_GH_VERSION}_linux_${_GH_ARCH}.tar.gz"
                _GH_TMP=$(mktemp -d)
                curl -sSL "$_GH_URL" | tar -xz -C "$_GH_TMP" &&
                    ${_SUDO} install -m 755 "$_GH_TMP/gh_${_GH_VERSION}_linux_${_GH_ARCH}/bin/gh" /usr/local/bin/gh &&
                    rm -rf "$_GH_TMP" && _GH_INSTALLED=true
            fi
        fi
    fi

    if [ "$_GH_INSTALLED" = true ] && command -v gh &>/dev/null; then
        ok "GitHub CLI installed: $(gh --version | head -1)"
        # Freshly installed — gh is not yet authenticated. Guide the user explicitly
        # to run auth WITHOUT sudo (credentials must live in the current user's home).
        if ! gh auth status --hostname "$GIT_HOST" &>/dev/null; then
            echo ""
            echo -e "  ${YELLOW}${BOLD}┌─────────────────────────────────────────────────────────┐${NC}"
            echo -e "  ${YELLOW}${BOLD}│  ACTION REQUIRED — GitHub CLI authentication            │${NC}"
            echo -e "  ${YELLOW}${BOLD}└─────────────────────────────────────────────────────────┘${NC}"
            echo ""
            echo -e "  GitHub CLI was just installed. You need to authenticate ${BOLD}once${NC}:"
            echo ""
            echo -e "  ${GREEN}gh auth login${NC}"
            echo ""
            echo -e "  ${BOLD}⚠️  Do NOT use sudo${NC} — credentials are stored in your home"
            echo -e "  directory and must belong to your user, not root."
            echo ""
            echo -e "  After authenticating, re-run the Flaiwheel installer:"
            echo -e "  ${GREEN}bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)${NC}"
            echo ""
            exit 0
        fi
    else
        echo ""
        echo -e "  ${RED}${BOLD}Auto-install failed or unsupported on this platform.${NC}"
        echo -e "  Install GitHub CLI manually, then re-run this script:"
        echo ""
        echo -e "  ${BOLD}macOS:${NC}   brew install gh"
        echo -e "  ${BOLD}Ubuntu:${NC}  ${GREEN}https://github.com/cli/cli/blob/trunk/docs/install_linux.md${NC}"
        echo -e "  ${BOLD}Other:${NC}   ${GREEN}https://cli.github.com${NC}"
        echo ""
        exit 1
    fi
fi

# 2. gh authenticated — also catches the case where gh was already installed but auth
#    was done with sudo (credentials under /root/.config/gh, invisible to current user)
if ! gh auth status --hostname "$GIT_HOST" &>/dev/null; then
    echo ""
    echo -e "  ${RED}${BOLD}GitHub CLI is not authenticated for the current user.${NC}"
    echo ""
    echo -e "  Run (${BOLD}without sudo${NC}):"
    echo -e "  ${GREEN}gh auth login${NC}"
    echo ""
    echo -e "  ${BOLD}⚠️  If you previously ran 'sudo gh auth login'${NC}, that stored"
    echo -e "  credentials for root, not your user. Re-run without sudo."
    echo ""
    echo -e "  After authenticating, re-run the Flaiwheel installer."
    echo ""
    exit 1
fi

}

# 3. Inside a git repo — if not, offer to clone or cd into one
if ! git rev-parse --is-inside-work-tree &>/dev/null; then
    echo ""
    echo -e "  ${YELLOW}${BOLD}Not inside a git repository.${NC}"
    echo -e "  Flaiwheel needs to be run from your project root."
    echo ""
    echo -e "  Options:"
    echo -e "    ${BOLD}1)${NC} Enter the path to an existing local project"
    echo -e "    ${BOLD}2)${NC} Clone a GitHub or GitLab repo now"
    echo ""
    # Read from /dev/tty so interactive prompts work even when piped through curl | bash
    read -p "  Choose [1/2]: " -n 1 -r _REPO_CHOICE </dev/tty
    echo ""

    if [[ "$_REPO_CHOICE" == "2" ]]; then
        read -p "  Repository (namespace/repo or full URL): " _CLONE_URL </dev/tty
        if [[ "$_CLONE_URL" != *://* && "$_CLONE_URL" != *:* ]]; then
            _CLONE_HOST="${FLAIWHEEL_GIT_HOST:-}"
            if [ -z "$_CLONE_HOST" ]; then
                case "$_CLONE_URL" in
                    github.com/*|gitlab.com/*) _CLONE_HOST="${_CLONE_URL%%/*}" ;;
                    *) _CLONE_HOST=github.com ;;
                esac
                if [[ "$_CLONE_URL" != github.com/* && "$_CLONE_URL" != gitlab.com/* ]] && [ "${FLAIWHEEL_GIT_PROVIDER:-auto}" = gitlab ]; then
                    _CLONE_HOST=gitlab.com
                fi
            fi
            _CLONE_URL="https://${_CLONE_HOST}/${_CLONE_URL#${_CLONE_HOST}/}"
        fi
        _parse_project_remote "$_CLONE_URL"
        _ensure_provider_auth
        _CLONE_URL="${GIT_BASE_URL}/${OWNER}/${REPO_NAME}.git"
        _CLONE_DIR="$REPO_NAME"
        info "Cloning ${_CLONE_URL}..."
        if [ -d "$_CLONE_DIR" ]; then
            warn "Directory '${_CLONE_DIR}' already exists."
            echo ""
            echo -e "  ${BOLD}1)${NC} Use existing directory (skip clone)"
            echo -e "  ${BOLD}2)${NC} Delete and re-clone"
            echo ""
            read -p "  Choose [1/2]: " -n 1 -r _CLONE_CHOICE </dev/tty
            echo ""
            if [[ "$_CLONE_CHOICE" == "2" ]]; then
                rm -rf "$_CLONE_DIR"
                _provider_git clone "$_CLONE_URL" "$_CLONE_DIR" 2>/dev/null \
                    || fail "Clone failed. Check the repo name and your repository access."
                ok "Re-cloned: ${_CLONE_DIR}"
            else
                ok "Using existing directory: ${_CLONE_DIR}"
            fi
        else
            _provider_git clone "$_CLONE_URL" "$_CLONE_DIR" 2>/dev/null \
                || fail "Clone failed. Check the repo name and your repository access."
        fi
        cd "$_CLONE_DIR" || fail "Could not enter cloned directory."
        ok "Cloned and entered: $(pwd)"
    else
        read -p "  Path to your project directory: " _PROJECT_PATH </dev/tty
        _PROJECT_PATH="${_PROJECT_PATH/#\~/$HOME}"
        if [ ! -d "$_PROJECT_PATH" ]; then
            fail "Directory not found: ${_PROJECT_PATH}"
        fi
        cd "$_PROJECT_PATH" || fail "Could not cd into ${_PROJECT_PATH}"
        if ! git rev-parse --is-inside-work-tree &>/dev/null; then
            fail "Still not inside a git repo at: $(pwd)\nRun: git init && git remote add origin <your-repository-url>"
        fi
        ok "Using project at: $(pwd)"
    fi
fi

# 4. Has a remote
REMOTE_URL=$(git remote get-url origin 2>/dev/null || true)
if [ -z "$REMOTE_URL" ]; then
    fail "No git remote 'origin' found. Configure your GitHub or GitLab project remote first.\n  Run: git remote add origin https://github.com/YOUR_ORG/YOUR_REPO.git"
fi

_parse_project_remote "$REMOTE_URL"
_ensure_provider_auth

# 5. Docker installed and running — auto-install if missing
if ! command -v docker &>/dev/null; then
    warn "Docker not found. Attempting auto-install..."
    _OS="$(uname -s)"
    _DOCKER_INSTALLED=false

    if [ "$_OS" = "Darwin" ]; then
        # macOS — Docker Desktop via Homebrew Cask
        if command -v brew &>/dev/null; then
            info "Installing Docker Desktop via Homebrew..."
            brew install --cask docker && _DOCKER_INSTALLED=true
        else
            echo ""
            echo -e "  ${RED}${BOLD}Docker Desktop cannot be auto-installed on macOS without Homebrew.${NC}"
            echo -e "  Download it from: ${GREEN}https://docs.docker.com/desktop/mac/install/${NC}"
            echo ""
            exit 1
        fi

    elif [ "$_OS" = "Linux" ]; then
        # Linux — use Docker's official convenience script (works on all major distros)
        info "Installing Docker via official install script..."
        # Use sudo when not running as root (WSL, regular Linux users, etc.)
        if [ "$(id -u)" -eq 0 ]; then _SUDO=""; else _SUDO="sudo"; fi
        curl -fsSL https://get.docker.com | ${_SUDO} sh && _DOCKER_INSTALLED=true

        if [ "$_DOCKER_INSTALLED" = true ]; then
            # WSL2 pre-flight already started Docker and configured iptables/groups.
            # On non-WSL2 Linux, start via systemctl.
            if [ "$_IS_WSL" != true ]; then
                ${_SUDO} systemctl enable docker 2>/dev/null || true
                ${_SUDO} systemctl start  docker 2>/dev/null || true
            fi
        fi
    fi

    if [ "$_DOCKER_INSTALLED" = true ] && command -v docker &>/dev/null; then
        ok "Docker installed: $(docker --version)"
    else
        echo ""
        echo -e "  ${RED}${BOLD}Docker auto-install failed.${NC}"
        echo -e "  Install it manually: ${GREEN}https://docs.docker.com/get-docker/${NC}"
        echo ""
        exit 1
    fi
fi

if ! docker info &>/dev/null 2>&1; then
    _OS="$(uname -s)"
    if [ "$_OS" = "Linux" ]; then
        info "Docker daemon not running — attempting to start..."
        if [ "$(id -u)" -eq 0 ]; then _SUDO=""; else _SUDO="sudo"; fi
        # WSL2: pre-flight already ran; try service as last resort
        # Non-WSL2: use systemctl
        if [ "$_IS_WSL" = true ]; then
            ${_SUDO} service docker start 2>/dev/null || true
        else
            ${_SUDO} systemctl start docker 2>/dev/null || ${_SUDO} service docker start 2>/dev/null || true
        fi
        # Poll up to 30s
        _DOCKER_READY=false
        for _i in $(seq 1 15); do
            docker info &>/dev/null 2>&1 && { _DOCKER_READY=true; break; }
            sleep 2
        done
    fi
    if ! docker info &>/dev/null 2>&1; then
        if [ "$_IS_WSL" = true ]; then
            fail "Docker is not running. Try: sudo service docker start  — then re-run the installer."
        else
            fail "Docker is not running. Start it with: sudo systemctl start docker"
        fi
    fi
fi

ok "All prerequisites met"

# ══════════════════════════════════════════════════════
#  PHASE 2: Detect project info from git remote
# ══════════════════════════════════════════════════════

PROJECT_DIR=$(git rev-parse --show-toplevel)

# If running from inside a knowledge repo (ends with -knowledge), derive the
# actual project name so we don't create double-suffixed repos or containers
if [[ "$REPO_NAME" == *-knowledge ]]; then
    PROJECT="${REPO_NAME%-knowledge}"
    KNOWLEDGE_REPO="$REPO_NAME"
    warn "Running from inside the knowledge repo (${REPO_NAME})"
    info "Derived project name: ${BOLD}${PROJECT}${NC}"
else
    PROJECT="$REPO_NAME"
    KNOWLEDGE_REPO="${PROJECT}-knowledge"
fi

CONTAINER_NAME="flaiwheel-${PROJECT}"
VOLUME_NAME="flaiwheel-${PROJECT}-data"
DOCS_VOLUME_NAME="flaiwheel-${PROJECT}-docs"
IMAGE_NAME="flaiwheel:latest"
FLAIWHEEL_REPO="https://github.com/dl4rce/flaiwheel.git"

# ── Host ports / bind addresses (override for shared or multi-instance hosts) ──
# The container always listens on 8080 (Web UI) and 8081 (MCP SSE) *internally*.
# These are the HOST-side bindings. On a shared host where nginx or another
# service already owns 8080/8081, set FLAIWHEEL_WEB_PORT / FLAIWHEEL_SSE_PORT
# (and optionally the bind addresses) instead of fighting over the default.
WEB_PORT="${FLAIWHEEL_WEB_PORT:-8080}"
SSE_PORT="${FLAIWHEEL_SSE_PORT:-8081}"
WEB_BIND="${FLAIWHEEL_WEB_BIND:-127.0.0.1}"
SSE_BIND="${FLAIWHEEL_SSE_BIND:-127.0.0.1}"

# ── Destructive host-wide Docker cleanup — default OFF ──────────────────────
# `docker builder/image prune -af`, `docker container prune -f` and especially
# `systemctl stop docker` affect EVERY project and container on the host, not
# just Flaiwheel. On a shared host they can destroy unrelated images and cause
# a cross-service outage. Dedicated/single-purpose hosts may opt in.
AGGRESSIVE_CLEANUP="${FLAIWHEEL_AGGRESSIVE_CLEANUP:-0}"

# ── Automatic TLS for the MCP SSE endpoint — default OFF ────────────────────
# New local installs use HTTP; explicit new remote installs require TLS.
# Updates preserve deployed transport. Legacy deployments may opt in/out via
# this switch; remote profiles reject downgrades before recreation.
TLS_AUTO_EXPLICIT=false
if [ "${FLAIWHEEL_TLS_AUTO+x}" = "x" ]; then
    TLS_AUTO_EXPLICIT=true
fi
TLS_AUTO="${FLAIWHEEL_TLS_AUTO:-0}"
case "$TLS_AUTO" in
    0|1) ;;
    *) die "FLAIWHEEL_TLS_AUTO must be 0 or 1 (got: ${TLS_AUTO})" ;;
esac

# ── Port helpers ───────────────────────────────────────────────────────────
# Probe the REAL listening socket rather than grepping the Docker container
# list. The container-list approach is blind to any host process (nginx, a
# system service, a previous manual `docker run`, a non-Docker listener) that
# already owns the port — which is exactly how the 2026-09-11 CT122 outage
# happened. python3 is guaranteed present (it is already required below).
_port_in_use() {
    local port="$1"
    python3 - "$port" <<'PY' 2>/dev/null
import socket, sys
port = int(sys.argv[1])
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("0.0.0.0", port))
except OSError:
    sys.exit(0)   # someone is already listening
finally:
    s.close()
sys.exit(1)       # free
PY
}

_port_owner() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        ss -ltnpH "sport = :${port}" 2>/dev/null \
            | sed -n 's/.*users:((\"\([^"]*\)\",pid=\([0-9]*\).*/\1 (pid \2)/p' | head -1
    elif command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"${port}" -sTCP:LISTEN 2>/dev/null \
            | awk 'NR==2 {print $1" (pid "$2")"}' | head -1
    fi
}

# Which container (if any) publishes host port $1?
# Reads each container's EXACT PortBindings rather than parsing `docker ps`
# output. Docker coalesces adjacent published ports into a range, so two
# mappings render as a single token:
#     0.0.0.0:8080-8081->8080-8081/tcp
# A grep for ":8081->" therefore finds NOTHING even though the port is
# published, which made the installer fail to recognise its own container and
# refuse to upgrade the deployment it was looking at.
_port_container() {
    local port="$1" cname
    for cname in $(docker ps --format '{{.Names}}' 2>/dev/null); do
        if docker inspect --format '{{json .HostConfig.PortBindings}}' "$cname" 2>/dev/null \
            | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin) or {}
except Exception:
    sys.exit(1)
target = sys.argv[1]
for binds in d.values():
    for b in binds or []:
        if (b or {}).get("HostPort") == target:
            sys.exit(0)
sys.exit(1)
' "$port" 2>/dev/null; then
            printf '%s' "$cname"
            return 0
        fi
    done
    return 0
}

# Primary non-loopback IPv4 — used to print a REACHABLE endpoint URL.
# Printing 127.0.0.1 for a deployment bound to 0.0.0.0 understates it: a LAN
# user cannot open that address, and a remote install looks local-only.
_lan_ip() {
    local ip=""
    if command -v ip >/dev/null 2>&1; then
        ip=$(ip -4 route get 1.1.1.1 2>/dev/null \
              | sed -n 's/.* src \([0-9][0-9.]*\).*/\1/p' | head -1 || true)
    fi
    if [ -z "$ip" ] && command -v hostname >/dev/null 2>&1; then
        ip=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
    fi
    if [ -z "$ip" ] && command -v ipconfig >/dev/null 2>&1; then
        ip=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)
    fi
    case "$ip" in
        127.*|"") printf '' ;;
        *)        printf '%s' "$ip" ;;
    esac
}

# Build the URL a human should actually use for a bound service.
#   _svc_url <bind> <port> <path>
_svc_url() {
    local bind="$1" port="$2" path="$3"
    if [ -z "$bind" ] || [ "$bind" = "0.0.0.0" ]; then
        printf 'http://%s:%s%s' "${LAN_IP:-127.0.0.1}" "$port" "$path"
    else
        printf 'http://%s:%s%s' "$bind" "$port" "$path"
    fi
}

# Loopback alternative, only when the primary URL is not already loopback.
_svc_url_local() {
    local bind="$1" port="$2" path="$3"
    if { [ -z "$bind" ] || [ "$bind" = "0.0.0.0" ]; } && [ -n "$LAN_IP" ]; then
        printf 'http://127.0.0.1:%s%s' "$port" "$path"
    fi
}

# Refuse to touch anything if a target host port is owned by something other
# than the container we are about to replace. Runs on EVERY path — including
# the exact-container-name match, which is where the old check was skipped.
_check_ports_free() {
    local existing="${1:-}"
    local conflicts=0 entry p label cname holder
    for entry in "${WEB_PORT}|Web UI" "${SSE_PORT}|MCP SSE"; do
        p="${entry%%|*}"; label="${entry##*|}"
        _port_in_use "$p" || continue
        cname=$(_port_container "$p")
        if [ -n "$cname" ] && [ -n "$existing" ] && [ "$cname" = "$existing" ]; then
            continue          # our own container — expected, not a conflict
        fi
        conflicts=1
        warn "Host port ${p} (${label}) is already in use."
        if [ -n "$cname" ]; then
            warn "  Held by Flaiwheel container: ${cname}"
        else
            holder=$(_port_owner "$p")
            warn "  Held by host process: ${holder:-unknown}"
        fi
    done
    if [ "$conflicts" -eq 1 ]; then
        fail "Refusing to continue: recreating the container would clash on the port(s) above and take the existing service down.
  Re-run with free ports, e.g.:
    FLAIWHEEL_WEB_PORT=18080 FLAIWHEEL_SSE_PORT=18081 bash <(curl -sSL .../install.sh)
  On a proxy-fronted host, bind to loopback as well:
    FLAIWHEEL_WEB_BIND=127.0.0.1 FLAIWHEEL_SSE_BIND=127.0.0.1 ..."
    fi
}

# Read an existing container's host binding for a container port ("8080/tcp")
# → prints "<host-ip> <host-port>" (empty if not published).
_old_binding() {
    docker inspect --format '{{json .HostConfig.PortBindings}}' "$1" 2>/dev/null \
        | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin) or {}
except Exception:
    sys.exit(0)
b = d.get(sys.argv[1]) or []
if b:
    # Docker reports an unpinned bind as HostIp "" (not "0.0.0.0").
    # Emitting an empty IP would produce an invalid `-p :8080:8080`.
    print(b[0].get("HostIp") or "0.0.0.0", b[0].get("HostPort", ""))
' "$2" 2>/dev/null || true
}

info "Project:        ${BOLD}${OWNER}/${PROJECT}${NC}"
info "Knowledge repo: ${BOLD}${OWNER}/${KNOWLEDGE_REPO}${NC}"
info "Project dir:    ${PROJECT_DIR}"
echo ""

# ══════════════════════════════════════════════════════
#  FAST PATH: detect running Flaiwheel → skip Docker
#  Only if running version matches latest version.
#  If version mismatch → fall through to update mode.
# ══════════════════════════════════════════════════════

FAST_PATH=false
RUNNING_FW=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -E '^flaiwheel-' | head -1 || true)

# When the switch is unset, preserve the running transport mode not only in the
# recreated container but also in every URL and client config generated later.
# Without this, the old MCP_SSE_TLS_AUTO=true was carried into Docker while
# CLIENT_SSE_URL was still calculated as http://.
if [ "$TLS_AUTO_EXPLICIT" = false ] && [ -n "$RUNNING_FW" ]; then
    _RUNNING_TLS_AUTO=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$RUNNING_FW" 2>/dev/null \
        | grep '^MCP_SSE_TLS_AUTO=' | cut -d= -f2- || true)
    case "${_RUNNING_TLS_AUTO,,}" in
        1|true|yes|on) TLS_AUTO=1 ;;
    esac
fi

# Probe the running container's ACTUAL published Web UI port instead of
# assuming 8080 — a shared host may have remapped it.
RUNNING_WEB_PORT="$WEB_PORT"
if [ -n "$RUNNING_FW" ]; then
    _probe_binding=$(_old_binding "$RUNNING_FW" "8080/tcp")
    if [ -n "$_probe_binding" ]; then
        _probe_ip="${_probe_binding%% *}"; _probe_port="${_probe_binding##* }"
        [ "$_probe_ip" = "0.0.0.0" ] && _probe_ip="127.0.0.1"
        RUNNING_WEB_PORT="$_probe_port"
    fi
fi

if [ -n "$RUNNING_FW" ] && curl -sf "http://127.0.0.1:${RUNNING_WEB_PORT}/health" &>/dev/null; then
    RUNNING_VERSION=$(curl -sf "http://127.0.0.1:${RUNNING_WEB_PORT}/health" | python3 -c "import sys,json; print(json.load(sys.stdin).get('version','0.0.0'))" 2>/dev/null || echo "0.0.0")
    LATEST_VERSION="$_FW_VERSION"

    # An explicit TLS switch is a configuration change, even when the image is
    # already current. It must recreate the container rather than taking the
    # fast path, otherwise FLAIWHEEL_TLS_AUTO=0 cannot recover an HTTPS-only
    # deployment back to the default HTTP endpoint.
    if [ "$RUNNING_VERSION" = "$LATEST_VERSION" ] && [ "$TLS_AUTO_EXPLICIT" = false ]; then
        FAST_PATH=true
        echo -e "${GREEN}${BOLD}[✓] Flaiwheel v${RUNNING_VERSION} already running (${RUNNING_FW}). Fast-connecting this project...${NC}"
        echo ""
    else
        echo -e "${YELLOW}${BOLD}[↑] Flaiwheel update available: v${RUNNING_VERSION} → v${LATEST_VERSION}${NC}"
        EXISTING_CONTAINER="$RUNNING_FW"
    fi
fi

# ══════════════════════════════════════════════════════
#  PHASE 2b: Detect existing installation → update mode
#  (skipped on fast path — container is healthy, no rebuild needed)
# ══════════════════════════════════════════════════════

UPDATE_MODE=false

if [ "$FAST_PATH" = false ]; then
    # Detect an existing install by container name, else by whichever
    # flaiwheel container currently owns our target ports.
    EXISTING_CONTAINER=""

    if docker ps -a --format '{{.Names}}' | grep -q "^${CONTAINER_NAME}$"; then
        EXISTING_CONTAINER="$CONTAINER_NAME"
    else
        PORT_CONTAINER=""
        for _tp in "$WEB_PORT" "$SSE_PORT"; do
            PORT_CONTAINER=$(_port_container "$_tp")
            [ -n "$PORT_CONTAINER" ] && break
        done
        if [ -n "$PORT_CONTAINER" ]; then
            EXISTING_CONTAINER="$PORT_CONTAINER"
            warn "Found existing flaiwheel container '${PORT_CONTAINER}' on host ports ${WEB_PORT}/${SSE_PORT}"
            warn "This may have been created under a different project name"
        fi
    fi

    # Learn the existing deployment's REAL host bindings BEFORE checking
    # ports. A shared or proxy-fronted host commonly remaps them — this one runs
    # MCP on 127.0.0.1:18081 behind nginx holding :8081. Checking the DEFAULTS
    # here would flag that front-end as a conflict and refuse to upgrade a
    # perfectly healthy deployment, which is not a safe update, just a stuck one.
    if [ -n "$EXISTING_CONTAINER" ]; then
        if [ -z "${FLAIWHEEL_WEB_BIND:-}" ]; then
            _ob=$(_old_binding "$EXISTING_CONTAINER" "8080/tcp")
            if [ -n "$_ob" ]; then WEB_BIND="${_ob%% *}"; WEB_PORT="${FLAIWHEEL_WEB_PORT:-${_ob##* }}"; fi
        fi
        if [ -z "${FLAIWHEEL_SSE_BIND:-}" ]; then
            _ob=$(_old_binding "$EXISTING_CONTAINER" "8081/tcp")
            if [ -n "$_ob" ]; then SSE_BIND="${_ob%% *}"; SSE_PORT="${FLAIWHEEL_SSE_PORT:-${_ob##* }}"; fi
        fi
        info "Existing bindings: Web UI ${WEB_BIND}:${WEB_PORT}, MCP SSE ${SSE_BIND}:${SSE_PORT}"
    fi

    # ALWAYS verify the real sockets before we remove or create anything.
    # This is deliberately outside the branches above: the previous version
    # put this check in the `else` arm of the name match, so it was skipped for
    # the normal container name and a host process (nginx) holding the port went
    # undetected until `docker run` failed with the old container already gone.
    _check_ports_free "$EXISTING_CONTAINER"

    if [ -n "$EXISTING_CONTAINER" ]; then
        echo ""
        echo -e "${BOLD}╔══════════════════════════════════════════════╗${NC}"
        echo -e "${BOLD}║  Existing installation detected!              ║${NC}"
        echo -e "${BOLD}╚══════════════════════════════════════════════╝${NC}"
        echo ""

        CURRENT_IMAGE=$(docker inspect --format '{{.Config.Image}}' "$EXISTING_CONTAINER" 2>/dev/null || echo "unknown")
        CONTAINER_STATUS=$(docker inspect --format '{{.State.Status}}' "$EXISTING_CONTAINER" 2>/dev/null || echo "unknown")
        CREATED_AT=$(docker inspect --format '{{.Created}}' "$EXISTING_CONTAINER" 2>/dev/null | cut -d'T' -f1 || echo "unknown")
        echo -e "  Container:  ${GREEN}${EXISTING_CONTAINER}${NC} (${CONTAINER_STATUS})"
        echo -e "  Image:      ${CURRENT_IMAGE}"
        echo -e "  Created:    ${CREATED_AT}"
        echo ""

        read -p "  Update to latest version? [Y/n] " -n 1 -r REPLY </dev/tty
        echo ""

        if [[ "$REPLY" =~ ^[Nn]$ ]]; then
            info "Update cancelled. Existing installation unchanged."
            exit 0
        fi

        UPDATE_MODE=true
        ok "Update mode — will rebuild image and recreate container"

        OLD_ENV=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$EXISTING_CONTAINER" 2>/dev/null || true)
        OLD_REPO_URL=$(echo "$OLD_ENV" | grep "^MCP_GIT_REPO_URL=" | cut -d= -f2- || true)
        [ -n "$OLD_REPO_URL" ] || fail "Existing container has no knowledge repository URL; configure it before updating."
        OLD_GIT_PROVIDER=$(echo "$OLD_ENV" | grep "^MCP_GIT_PROVIDER=" | cut -d= -f2- || true)
        OLD_GIT_USERNAME=$(echo "$OLD_ENV" | grep "^MCP_GIT_USERNAME=" | cut -d= -f2- || true)
        OLD_GIT_TOKEN=$(echo "$OLD_ENV" | grep "^MCP_GIT_TOKEN=" | cut -d= -f2- || true)
        OLD_AUTO_PUSH=$(echo "$OLD_ENV" | grep "^MCP_GIT_AUTO_PUSH=" | cut -d= -f2- || true)
        OLD_WEBHOOK_SECRET=$(echo "$OLD_ENV" | grep "^MCP_WEBHOOK_SECRET=" | cut -d= -f2- || true)

        # Carry over EVERY other MCP_* variable, not just the three above.
        # Silently dropping reranker / chunk-strategy / gitleaks / branch /
        # transport settings changes behaviour while still looking like a clean
        # upgrade (2026-09-11 finding). Explicit values are re-applied below.
        OLD_MCP_ENV=$(echo "$OLD_ENV" | grep -E '^MCP_' || true)
        OLD_MCP_ENV=$(echo "$OLD_MCP_ENV" | grep -vE '^MCP_(GIT_REPO_URL|GIT_AUTO_PUSH|WEBHOOK_SECRET|GIT_TOKEN)=' || true)
        OLD_MCP_ENV=$(echo "$OLD_MCP_ENV" | grep -vE '^MCP_GIT_(PROVIDER|USERNAME)=' || true)
        # An explicit installer switch must override the inherited container
        # value in either direction. Unset still preserves the deployed mode.
        if [ "$TLS_AUTO_EXPLICIT" = true ]; then
            OLD_MCP_ENV=$(echo "$OLD_MCP_ENV" | grep -vE '^MCP_SSE_TLS_AUTO=' || true)
        fi

        OLD_VOLUME=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$EXISTING_CONTAINER" 2>/dev/null || true)
        if [ -n "$OLD_VOLUME" ]; then
            VOLUME_NAME="$OLD_VOLUME"
        fi

        # Preserve the /docs volume too — the image declares VOLUME [/docs, /data]
        # and sets MCP_DOCS_PATH=/docs. Omitting it starts against an EMPTY
        # knowledge directory with no error (2026-09-11 finding).
        OLD_DOCS_VOLUME=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/docs"}}{{.Name}}{{end}}{{end}}' "$EXISTING_CONTAINER" 2>/dev/null || true)
        if [ -n "$OLD_DOCS_VOLUME" ]; then
            DOCS_VOLUME_NAME="$OLD_DOCS_VOLUME"
        fi

        # NB: host port/bind inheritance happens earlier, BEFORE the port
        # conflict check. Doing it here was the v3.14.1 bug: the check ran
        # against the defaults and refused to upgrade a healthy deployment.

        OLD_CONTAINER_NAME="$EXISTING_CONTAINER"
        echo ""
    fi
fi

# Connection selection is only for NEW deployments. Updates retain all MCP_*
# settings and host bindings, including legacy HTTP and optional authentication.
CONNECTION_MODE="legacy"
CONNECTION_ENV=()
CONNECTION_MOUNTS=()
EXTERNAL_MCP_URL=""
EXTERNAL_WEB_URL=""
_profile_existing="${EXISTING_CONTAINER:-${RUNNING_FW:-}}"
if [ -n "$_profile_existing" ]; then
    if [ "$FAST_PATH" = true ]; then
        _ob=$(_old_binding "$_profile_existing" "8080/tcp")
        if [ -n "$_ob" ]; then WEB_BIND="${_ob%% *}"; WEB_PORT="${_ob##* }"; fi
        _ob=$(_old_binding "$_profile_existing" "8081/tcp")
        if [ -n "$_ob" ]; then SSE_BIND="${_ob%% *}"; SSE_PORT="${_ob##* }"; fi
    fi
    _profile_env=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$_profile_existing")
    CONNECTION_MODE=$(printf '%s\n' "$_profile_env" | sed -n 's/^MCP_CONNECTION_MODE=//p')
    CONNECTION_MODE="${CONNECTION_MODE:-legacy}"
    EXTERNAL_MCP_URL=$(printf '%s\n' "$_profile_env" | sed -n 's/^MCP_EXTERNAL_MCP_URL=//p')
    EXTERNAL_WEB_URL=$(printf '%s\n' "$_profile_env" | sed -n 's/^MCP_EXTERNAL_WEB_URL=//p')
    # Explicit certificates may live on a host bind mount; preserve those too.
    while IFS= read -r _mount; do
        [ -z "$_mount" ] || CONNECTION_MOUNTS+=(-v "$_mount")
    done < <(docker inspect --format '{{range .Mounts}}{{if and (or (eq .Type "bind") (eq .Type "volume")) (ne .Destination "/data") (ne .Destination "/docs")}}{{if eq .Type "volume"}}{{.Name}}{{else}}{{.Source}}{{end}}:{{.Destination}}{{if not .RW}}:ro{{end}}{{println}}{{end}}{{end}}' "$_profile_existing")
    _data_bind=$(docker inspect --format '{{range .Mounts}}{{if and (eq .Type "bind") (eq .Destination "/data")}}{{.Source}}{{end}}{{end}}' "$_profile_existing")
    _docs_bind=$(docker inspect --format '{{range .Mounts}}{{if and (eq .Type "bind") (eq .Destination "/docs")}}{{.Source}}{{end}}{{end}}' "$_profile_existing")
    [ -z "$_data_bind" ] || VOLUME_NAME="$_data_bind"
    [ -z "$_docs_bind" ] || DOCS_VOLUME_NAME="$_docs_bind"
    if [ "$TLS_AUTO_EXPLICIT" = false ]; then
        _profile_auto=$(printf '%s\n' "$_profile_env" | sed -n 's/^MCP_SSE_TLS_AUTO=//p')
        case "${_profile_auto,,}" in 1|true|yes|on) TLS_AUTO=1 ;; *) TLS_AUTO=0 ;; esac
    fi
    _profile_cert=$(printf '%s\n' "$_profile_env" | sed -n 's/^MCP_SSE_TLS_CERTFILE=//p')
    if [ -n "$_profile_cert" ]; then _SSE_SCHEME=https; fi
    if [ "$CONNECTION_MODE" = "remote" ] && [ "$TLS_AUTO_EXPLICIT" = true ] && [ "$TLS_AUTO" = 0 ]; then
        die "Refusing TLS downgrade of remote profile. Existing deployment unchanged."
    fi
    [ "$CONNECTION_MODE" != legacy ] || warn "Legacy profile preserved. Review exposure/authentication in the Web connection guide."
else
    CONNECTION_MODE="${FLAIWHEEL_CONNECTION_MODE:-}"
    if [ -z "$CONNECTION_MODE" ]; then
        read -r -p "  Connection profile [local/remote] (ENTER = local): " CONNECTION_MODE </dev/tty || true
        CONNECTION_MODE="${CONNECTION_MODE:-local}"
    fi
    case "$CONNECTION_MODE" in
        local)
            # Docker peers are gateway addresses; loopback host publication is
            # the security boundary, not the container's internal bind/peer IP.
            [ "$WEB_BIND" = 127.0.0.1 ] && [ "$SSE_BIND" = 127.0.0.1 ] || die "Local profile requires 127.0.0.1 host bindings. Select remote explicitly."
            [ "$TLS_AUTO" = 0 ] && [ -z "${MCP_SSE_TLS_CERTFILE:-}${MCP_SSE_TLS_KEYFILE:-}${MCP_SSE_TLS_AUTO:-}" ] || die "Select remote for managed HTTPS, or retain an existing legacy deployment."
            EXTERNAL_WEB_URL="http://127.0.0.1:${WEB_PORT}"
            EXTERNAL_MCP_URL="http://127.0.0.1:${SSE_PORT}/sse"
            ;;
        remote)
            REMOTE_HOST="${FLAIWHEEL_REMOTE_HOST:-}"
            [ -n "$REMOTE_HOST" ] || read -r -p "  Remote DNS name or IPv4 address (no scheme/port): " REMOTE_HOST </dev/tty
            [[ "$REMOTE_HOST" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || die "Enter a DNS name or IPv4 address."
            REMOTE_TLS="${FLAIWHEEL_REMOTE_TLS:-}"
            [ -n "$REMOTE_TLS" ] || read -r -p "  TLS [private-ca/certificate] (ENTER = private-ca): " REMOTE_TLS </dev/tty
            case "${REMOTE_TLS:-private-ca}" in
                private-ca) TLS_AUTO=1 ;;
                certificate)
                    TLS_AUTO=0
                    TLS_SOURCE="${FLAIWHEEL_TLS_SOURCE:-}"
                    [ -n "$TLS_SOURCE" ] || read -r -p "  Absolute directory containing server.crt and server.key (trusted HTTPS certificate): " TLS_SOURCE </dev/tty
                    [[ "$TLS_SOURCE" = /* ]] && [ -f "$TLS_SOURCE/server.crt" ] && [ -f "$TLS_SOURCE/server.key" ] || die "Certificate directory must contain server.crt and server.key."
                    CONNECTION_MOUNTS+=(-v "${TLS_SOURCE}:/run/flaiwheel-tls:ro")
                    CONNECTION_ENV+=(-e MCP_SSE_TLS_CERTFILE=/run/flaiwheel-tls/server.crt -e MCP_SSE_TLS_KEYFILE=/run/flaiwheel-tls/server.key)
                    ;;
                *) die "TLS must be private-ca or certificate" ;;
            esac
            WEB_BIND="${FLAIWHEEL_WEB_BIND:-0.0.0.0}"
            SSE_BIND="${FLAIWHEEL_SSE_BIND:-0.0.0.0}"
            EXTERNAL_WEB_URL="https://${REMOTE_HOST}:${WEB_PORT}"
            EXTERNAL_MCP_URL="https://${REMOTE_HOST}:${SSE_PORT}/sse"
            CONNECTION_ENV+=(-e MCP_SSE_ALLOWED_HOSTS="$REMOTE_HOST" -e MCP_MCP_AUTH_REQUIRED=true)
            warn "Remote requires client CA trust and bearer setup. Neither is automatically ready. Both listeners use native HTTPS."
            ;;
        *) die "Connection profile must be local or remote" ;;
    esac
    CONNECTION_ENV+=(-e MCP_CONNECTION_MODE="$CONNECTION_MODE" -e MCP_EXTERNAL_WEB_URL="$EXTERNAL_WEB_URL" -e MCP_EXTERNAL_MCP_URL="$EXTERNAL_MCP_URL")
fi

# ══════════════════════════════════════════════════════
#  Host-side URL for the container's Web UI
#  (honours loopback binds and remapped ports)
# ══════════════════════════════════════════════════════
if [ "$FAST_PATH" = true ]; then
    HOST_WEB_URL="http://127.0.0.1:${RUNNING_WEB_PORT}"
elif [ -z "$WEB_BIND" ] || [ "$WEB_BIND" = "0.0.0.0" ]; then
    HOST_WEB_URL="http://127.0.0.1:${WEB_PORT}"
else
    HOST_WEB_URL="http://${WEB_BIND}:${WEB_PORT}"
fi

# ── Human-facing endpoint URLs ──────────────────────────────────────────────
# HOST_WEB_URL above stays loopback on purpose: it is what the installer itself
# curls, and those calls run on this host. What we PRINT is different — when a
# service is bound to 0.0.0.0 it is reachable on the LAN, so printing
# 127.0.0.1 tells a LAN user to open an address that does not work for them.
LAN_IP="$(_lan_ip)"
if [ "$FAST_PATH" = true ]; then
    WEB_URL="http://${LAN_IP:-127.0.0.1}:${RUNNING_WEB_PORT}"
    WEB_URL_LOCAL=""
else
    WEB_URL="$(_svc_url "$WEB_BIND" "$WEB_PORT" "")"
    WEB_URL_LOCAL="$(_svc_url_local "$WEB_BIND" "$WEB_PORT" "")"
fi

# The MCP endpoint speaks HTTPS once TLS is configured — either with the
# operator's own certificate or one Flaiwheel issued itself. Reporting
# http:// for a TLS endpoint sends people to a URL that fails differently
# from the one they should be using. Remote profiles also protect the native
# Web listener with the same TLS certificate.
if [ "$TLS_AUTO" = "1" ] || [ -n "${MCP_SSE_TLS_CERTFILE:-}${_profile_cert:-}" ]; then
    _SSE_SCHEME="https"
else
    _SSE_SCHEME="http"
fi
SSE_URL="$(_svc_url "$SSE_BIND" "$SSE_PORT" "/sse" | sed "s|^http://|${_SSE_SCHEME}://|")"
SSE_URL_LOCAL="$(_svc_url_local "$SSE_BIND" "$SSE_PORT" "/sse" | sed "s|^http://|${_SSE_SCHEME}://|")"
SSE_CA_PATH="/data/tls/ca.pem"

# ── Client-facing endpoint and trust anchor ────────────────────────────────
# Client configs written below must agree with what the endpoint actually
# serves: with TLS on, an http:// URL fails at the transport layer, and a
# missing trust anchor fails verification. Both were previously hardcoded to
# http://localhost:8081/sse, so enabling TLS produced configs that could not
# connect while still reporting "MCP registered".
#
# Explicit profiles use their canonical external URL. Legacy profiles use
# loopback with the actual host port (and preserve their original TLS scheme).
CLIENT_SSE_URL="${EXTERNAL_MCP_URL:-${_SSE_SCHEME}://127.0.0.1:${SSE_PORT}/sse}"
if [ -n "$EXTERNAL_WEB_URL" ]; then
    WEB_URL="$EXTERNAL_WEB_URL"
    HOST_WEB_URL="$EXTERNAL_WEB_URL"
fi
if [ "$CONNECTION_MODE" = remote ]; then
    WEB_URL_LOCAL=""
    SSE_URL="$CLIENT_SSE_URL"
    SSE_URL_LOCAL=""
fi
# Curl verifies TLS using the public CA copied from the owned container.
_fw_curl() {
    if [ "$CONNECTION_MODE" = remote ] && [ "$TLS_AUTO" = 1 ]; then
        curl --cacert "$CLIENT_CA_PATH" "$@"
    else
        curl "$@"
    fi
}
# The CA inside the container lives in a Docker volume, which is not a path a
# client process can open, so it is exported to a host path first.
CLIENT_CA_PATH="${FLAIWHEEL_CLIENT_CA_PATH:-${HOME:-/root}/.flaiwheel/ca.pem}"

# Direct HTTP/SSE entries have no child process whose environment Cursor or VS
# Code can modify. Certificate trust therefore comes from the operating-system
# trust store; an `env` object here does not make Electron trust a private CA.
# NODE_EXTRA_CA_CERTS is used only for stdio adapters such as mcp-remote.
_client_entry_json() {
    local secret_ref='${env:FLAIWHEEL_MCP_TOKEN}'
    [ "${1:-}" != claude ] || secret_ref='${FLAIWHEEL_MCP_TOKEN}'
    if [ "$CONNECTION_MODE" = remote ]; then
        printf '{"type":"sse","url":"%s","headers":{"Authorization":"Bearer %s"}}' "$CLIENT_SSE_URL" "$secret_ref"
    else
        printf '{"type": "sse", "url": "%s"}' "$CLIENT_SSE_URL"
    fi
}

# The same entry, pretty-printed with $1 as the indent, for heredoc-written
# configs (which cannot call json.dump).
_client_entry_body() {
    local indent="$1"
    local secret_ref='${env:FLAIWHEEL_MCP_TOKEN}'
    [ "${2:-}" != claude ] || secret_ref='${FLAIWHEEL_MCP_TOKEN}'
    printf '%s"type": "sse",\n' "$indent"
    printf '%s"url": "%s"' "$indent" "$CLIENT_SSE_URL"
    if [ "$CONNECTION_MODE" = remote ]; then
        printf ',\n%s"headers": {"Authorization": "Bearer %s"}' "$indent" "$secret_ref"
    fi
    printf '\n'
}

# Copy the CA out of the container so client processes on this host can read
# it. Retried because the certificate does not exist until the server has
# finished starting.
_export_client_ca() {
    [ "$TLS_AUTO" = "1" ] || return 0
    mkdir -p "$(dirname "$CLIENT_CA_PATH")" 2>/dev/null || true
    local attempt=0
    while [ "$attempt" -lt 150 ]; do
        if docker cp "${CONTAINER_NAME}:/data/tls/ca.pem" "$CLIENT_CA_PATH" >/dev/null 2>&1; then
            chmod 644 "$CLIENT_CA_PATH" 2>/dev/null || true
            ok "Exported the Flaiwheel CA to ${CLIENT_CA_PATH}"
            return 0
        fi
        attempt=$((attempt + 1))
        sleep 2
    done
    warn "Could not export the CA — copy it manually for client trust:"
    warn "  docker cp ${CONTAINER_NAME}:/data/tls/ca.pem ${CLIENT_CA_PATH}"
    return 0
}

# ══════════════════════════════════════════════════════
#  PHASE 3: Create knowledge repo (if it doesn't exist)
# ══════════════════════════════════════════════════════

if _repo_exists &>/dev/null 2>&1; then
    ok "Knowledge repo ${OWNER}/${KNOWLEDGE_REPO} already exists"
    KNOWLEDGE_REPO_URL="${GIT_BASE_URL}/${OWNER}/${KNOWLEDGE_REPO}.git"

    # Ensure FLAIWHEEL_TOOLS.md exists (add/update for existing repos)
    TMPDIR=$(mktemp -d)
    if _provider_git clone "$KNOWLEDGE_REPO_URL" "$TMPDIR" 2>/dev/null; then
        pushd "$TMPDIR" > /dev/null
        cat > FLAIWHEEL_TOOLS.md << 'TOOLSEOF'
# Flaiwheel MCP Tools

All tools accept an optional `project` parameter. When omitted, the active project (set via `set_project`) is used.

| Tool | Purpose |
|------|---------|
| `set_project(name)` | **Bind session to a project** (call at start of every conversation!) |
| `setup_project(name, git_repo_url, ...)` | Register + index a new project (auto-binds) |
| `get_active_project()` | Show which project is currently bound |
| `list_projects()` | List all registered projects with stats |
| `search_docs(query, top_k)` | Semantic search across all documentation |
| `search_bugfixes(query, top_k)` | Search only bugfix summaries |
| `search_by_type(query, doc_type, top_k)` | Filter by type |
| `write_bugfix_summary(...)` | Document a bugfix (auto-pushed + reindexed) |
| `write_architecture_doc(...)` | Document architecture decisions |
| `write_api_doc(...)` | Document API endpoints |
| `write_best_practice(...)` | Document coding standards |
| `write_setup_doc(...)` | Document setup/deployment |
| `write_changelog_entry(...)` | Document release notes |
| `write_test_case(...)` | Document test cases (auto-pushed + reindexed) |
| `search_tests(query, top_k)` | Search test cases for coverage and patterns |
| `validate_doc(content, category)` | Validate markdown before committing |
| `git_pull_reindex()` | Pull latest from knowledge repo + re-index |
| `get_index_stats()` | Show index statistics |
| `reindex()` | Re-index all documentation |
| `check_knowledge_quality()` | Validate knowledge base consistency |
| `check_update()` | Check if a newer Flaiwheel version is available |
| `analyze_knowledge_repo()` | Analyse knowledge repo structure and quality |
| `execute_cleanup(actions)` | Execute approved cleanup actions (never deletes files) |
| `classify_documents(files)` | Classify project docs for migration into knowledge base |
| `save_session_summary(...)` | Save session context for continuity (call at end of session) |
| `get_recent_sessions(limit)` | Retrieve recent session summaries (call at start of session) |
| `relations(entity_id)` | Resolve structured edges from YAML frontmatter (`replaces`, `depends_on`, `fixes`, `implements`) |
| `timeline(entity_id)` | Git history for the doc holding an entity — "what was true at time T?" |

## "This is the Way" — Knowledge Bootstrap

Got a messy project with docs scattered everywhere? Tell your AI agent **"This is the Way"** (or just **"42"**) and it will:

### For NEW projects (docs in project repo, not yet in knowledge):
1. Scan the project directory locally for documentation files (.md, .txt, .pdf, .html, .rst, .docx)
2. Read the first ~2000 chars of each file
3. `classify_documents(files=JSON)` — Flaiwheel classifies using its embedding model
4. Review the migration plan with you (categories, duplicates, rewrite needs)
5. For each approved file: read it, restructure if needed, use the suggested `write_*` tool
6. `reindex()` — finalize

### For EXISTING knowledge repos (files already inside, but messy):
1. `analyze_knowledge_repo()` — full read-only scan of the knowledge repo
2. Review the report with you
3. `execute_cleanup(actions)` — execute only the actions you approve
4. `reindex()` — finalize

**Hard rule:** Flaiwheel never deletes files. It classifies, moves, and suggests — you decide.
TOOLSEOF
        # Ensure all expected directories exist with proper placeholder READMEs
        for dir in architecture api bugfix-log best-practices setup changelog tests; do
            mkdir -p "$dir"
            if [ ! -f "${dir}/README.md" ] || [ "$(wc -c < "${dir}/README.md")" -lt 30 ]; then
                echo -e "# ${dir}\n\nThis directory contains ${dir} documentation managed by Flaiwheel.\nAdd .md files here or use the corresponding write tool." > "${dir}/README.md"
            fi
        done
        git add FLAIWHEEL_TOOLS.md architecture/ api/ bugfix-log/ best-practices/ setup/ changelog/ tests/
        git diff --staged --quiet || { git commit -m "docs: add/update Flaiwheel tools + ensure directory structure" && _provider_git push origin main 2>/dev/null || _provider_git push origin master 2>/dev/null; }
        popd > /dev/null
        ok "Knowledge repo updated (tools + directory structure)"
    fi
    rm -rf "$TMPDIR"
else
    info "Creating knowledge repo ${OWNER}/${KNOWLEDGE_REPO} (private)..."

    _create_knowledge_repo || \
        fail "Failed to create repo. Check your provider permissions."

    # Clone, init structure, push
    TMPDIR=$(mktemp -d)
    KNOWLEDGE_REPO_URL="${GIT_BASE_URL}/${OWNER}/${KNOWLEDGE_REPO}.git"
    _provider_git clone "$KNOWLEDGE_REPO_URL" "$TMPDIR" 2>/dev/null || fail "Could not clone knowledge repo."

    pushd "$TMPDIR" > /dev/null

    mkdir -p architecture api bugfix-log best-practices setup changelog tests

    cat > README.md << 'READMEEOF'
# Project Knowledge Base

This knowledge base is managed by [Flaiwheel](https://github.com/dl4rce/flaiwheel).

## Structure

| Folder | Content |
|--------|---------|
| `architecture/` | System design, ADRs, diagrams |
| `api/` | Endpoint docs, contracts, schemas |
| `bugfix-log/` | Auto-generated bugfix summaries |
| `best-practices/` | Coding standards, patterns |
| `setup/` | Deployment, environment setup |
| `changelog/` | Release notes |
| `tests/` | Test cases, scenarios, regression patterns |

## How it works

AI agents write bugfix summaries here automatically. Documentation is indexed into a vector database and served via MCP, so every agent benefits from past knowledge.
READMEEOF

    cat > FLAIWHEEL_TOOLS.md << 'TOOLSEOF'
# Flaiwheel MCP Tools

All tools accept an optional `project` parameter. When omitted, the active project (set via `set_project`) is used.

| Tool | Purpose |
|------|---------|
| `set_project(name)` | **Bind session to a project** (call at start of every conversation!) |
| `setup_project(name, git_repo_url, ...)` | Register + index a new project (auto-binds) |
| `get_active_project()` | Show which project is currently bound |
| `list_projects()` | List all registered projects with stats |
| `search_docs(query, top_k)` | Semantic search across all documentation |
| `search_bugfixes(query, top_k)` | Search only bugfix summaries |
| `search_by_type(query, doc_type, top_k)` | Filter by type |
| `write_bugfix_summary(...)` | Document a bugfix (auto-pushed + reindexed) |
| `write_architecture_doc(...)` | Document architecture decisions |
| `write_api_doc(...)` | Document API endpoints |
| `write_best_practice(...)` | Document coding standards |
| `write_setup_doc(...)` | Document setup/deployment |
| `write_changelog_entry(...)` | Document release notes |
| `write_test_case(...)` | Document test cases (auto-pushed + reindexed) |
| `search_tests(query, top_k)` | Search test cases for coverage and patterns |
| `validate_doc(content, category)` | Validate markdown before committing |
| `git_pull_reindex()` | Pull latest from knowledge repo + re-index |
| `get_index_stats()` | Show index statistics |
| `reindex()` | Re-index all documentation |
| `check_knowledge_quality()` | Validate knowledge base consistency |
| `check_update()` | Check if a newer Flaiwheel version is available |
| `analyze_knowledge_repo()` | Analyse knowledge repo structure and quality |
| `execute_cleanup(actions)` | Execute approved cleanup actions (never deletes files) |
| `classify_documents(files)` | Classify project docs for migration into knowledge base |
| `save_session_summary(...)` | Save session context for continuity (call at end of session) |
| `get_recent_sessions(limit)` | Retrieve recent session summaries (call at start of session) |
| `relations(entity_id)` | Resolve structured edges from YAML frontmatter (`replaces`, `depends_on`, `fixes`, `implements`) |
| `timeline(entity_id)` | Git history for the doc holding an entity — "what was true at time T?" |

## "This is the Way" — Knowledge Bootstrap

Got a messy project with docs scattered everywhere? Tell your AI agent **"This is the Way"** (or just **"42"**) and it will:

### For NEW projects (docs in project repo, not yet in knowledge):
1. Scan the project directory locally for documentation files (.md, .txt, .pdf, .html, .rst, .docx)
2. Read the first ~2000 chars of each file
3. `classify_documents(files=JSON)` — Flaiwheel classifies using its embedding model
4. Review the migration plan with you (categories, duplicates, rewrite needs)
5. For each approved file: read it, restructure if needed, use the suggested `write_*` tool
6. `reindex()` — finalize

### For EXISTING knowledge repos (files already inside, but messy):
1. `analyze_knowledge_repo()` — full read-only scan of the knowledge repo
2. Review the report with you
3. `execute_cleanup(actions)` — execute only the actions you approve
4. `reindex()` — finalize

**Hard rule:** Flaiwheel never deletes files. It classifies, moves, and suggests — you decide.
TOOLSEOF

    # Placeholder READMEs so folders are tracked
    for dir in architecture api bugfix-log best-practices setup changelog tests; do
        echo -e "# ${dir}\n\nThis directory contains ${dir} documentation managed by Flaiwheel.\nAdd .md files here or use the corresponding write tool." > "${dir}/README.md"
    done

    _initialize_knowledge_repo || fail "Could not initialize knowledge repo on main."

    popd > /dev/null
    rm -rf "$TMPDIR"

    KNOWLEDGE_REPO_URL="${GIT_BASE_URL}/${OWNER}/${KNOWLEDGE_REPO}.git"
    ok "Knowledge repo created and initialized"
fi

echo ""

# ══════════════════════════════════════════════════════
#  PHASE 4: Provider credentials were resolved before repository onboarding
# ══════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════
#  PHASE 5: Build and start Flaiwheel Docker container
#  (skipped entirely on fast path — container already running)
# ══════════════════════════════════════════════════════

KNOWLEDGE_REPO_URL="${KNOWLEDGE_REPO_URL:-${GIT_BASE_URL}/${OWNER}/${KNOWLEDGE_REPO}.git}"

if [ "$FAST_PATH" = true ]; then
    # ── Fast path: register project with the already-running container ──
    info "Registering project '${PROJECT}' via API..."

    REG_PASS=$(docker exec "$RUNNING_FW" cat /data/.admin_password 2>/dev/null || true)
    if [ -z "$REG_PASS" ]; then
        REG_PASS=$(docker logs "$RUNNING_FW" 2>&1 | grep -m1 "Password:" | awk '{print $NF}' || true)
    fi

    MULTI_PROJECT_REGISTERED=false
    if [ -n "$REG_PASS" ]; then
        # Check first — avoid noisy 409 conflict errors in the output
        _EXISTING=$(_fw_curl -sf -u "admin:${REG_PASS}" \
            ${HOST_WEB_URL}/api/projects 2>/dev/null || true)
        if echo "$_EXISTING" | python3 -c \
            "import sys,json; ps=json.load(sys.stdin).get('projects',[]); exit(0 if any(p['name']=='${PROJECT}' for p in ps) else 1)" \
            2>/dev/null; then
            ok "Project '${PROJECT}' already registered with running Flaiwheel (${RUNNING_FW})"
            MULTI_PROJECT_REGISTERED=true
        else
            REG_RESULT=$(_fw_curl -sf -X POST -u "admin:${REG_PASS}" \
                -H "Content-Type: application/json" \
                -d "{\"name\": \"${PROJECT}\", \"git_repo_url\": \"${KNOWLEDGE_REPO_URL}\", \"git_branch\": \"main\", \"git_token\": \"${GIT_TOKEN}\", \"git_provider\": \"${GIT_PROVIDER}\", \"git_username\": \"${GIT_USERNAME}\", \"git_auto_push\": true}" \
                ${HOST_WEB_URL}/api/projects 2>/dev/null || true)
            if echo "$REG_RESULT" | grep -q '"success"'; then
                ok "Project '${PROJECT}' registered with running Flaiwheel (${RUNNING_FW})"
            else
                warn "Could not register project '${PROJECT}' — add it manually in the Web UI"
            fi
            MULTI_PROJECT_REGISTERED=true
        fi
    else
        warn "Could not extract credentials — project may need manual setup in Web UI"
    fi

    # On fast path, container is already healthy
    HEALTHY=true
    CONTAINER_NAME="$RUNNING_FW"
    ADMIN_PASS="$REG_PASS"

    if [ -n "$ADMIN_PASS" ]; then
        ok "Flaiwheel is ready"
        info "Indexing Flaiwheel reference docs..."
        _fw_curl -sf -X POST -u "admin:${ADMIN_PASS}" ${HOST_WEB_URL}/api/index-flaiwheel-docs &>/dev/null || true
        ok "Flaiwheel docs indexed"
    fi

else
    # ── Full install / update path ──

    build_image() {
        info "Building Flaiwheel Docker image..."

        # Pre-build cleanup: free disk space before building.
        # These operations are HOST-WIDE. `docker image prune -af` deletes every
        # unused image on the host and `docker container prune -f` every stopped
        # container — on a shared host that destroys unrelated projects' images.
        # `systemctl stop docker` stops EVERY container on the host. They are
        # therefore opt-in (FLAIWHEEL_AGGRESSIVE_CLEANUP=1) or limited to hosts
        # that run nothing but Flaiwheel.
        _other_containers=$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -vcE '^flaiwheel-' || true)
        if [ "${AGGRESSIVE_CLEANUP}" = "1" ]; then
            info "Cleaning up Docker caches (aggressive mode enabled)..."
            docker builder prune -af >/dev/null 2>&1 || true
            docker image prune -af >/dev/null 2>&1 || true
            docker container prune -f >/dev/null 2>&1 || true
        elif [ "${_other_containers:-0}" -eq 0 ]; then
            info "Cleaning up Flaiwheel build cache (single-purpose host)..."
            docker builder prune -f >/dev/null 2>&1 || true
        else
            info "Skipping host-wide Docker cleanup (${_other_containers} non-Flaiwheel container(s) present)."
            info "  Set FLAIWHEEL_AGGRESSIVE_CLEANUP=1 to force it, or clean up manually if disk is tight."
        fi

        _INGEST_DIR="/var/lib/containerd/io.containerd.content.v1.content/ingest"
        if [ "${AGGRESSIVE_CLEANUP}" = "1" ] && [ -d "$_INGEST_DIR" ] && [ "$(ls -A "$_INGEST_DIR" 2>/dev/null | wc -l)" -gt 0 ]; then
            if [ "$(id -u)" -eq 0 ]; then _SUDO=""; else _SUDO="sudo"; fi
            ${_SUDO} systemctl stop docker 2>/dev/null || true
            ${_SUDO} rm -rf "${_INGEST_DIR:?}"/*
            ${_SUDO} systemctl start docker
            sleep 2
        fi

        BUILD_DIR=$(mktemp -d)
        CLONE_URL="$FLAIWHEEL_REPO"
        git clone --depth 1 "$CLONE_URL" "$BUILD_DIR" 2>/dev/null || \
            fail "Could not clone Flaiwheel repo. Check network access to the public dl4rce/flaiwheel repository."

        docker build -t "$IMAGE_NAME" \
            --build-arg "FLAIWHEEL_VERSION=${_FW_VERSION}" \
            "$BUILD_DIR" || \
            fail "Docker build failed. Check the build output above."

        rm -rf "$BUILD_DIR"
        ok "Docker image built: ${IMAGE_NAME}"
    }

    # ── Embedding model selection ──────────────────────────────────────────
    # Detect currently configured model from a running container (update mode)
    # or from an existing container's env vars (any mode).
    _CURRENT_MODEL=""
    _DETECTED_FROM=""
    if [ -n "${EXISTING_CONTAINER:-}" ]; then
        _CURRENT_MODEL=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' \
            "$EXISTING_CONTAINER" 2>/dev/null \
            | grep "^MCP_EMBEDDING_MODEL=" | cut -d= -f2- || true)
        [ -n "$_CURRENT_MODEL" ] && _DETECTED_FROM="existing container"
    fi
    # Also check any running flaiwheel container on this host
    if [ -z "$_CURRENT_MODEL" ] && [ -n "${RUNNING_FW:-}" ]; then
        _CURRENT_MODEL=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' \
            "$RUNNING_FW" 2>/dev/null \
            | grep "^MCP_EMBEDDING_MODEL=" | cut -d= -f2- || true)
        [ -n "$_CURRENT_MODEL" ] && _DETECTED_FROM="running container"
    fi
    # Default if nothing detected
    _DEFAULT_MODEL="${_CURRENT_MODEL:-all-MiniLM-L12-v2}"

    echo ""
    echo -e "  ${BOLD}Embedding model${NC} (cached on /data volume after first download):"
    if [ -n "$_CURRENT_MODEL" ]; then
        echo -e "  ${GREEN}Currently using:${NC} ${BOLD}${_CURRENT_MODEL}${NC} (from ${_DETECTED_FROM})"
        echo -e "  Press ${BOLD}Enter${NC} to keep it, or pick a different one:"
    else
        echo -e "  Press ${BOLD}Enter${NC} for default, or pick a model:"
    fi
    echo ""
    echo -e "    ${BOLD}1)${NC} all-MiniLM-L12-v2         — fast, good quality (~130MB)"
    echo -e "    ${BOLD}2)${NC} all-MiniLM-L6-v2          — fastest, smallest (~80MB)"
    echo -e "    ${BOLD}3)${NC} all-mpnet-base-v2          — good quality (~420MB)"
    echo -e "    ${BOLD}4)${NC} BAAI/bge-base-en-v1.5      — best value English (~420MB)"
    echo -e "    ${BOLD}5)${NC} nomic-ai/nomic-embed-text-v1.5 — best English quality (~520MB)"
    echo -e "    ${BOLD}6)${NC} intfloat/multilingual-e5-base  — DE/EN/Multi (~1.1GB)"
    echo -e "    ${BOLD}7)${NC} BAAI/bge-m3                — best multilingual (~2.2GB)"
    echo -e "    ${BOLD}c)${NC} Enter custom model name"
    echo ""
    if [ -n "$_CURRENT_MODEL" ]; then
        read -p "  Choose [1-7/c, Enter=keep current]: " -n 1 -r _MODEL_CHOICE </dev/tty
    else
        read -p "  Choose [1-7/c, Enter=default (all-MiniLM-L12-v2)]: " -n 1 -r _MODEL_CHOICE </dev/tty
    fi
    echo ""
    case "$_MODEL_CHOICE" in
        1) EMBEDDING_MODEL="all-MiniLM-L12-v2" ;;
        2) EMBEDDING_MODEL="all-MiniLM-L6-v2" ;;
        3) EMBEDDING_MODEL="all-mpnet-base-v2" ;;
        4) EMBEDDING_MODEL="BAAI/bge-base-en-v1.5" ;;
        5) EMBEDDING_MODEL="nomic-ai/nomic-embed-text-v1.5" ;;
        6) EMBEDDING_MODEL="intfloat/multilingual-e5-base" ;;
        7) EMBEDDING_MODEL="BAAI/bge-m3" ;;
        c|C)
            read -p "  Custom model (HuggingFace ID): " EMBEDDING_MODEL </dev/tty
            ;;
        *) EMBEDDING_MODEL="$_DEFAULT_MODEL" ;;
    esac
    ok "Embedding model: ${EMBEDDING_MODEL}"
    echo ""

    # ── Cold-start question: ask now, execute later (after container is ready) ──
    echo -e "  ${BOLD}Cold-Start Analysis${NC} (optional, one-time source repo scan)"
    echo -e "  Clones your source repo into the container and runs ${GREEN}analyze_codebase()${NC}"
    echo -e "  to produce a zero-token bootstrap report. Skipped by default."
    echo ""
    printf "  Run cold-start source code analysis? (y/N): "
    read -r _COLDSTART_ANSWER </dev/tty || _COLDSTART_ANSWER="n"
    echo ""

    start_container() {
        local repo_url="${1:-$KNOWLEDGE_REPO_URL}"
        local auto_push="${2:-true}"
        local webhook_secret="${3:-}"
        # An explicit empty old token must stay empty, not fall back to the
        # newly selected project's credentials (possibly another provider).
        local git_token="${4-$GIT_TOKEN}"
        local git_provider="${5-$GIT_PROVIDER}"
        local git_username="${6-$GIT_USERNAME}"

        # Re-apply every preserved MCP_* setting from the previous container,
        # then the explicit values below override where they apply.
        local carried_env=""
        if [ -n "${OLD_MCP_ENV:-}" ]; then
            while IFS= read -r _line; do
                [ -z "$_line" ] && continue
                carried_env="${carried_env} -e ${_line}"
            done <<< "$OLD_MCP_ENV"
        fi

        local extra_env=""
        if [ -n "$webhook_secret" ]; then
            extra_env="-e MCP_WEBHOOK_SECRET=${webhook_secret}"
        fi

        # Adding -e for a var that carried_env already supplies is safe:
        # Docker takes the last value, so this only ever forces TLS on.
        if [ "$TLS_AUTO" = "1" ]; then
            extra_env="${extra_env} -e MCP_SSE_TLS_AUTO=true"
        fi

        # shellcheck disable=SC2086
        docker run -d --init \
            --name "$CONTAINER_NAME" \
            -p "${WEB_BIND}:${WEB_PORT}:8080" \
            -p "${SSE_BIND}:${SSE_PORT}:8081" \
            -e MCP_GIT_REPO_URL="$repo_url" \
            -e MCP_GIT_TOKEN="$git_token" \
            -e MCP_GIT_PROVIDER="$git_provider" \
            -e MCP_GIT_USERNAME="$git_username" \
            -e MCP_GIT_AUTO_PUSH="$auto_push" \
            -e MCP_EMBEDDING_MODEL="${EMBEDDING_MODEL:-all-MiniLM-L12-v2}" \
            $carried_env \
            $extra_env \
            "${CONNECTION_ENV[@]}" \
            "${CONNECTION_MOUNTS[@]}" \
            -v "${VOLUME_NAME}:/data" \
            -v "${DOCS_VOLUME_NAME}:/docs" \
            --restart unless-stopped \
            "$IMAGE_NAME"
    }

    if [ "$UPDATE_MODE" = true ]; then
        # Check if the existing image already matches the current installer version.
        # If yes, skip the expensive rebuild — just recreate the container.
        _IMAGE_VERSION=$(docker inspect --format \
            '{{index .Config.Labels "org.opencontainers.image.version"}}' \
            "$IMAGE_NAME" 2>/dev/null || true)

        if [ "${_IMAGE_VERSION}" = "${_FW_VERSION}" ] && docker image inspect "$IMAGE_NAME" &>/dev/null; then
            ok "Docker image ${IMAGE_NAME} already at v${_FW_VERSION} — skipping rebuild"
            _SKIP_BUILD=true
        else
            _SKIP_BUILD=false
        fi

        # Build BEFORE touching the running container. The previous order
        # (stop → rm → build) meant a failed build left the host with no
        # Flaiwheel running at all: a failed upgrade, not a rollback.
        if [ "$_SKIP_BUILD" = false ]; then
            build_image
        fi

        info "Stopping container ${OLD_CONTAINER_NAME}..."
        docker stop "$OLD_CONTAINER_NAME" 2>/dev/null || true
        docker rm "$OLD_CONTAINER_NAME" 2>/dev/null || true
        ok "Old container removed (data volume ${VOLUME_NAME} preserved)"

        info "Recreating container as ${CONTAINER_NAME}..."
        start_container \
            "${OLD_REPO_URL:-$KNOWLEDGE_REPO_URL}" \
            "${OLD_AUTO_PUSH:-true}" \
            "${OLD_WEBHOOK_SECRET:-}" \
            "${OLD_GIT_TOKEN:-}" \
            "${OLD_GIT_PROVIDER:-auto}" \
            "${OLD_GIT_USERNAME:-}"
        ok "Container recreated with latest version"

    else
        if ! docker image inspect "$IMAGE_NAME" &>/dev/null; then
            build_image
        else
            ok "Docker image ${IMAGE_NAME} already exists — skipping rebuild"
        fi

        info "Starting Flaiwheel container: ${CONTAINER_NAME}..."
        start_container
        ok "Flaiwheel container started"
    fi

    # Wait for container to be healthy and extract credentials.
    # On first install the embedding model is downloaded at startup (~60-120s).
    # We poll for up to 5 minutes so fresh installs don't time out.
    info "Waiting for Flaiwheel to be ready (first start downloads the embedding model)..."
    _export_client_ca
    HEALTHY=false
    for i in $(seq 1 150); do   # 150 × 2s = 300s = 5 min
        if [ "$TLS_AUTO" = 1 ] && [ ! -f "$CLIENT_CA_PATH" ]; then
            docker cp "${CONTAINER_NAME}:/data/tls/ca.pem" "$CLIENT_CA_PATH" >/dev/null 2>&1 || true
        fi
        if _fw_curl -sf ${HOST_WEB_URL}/health &>/dev/null; then
            HEALTHY=true
            break
        fi
        # Print a dot every 10s so the user knows it's alive
        [ $((i % 5)) -eq 0 ] && printf "."
        sleep 2
    done
    [ "$HEALTHY" = true ] && echo "" || echo ""

    if [ "$HEALTHY" = false ]; then
        warn "Container not healthy yet after 5 min — still starting (model download may be slow)."
        warn "Check logs: docker logs ${CONTAINER_NAME}"
        warn "Re-run the installer once it's up to finish registration."
    fi

    # ── Verify BOTH declared volumes are actually mounted ────────────────────
    # The image declares VOLUME [/docs, /data] and sets MCP_DOCS_PATH=/docs.
    # If /docs is not mounted the container starts happily against an EMPTY
    # knowledge directory and reports success — which is how a shared-server
    # recreate silently lost the knowledge mount on 2026-09-11. Treat it as a
    # hard error instead of proceeding.
    _MOUNTS=$(docker inspect --format '{{range .Mounts}}{{.Destination}} {{end}}' "$CONTAINER_NAME" 2>/dev/null || true)
    for _dest in /data /docs; do
        if ! printf '%s' "$_MOUNTS" | grep -q "$_dest"; then
            fail "Container ${CONTAINER_NAME} has no ${_dest} volume mounted (mounts: ${_MOUNTS:-none}).
  Flaiwheel would start against an empty or ephemeral ${_dest} directory.
  Expected: -v ${VOLUME_NAME}:/data -v ${DOCS_VOLUME_NAME}:/docs"
        fi
    done
    ok "Volumes verified: /data and /docs both mounted"

    # Extract credentials — password is written to /data/.admin_password early in startup,
    # before the model download, so this usually succeeds even if health check timed out.
    ADMIN_PASS=""
    for i in $(seq 1 30); do
        ADMIN_PASS=$(docker exec "$CONTAINER_NAME" cat /data/.admin_password 2>/dev/null || true)
        if [ -n "$ADMIN_PASS" ]; then break; fi
        ADMIN_PASS=$(docker logs "$CONTAINER_NAME" 2>&1 | grep -m1 "Password:" | awk '{print $NF}' || true)
        if [ -n "$ADMIN_PASS" ]; then break; fi
        sleep 2
    done

    if [ -n "$ADMIN_PASS" ]; then
        ok "Credentials extracted"
        if [ "$HEALTHY" = true ]; then
            # ── Reconcile: ensure the current project is registered ──────────
            # After an update (or if the user removed it via the Web UI), the
            # project may be missing from projects.json. Re-register it now so
            # the installer always leaves the container in a consistent state.
            info "Ensuring project '${PROJECT}' is registered..."
            _PROJ_CHECK=$(_fw_curl -sf -u "admin:${ADMIN_PASS}" \
                ${HOST_WEB_URL}/api/projects 2>/dev/null || true)
            if echo "$_PROJ_CHECK" | python3 -c \
                "import sys,json; ps=json.load(sys.stdin).get('projects',[]); exit(0 if any(p['name']=='${PROJECT}' for p in ps) else 1)" \
                2>/dev/null; then
                ok "Project '${PROJECT}' already registered"
            else
                _REG=$(_fw_curl -sf -X POST -u "admin:${ADMIN_PASS}" \
                    -H "Content-Type: application/json" \
                    -d "{\"name\": \"${PROJECT}\", \"git_repo_url\": \"${KNOWLEDGE_REPO_URL}\", \"git_branch\": \"main\", \"git_token\": \"${GIT_TOKEN}\", \"git_provider\": \"${GIT_PROVIDER}\", \"git_username\": \"${GIT_USERNAME}\", \"git_auto_push\": true}" \
                    ${HOST_WEB_URL}/api/projects 2>/dev/null || true)
                if echo "$_REG" | grep -q '"success"'; then
                    ok "Project '${PROJECT}' re-registered (was missing from registry)"
                else
                    warn "Could not re-register project '${PROJECT}' — add it manually in the Web UI"
                fi
            fi

            info "Indexing Flaiwheel reference docs..."
            if _fw_curl -sf -X POST -u "admin:${ADMIN_PASS}" ${HOST_WEB_URL}/api/index-flaiwheel-docs &>/dev/null; then
                ok "Flaiwheel docs indexed"
            else
                warn "Index request failed (docs may still be syncing)"
            fi
        fi
    else
        warn "Could not extract credentials yet — container may still be starting."
        warn "Retrieve them later with: docker logs ${CONTAINER_NAME} 2>&1 | grep 'Password:'"
    fi
fi

echo ""

# ══════════════════════════════════════════════════════
#  PHASES 6-10: Write config files in parallel
#  All phases write to different paths — no conflicts.
# ══════════════════════════════════════════════════════

info "Writing config files (parallel)..."

# Initialise summary flags — set here so the Done section never hits unbound variable.
# Parallel subshells cannot write back to the parent; these are best-effort defaults.
CLAUDE_DESKTOP_REGISTERED=false
CLAUDE_MCP_REGISTERED=false
VSCODE_REGISTERED=false

# ── Helper: atomic log line (prevents interleaved output) ──────────────────
_LOG_LOCK=$(mktemp /tmp/fw-lock-XXXXXX)
plog() { flock "$_LOG_LOCK" echo -e "$1"; }
pok()  { plog "${GREEN}[✓]${NC} $1"; }
pwarn(){ plog "${YELLOW}[!]${NC} $1"; }
pinfo(){ plog "${BLUE}[flaiwheel]${NC} $1"; }

# Export all variables needed by the parallel subshells
export PROJECT_DIR OWNER PROJECT KNOWLEDGE_REPO KNOWLEDGE_REPO_URL
export CURSOR_DIR="${PROJECT_DIR}/.cursor"
export RULES_DIR="${PROJECT_DIR}/.cursor/rules"
export GITIGNORE="${PROJECT_DIR}/.gitignore"
mkdir -p "$CURSOR_DIR" "$RULES_DIR" "${PROJECT_DIR}/.github" "${PROJECT_DIR}/.vscode" "${PROJECT_DIR}/.git/hooks"

# ══════════════════════════════════════════════════════
#  PHASE 6: Create Cursor MCP config
# ══════════════════════════════════════════════════════

_phase6_cursor_mcp() {
MCP_JSON="${CURSOR_DIR}/mcp.json"

if [ -f "$MCP_JSON" ]; then
    info "Refreshing flaiwheel in existing .cursor/mcp.json..."
    python3 -c "
import json, sys
try:
    data = json.load(open('$MCP_JSON', encoding='utf-8'))
except Exception:
    data = {}
if 'mcpServers' not in data:
    data['mcpServers'] = {}
data['mcpServers']['flaiwheel'] = json.loads('''$(_client_entry_json)''')
json.dump(data, open('$MCP_JSON', 'w', encoding='utf-8'), indent=2)
"
    ok "Refreshed flaiwheel in .cursor/mcp.json (other servers preserved)"
else
    # Unquoted heredoc so $(_client_entry_body) is expanded; the body contains
    # no other shell expansions.
    cat > "$MCP_JSON" << EOF
{
  "mcpServers": {
    "flaiwheel": {
$(_client_entry_body "      ")
    }
  }
}
EOF
    ok "Created .cursor/mcp.json"
fi
} # end _phase6_cursor_mcp

# ══════════════════════════════════════════════════════
#  PHASE 7: Create Cursor rule for AI agents
# ══════════════════════════════════════════════════════

_phase7_cursor_rule() {
RULE_FILE="${RULES_DIR}/flaiwheel.mdc"

cat > "$RULE_FILE" << RULEEOF
---
description: Flaiwheel knowledge base integration
globs: *
---

# Flaiwheel – Project Knowledge Base (MCP) — YOUR FIRST STOP

This project has a **semantic knowledge base** powered by Flaiwheel (MCP endpoint: $CLIENT_SSE_URL).

## Knowledge Repo Location

The knowledge base lives in a **separate Git repo**: \`${KNOWLEDGE_REPO_URL}\`
It is cloned and served by Flaiwheel inside a Docker container.

**IMPORTANT — DO NOT:**
- Do NOT try to access, read, or modify files inside the Docker container
- Do NOT try to find the knowledge base on the local filesystem
- Do NOT try to \`docker exec\` into the Flaiwheel container

**INSTEAD:**
- Use the MCP tools below to **search** the knowledge base
- Use \`write_bugfix_summary()\` to **add** bugfix entries (auto-pushed to the repo)
- To add/update other docs: commit and push to the knowledge repo directly, then call \`git_pull_reindex()\`

## Session Setup — ALWAYS DO THIS FIRST

At the **start of every conversation**, run these steps in order:

1. \`set_project("${PROJECT}")\` — bind this session to the project
2. \`get_recent_sessions()\` — restore context from previous sessions
3. \`analyze_codebase("/src/${PROJECT}")\` — **first session only**: returns a zero-token structural overview of the codebase (top files, categories, duplicates, coverage gaps). Read it before diving into code. On subsequent sessions, skip this step unless the codebase has changed significantly.

If the project is not registered, call \`setup_project(name="${PROJECT}", git_repo_url="${KNOWLEDGE_REPO_URL}")\` first.

## Step 1: Flaiwheel — Step 2: Native tools

**For every task, follow this order:**

1. **FIRST → Search Flaiwheel** for context: architecture decisions, past bugs, best practices, API docs, code understanding, application questions
2. **THEN → Use your native tools** (file search, code reading, grep, etc.) for source code details

Flaiwheel knows things the source code cannot tell you: the _why_ behind decisions, past mistakes to avoid, patterns to follow, and how components relate. Your native tools (Cursor, Claude Code, VS Code) are best for reading and editing actual source files. **Use both — but always start with Flaiwheel.**

## What the knowledge base contains

| Category | Search with | What you'll find |
|----------|-------------|-----------------|
| \`architecture\` | \`search_by_type("query", "architecture")\` | System design, component relationships, trade-offs, decisions |
| \`api\` | \`search_by_type("query", "api")\` | Endpoints, contracts, schemas, integration patterns |
| \`bugfix\` | \`search_bugfixes("query")\` | Root causes, solutions, lessons learned from past bugs |
| \`best-practice\` | \`search_by_type("query", "best-practice")\` | Coding standards, patterns, conventions for this project |
| \`setup\` | \`search_by_type("query", "setup")\` | Environment setup, deployment, infrastructure, CI/CD |
| \`changelog\` | \`search_by_type("query", "changelog")\` | Release notes, breaking changes, migration guides |
| \`test\` | \`search_tests("query")\` | Test cases, scenarios, regression patterns |
| _all docs_ | \`search_docs("query")\` | Semantic search across everything |

## Rules — MANDATORY

### Before writing or changing code:
1. **ALWAYS search Flaiwheel first:**
   - \`search_docs("what you're about to change")\` — architecture, patterns, constraints
   - \`search_bugfixes("the problem you're solving")\` — past issues, known pitfalls
   - \`search_by_type()\` for targeted searches — e.g. \`search_by_type("auth", "architecture")\`
2. Prefer 2-3 targeted searches over one vague query
3. THEN use your native file search/code reading for source code details

### Before writing or modifying tests:
1. **ALWAYS call \`search_tests("what you're testing")\` first** — check for existing test cases, patterns, and coverage
2. After writing/updating tests, **call \`write_test_case()\`** to document the test scenario as searchable knowledge
3. Include: title, scenario (what & why), steps, expected result, preconditions, status (pass/fail/pending), tags

### Documenting knowledge (use structured write tools):
Instead of writing raw markdown, use the built-in write tools — they enforce correct structure, place files in the right directory, index immediately, and auto-push:
- \`write_bugfix_summary()\` — after every bugfix (**mandatory**)
- \`write_architecture_doc()\` — architecture decisions, system design
- \`write_api_doc()\` — API endpoints, contracts, schemas
- \`write_best_practice()\` — coding standards, patterns
- \`write_setup_doc()\` — setup, deployment, infrastructure
- \`write_changelog_entry()\` — release notes
- \`write_test_case()\` — after writing/modifying tests, document the scenario, steps, and expected result
- \`search_tests()\` — **before** writing new tests, check what's already covered

For freeform docs: call \`validate_doc(content, category)\` before committing.

**Important:** Files with critical quality issues are skipped during indexing (not searchable). Flaiwheel NEVER deletes or modifies user files.

### After committing new/updated docs to the knowledge repo:
1. Push your changes to the knowledge repo (\`${KNOWLEDGE_REPO_URL}\`)
2. Call \`git_pull_reindex()\` so Flaiwheel pulls and indexes them immediately

### Periodically:
1. Call \`check_knowledge_quality()\` to find issues in the knowledge base
2. Fix critical issues immediately

### "This is the Way" — Knowledge Bootstrap
When the user says **"This is the Way"** or **"42"**, trigger the bootstrap:

**For NEW projects** (docs in project repo, not yet in knowledge):
1. Scan the project directory locally for doc files (.md, .txt, .pdf, .html, .rst, .docx)
2. Read the first ~2000 chars of each file
3. \`classify_documents(files=JSON)\` — send content previews, get Flaiwheel's classification
4. Present the migration plan to the user — never auto-execute
5. For each approved file: read it, restructure if needed, use the suggested \`write_*\` tool
6. \`reindex()\` — finalize

**For EXISTING knowledge repos** (files already inside, but messy):
1. \`analyze_knowledge_repo()\` — read-only scan of knowledge repo
2. Review the report with the user
3. \`execute_cleanup(actions)\` — execute approved actions only
4. \`reindex()\` — finalize
**Hard rule:** Flaiwheel never deletes files. It moves, copies, and suggests — the user decides.

## The flywheel effect

Every piece of knowledge you capture (bugfixes, decisions, patterns) gets pushed to the repo and automatically reindexed. The next search finds it. **Every task you document makes the next task faster.** You are part of this cycle — always close the loop.

## Documentation Triggers

**MANDATORY:** After fixing ANY bug → \`write_bugfix_summary()\` (no exceptions)

**RECOMMENDED:**
- Architecture decision → \`write_architecture_doc()\`
- API change → \`write_api_doc()\`
- New coding pattern → \`write_best_practice()\`
- Deployment/infra change → \`write_setup_doc()\`
- Tests written/modified → \`write_test_case()\`

**SESSION CONTINUITY:**
- At START of session → \`get_recent_sessions()\` (see what was done before)
- At END of session → \`save_session_summary()\` (preserve context for next time)

## Structured Relations Workflow (compound the graph)

Every \`write_*\` tool now auto-emits a YAML frontmatter block with \`id\`, \`type\`, \`status: active\`, and empty relation lists. **You only need to populate the edges** so future searches resolve real dependencies and supersession chains. Three concrete rules:

1. **Bugfix touching a previously documented issue** → before writing, call \`search_bugfixes("symptom")\` and \`relations("<old-id>")\`. If the new fix supersedes / extends an old one, edit the new doc's frontmatter to add \`fixes: [old-bugfix-id]\`. Flip the old doc's \`status: superseded\` and set \`superseded_at: <ISO date>\` if it is truly replaced.
2. **ADR replacing an earlier decision** → add \`replaces: [old-adr-id]\` to the new doc's frontmatter and set the old doc's \`status: superseded\`. Never silently append a new ADR; future agents must see the chain.
3. **Architecture doc for a service / component** → add \`depends_on: [other-id, ...]\` to make \`relations("<service-id>")\` answer "what breaks if I change this?" before any refactor.

Quick reference:
- \`relations(entity_id)\` — inbound + outbound edges (use it before editing or deprecating anything that has an \`id:\`).
- \`timeline(entity_id)\` — Git history of the doc holding the entity ("what was true at time T?").
- Status values: \`active\` | \`superseded\` | \`deprecated\`. \`validate_doc()\` will warn on anything else.

## Updating Flaiwheel

To update Flaiwheel, tell the user to run this in their project directory:
\`\`\`bash
bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)
\`\`\`
You can also call \`check_update()\` to check if a newer version is available.

## All MCP Tools

All tools accept an optional \`project\` parameter as explicit override. When omitted, the active project (set via \`set_project\`) is used.

| Tool | Purpose |
|------|---------|
| \`set_project(name)\` | **Bind session to a project** (call first!) |
| \`setup_project(name, git_repo_url, ...)\` | Register + index a new project (auto-binds) |
| \`get_active_project()\` | Show which project is currently bound |
| \`list_projects()\` | List all registered projects with stats |
| \`search_docs(query, top_k)\` | Semantic search across all documentation |
| \`search_bugfixes(query, top_k)\` | Search only bugfix summaries |
| \`search_by_type(query, doc_type, top_k)\` | Filter by type |
| \`write_bugfix_summary(...)\` | Document a bugfix (auto-pushed + reindexed) |
| \`write_architecture_doc(...)\` | Document architecture decisions |
| \`write_api_doc(...)\` | Document API endpoints |
| \`write_best_practice(...)\` | Document coding standards |
| \`write_setup_doc(...)\` | Document setup/deployment |
| \`write_changelog_entry(...)\` | Document release notes |
| \`write_test_case(...)\` | Document test cases (auto-pushed + reindexed) |
| \`search_tests(query, top_k)\` | Search test cases for coverage and patterns |
| \`validate_doc(content, category)\` | Validate markdown before committing |
| \`git_pull_reindex()\` | Pull latest from knowledge repo + re-index |
| \`get_index_stats()\` | Show index statistics |
| \`reindex()\` | Re-index all documentation |
| \`check_knowledge_quality()\` | Validate knowledge base consistency |
| \`check_update()\` | Check if a newer Flaiwheel version is available |
| \`analyze_knowledge_repo()\` | Analyse knowledge repo structure and quality |
| \`execute_cleanup(actions)\` | Execute approved cleanup actions (never deletes files) |
| \`classify_documents(files)\` | **"This is the Way"** — classify project docs for knowledge migration |
| \`save_session_summary(...)\` | Save session context for continuity (call at end of session) |
| \`get_recent_sessions(limit)\` | Retrieve recent session summaries (call at start of session) |
| \`relations(entity_id)\` | Resolve structured edges from YAML frontmatter (\`replaces\`, \`depends_on\`, \`fixes\`, \`implements\`) |
| \`timeline(entity_id)\` | Git history for the doc holding an entity — "what was true at time T?" |
RULEEOF

ok "Created .cursor/rules/flaiwheel.mdc"
} # end _phase7_cursor_rule

# ══════════════════════════════════════════════════════
#  PHASE 7b: Create AGENTS.md (for Claude Code and other agents)
# ══════════════════════════════════════════════════════

_phase7b_agents_md() {
AGENTS_FILE="${PROJECT_DIR}/AGENTS.md"

FLAIWHEEL_AGENTS_BLOCK=$(cat << BLOCKEOF
## Flaiwheel — Project Knowledge Base (MCP) — YOUR FIRST STOP

This project has a **semantic knowledge base** powered by Flaiwheel.
MCP endpoint: \`$CLIENT_SSE_URL\`

### Knowledge Repo

The knowledge base lives in a **separate Git repo**: \`${KNOWLEDGE_REPO_URL}\`

**DO NOT** access, read, or modify files inside the Flaiwheel Docker container.
Use the MCP tools to search, and commit/push to the knowledge repo to add docs.

### Session Setup — ALWAYS DO THIS FIRST

At the **start of every conversation**, run these steps in order:

1. \`set_project("${PROJECT}")\` — bind this session to the project
2. \`get_recent_sessions()\` — restore context from previous sessions
3. \`analyze_codebase("/src/${PROJECT}")\` — **first session only**: returns a zero-token structural overview of the codebase (top files, categories, duplicates, coverage gaps). Read it before diving into code. On subsequent sessions, skip this step unless the codebase has changed significantly.

If the project is not registered, call \`setup_project(name="${PROJECT}", git_repo_url="${KNOWLEDGE_REPO_URL}")\` first.

### Step 1: Flaiwheel — Step 2: Native tools

For every task, follow this order:
1. **FIRST → Search Flaiwheel** for context: architecture decisions, past bugs, best practices, API docs, setup guides, application questions
2. **THEN → Use your native tools** (file search, code reading, grep, etc.) for source code details

Flaiwheel knows things the source code cannot tell you: the _why_ behind decisions, past mistakes to avoid, patterns to follow. Your native tools are best for reading and editing actual source files. **Use both — but always start with Flaiwheel.**

### Mandatory workflow

1. **FIRST: Search Flaiwheel** — \`search_docs("what you're working on")\`, \`search_bugfixes("the problem")\`, \`search_by_type("query", "architecture")\` BEFORE touching code
2. **THEN: Use native tools** to read/edit source code with the knowledge you found
3. **Document knowledge using structured write tools** (they enforce structure, auto-push, auto-index):
   - \`write_bugfix_summary()\` — after every bugfix (**mandatory**)
   - \`write_architecture_doc()\`, \`write_api_doc()\`, \`write_best_practice()\`, \`write_setup_doc()\`, \`write_changelog_entry()\`
   - For freeform docs: \`validate_doc(content, category)\` before committing
4. **Before writing/modifying tests:**
   - \`search_tests("what you're testing")\` — check existing test cases and coverage FIRST
   - After writing tests: \`write_test_case()\` — document scenario, steps, expected result, status, tags
5. **AFTER committing new/updated docs to the knowledge repo:** call \`git_pull_reindex()\`
6. **Periodically:** \`check_knowledge_quality()\` and fix issues
7. **"This is the Way"** — for messy repos, the user says this phrase (or "42"):
   - **New project:** scan local project for docs → \`classify_documents(files=JSON)\` → review plan → \`write_*\` tools → \`reindex()\`
   - **Existing knowledge repo:** \`analyze_knowledge_repo()\` → review plan → \`execute_cleanup(actions)\` → \`reindex()\`

**Important:** Files with critical quality issues are skipped during indexing. Flaiwheel NEVER deletes or modifies user files.

### Documentation Triggers

**MANDATORY:** After fixing ANY bug → \`write_bugfix_summary()\` (no exceptions)

**RECOMMENDED:**
- Architecture decision → \`write_architecture_doc()\`
- API change → \`write_api_doc()\`
- New coding pattern → \`write_best_practice()\`
- Deployment/infra change → \`write_setup_doc()\`
- Tests written/modified → \`write_test_case()\`

**SESSION CONTINUITY:**
- At START of session → \`get_recent_sessions()\` (see what was done before)
- At END of session → \`save_session_summary()\` (preserve context for next time)

### Structured Relations Workflow (compound the graph)

Every \`write_*\` tool now auto-emits a YAML frontmatter block with \`id\`, \`type\`, \`status: active\`, and empty relation lists. **You only need to populate the edges** so future searches resolve real dependencies and supersession chains. Three concrete rules:

1. **Bugfix touching a previously documented issue** → before writing, call \`search_bugfixes("symptom")\` and \`relations("<old-id>")\`. If the new fix supersedes / extends an old one, edit the new doc's frontmatter to add \`fixes: [old-bugfix-id]\`. Flip the old doc's \`status: superseded\` and set \`superseded_at: <ISO date>\` if it is truly replaced.
2. **ADR replacing an earlier decision** → add \`replaces: [old-adr-id]\` to the new doc's frontmatter and set the old doc's \`status: superseded\`. Never silently append a new ADR; future agents must see the chain.
3. **Architecture doc for a service / component** → add \`depends_on: [other-id, ...]\` to make \`relations("<service-id>")\` answer "what breaks if I change this?" before any refactor.

Quick reference:
- \`relations(entity_id)\` — inbound + outbound edges (use it before editing or deprecating anything that has an \`id:\`).
- \`timeline(entity_id)\` — Git history of the doc holding the entity ("what was true at time T?").
- Status values: \`active\` | \`superseded\` | \`deprecated\`. \`validate_doc()\` will warn on anything else.

### What the knowledge base contains

| Category | Search with | What you'll find |
|----------|-------------|-----------------|
| \`architecture\` | \`search_by_type("q", "architecture")\` | System design, trade-offs, decisions |
| \`api\` | \`search_by_type("q", "api")\` | Endpoints, contracts, schemas |
| \`bugfix\` | \`search_bugfixes("q")\` | Root causes, solutions, lessons learned |
| \`best-practice\` | \`search_by_type("q", "best-practice")\` | Coding standards, patterns |
| \`setup\` | \`search_by_type("q", "setup")\` | Deployment, infrastructure, CI/CD |
| \`changelog\` | \`search_by_type("q", "changelog")\` | Release notes, breaking changes |
| \`test\` | \`search_tests("q")\` | Test cases, scenarios, regression patterns |
| _everything_ | \`search_docs("q")\` | Semantic search across all docs |

### Updating Flaiwheel

To update Flaiwheel, tell the user to run this in their project directory:
\`\`\`bash
bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)
\`\`\`
You can also call \`check_update()\` to check if a newer version is available.

### All tools

All tools accept an optional \`project\` parameter as explicit override.

| Tool | Purpose |
|------|---------|
| \`set_project(name)\` | **Bind session to a project** (call first!) |
| \`setup_project(name, git_repo_url, ...)\` | Register + index a new project (auto-binds) |
| \`get_active_project()\` | Show which project is currently bound |
| \`list_projects()\` | List all registered projects with stats |
| \`search_docs(query, top_k)\` | Semantic search across all documentation |
| \`search_bugfixes(query, top_k)\` | Search bugfix summaries only |
| \`search_by_type(query, doc_type, top_k)\` | Filter by type |
| \`write_bugfix_summary(...)\` | Document a bugfix (auto-pushed + reindexed) |
| \`write_architecture_doc(...)\` | Document architecture decisions |
| \`write_api_doc(...)\` | Document API endpoints |
| \`write_best_practice(...)\` | Document coding standards |
| \`write_setup_doc(...)\` | Document setup/deployment |
| \`write_changelog_entry(...)\` | Document release notes |
| \`write_test_case(...)\` | Document test cases (auto-pushed + reindexed) |
| \`search_tests(query, top_k)\` | Search test cases for coverage and patterns |
| \`validate_doc(content, category)\` | Validate markdown before committing |
| \`git_pull_reindex()\` | Pull latest from knowledge repo + re-index |
| \`get_index_stats()\` | Index statistics |
| \`reindex()\` | Re-index all documentation |
| \`check_knowledge_quality()\` | Validate knowledge base |
| \`check_update()\` | Check for newer Flaiwheel version |
| \`analyze_knowledge_repo()\` | Analyse knowledge repo structure and quality |
| \`execute_cleanup(actions)\` | Execute approved cleanup actions (never deletes files) |
| \`classify_documents(files)\` | **"This is the Way"** — classify project docs for knowledge migration |
| \`save_session_summary(...)\` | Save session context for continuity (call at end of session) |
| \`get_recent_sessions(limit)\` | Retrieve recent session summaries (call at start of session) |
| \`relations(entity_id)\` | Resolve structured edges from YAML frontmatter (\`replaces\`, \`depends_on\`, \`fixes\`, \`implements\`) |
| \`timeline(entity_id)\` | Git history for the doc holding an entity — "what was true at time T?" |
BLOCKEOF
)

if [ -f "$AGENTS_FILE" ]; then
    if grep -q "flaiwheel\|Flaiwheel" "$AGENTS_FILE" 2>/dev/null; then
        # Remove old Flaiwheel section and replace with current version
        sed '/^---$/,/^---$/{ /^## Flaiwheel/,$ { /^## [^F]/!d; }; }' "$AGENTS_FILE" > /dev/null 2>&1 || true
        # Simpler approach: remove everything from "## Flaiwheel" to next non-Flaiwheel h2 or EOF
        python3 -c "
import re, sys
content = open('$AGENTS_FILE', encoding='utf-8').read()
# Remove old Flaiwheel section (from ## Flaiwheel to next ## that isn't Flaiwheel, or EOF)
content = re.sub(
    r'(?:^---\n+)?^## Flaiwheel.*?(?=^## (?!Flaiwheel)|\Z)',
    '', content, flags=re.MULTILINE | re.DOTALL
).rstrip()
open('$AGENTS_FILE', 'w', encoding='utf-8').write(content + '\n')
"
        # Append fresh Flaiwheel section
        printf '\n---\n\n%s\n' "$FLAIWHEEL_AGENTS_BLOCK" >> "$AGENTS_FILE"
        ok "Updated Flaiwheel section in AGENTS.md"
    else
        printf '\n---\n\n%s\n' "$FLAIWHEEL_AGENTS_BLOCK" >> "$AGENTS_FILE"
        ok "Appended Flaiwheel section to existing AGENTS.md"
    fi
else
    printf '# AI Agent Instructions\n\n%s\n' "$FLAIWHEEL_AGENTS_BLOCK" > "$AGENTS_FILE"
    ok "Created AGENTS.md with Flaiwheel instructions"
fi
} # end _phase7b_agents_md

# ══════════════════════════════════════════════════════
#  PHASE 7c: Create .mcp.json + CLAUDE.md (for Claude Code)
# ══════════════════════════════════════════════════════

_phase7c_claude() {
MCP_JSON_ROOT="${PROJECT_DIR}/.mcp.json"

if [ -f "$MCP_JSON_ROOT" ]; then
    info "Refreshing flaiwheel in existing .mcp.json..."
    python3 -c "
import json, sys
with open('$MCP_JSON_ROOT', encoding='utf-8') as f:
    cfg = json.load(f)
cfg.setdefault('mcpServers', {})['flaiwheel'] = json.loads('''$(_client_entry_json claude)''')
with open('$MCP_JSON_ROOT', 'w', encoding='utf-8') as f:
    json.dump(cfg, f, indent=2)
    f.write('\n')
"
    ok "Refreshed flaiwheel in .mcp.json (other servers preserved)"
else
    cat > "$MCP_JSON_ROOT" << MCPEOF
{
  "mcpServers": {
    "flaiwheel": {
$(_client_entry_body "      " claude)
    }
  }
}
MCPEOF
    ok "Created .mcp.json (Claude Code MCP config)"
fi

CLAUDE_FILE="${PROJECT_DIR}/CLAUDE.md"
FLAIWHEEL_CLAUDE_BLOCK=$(cat << CLAUDEEOF
## Flaiwheel — Project Knowledge Base (MCP) — YOUR FIRST STOP

> Full AI agent instructions (including Flaiwheel workflow) are in **AGENTS.md** — read it fully before doing anything else.

### ⚠️ First-time setup — check MCP connection before anything else

1. Type \`/mcp\` to see connected servers
2. If \`flaiwheel\` is **not listed**, tell the user:

   > "Flaiwheel MCP is not connected. Please run this command in your terminal, then restart Claude Code:
   >
   > \`claude mcp add --transport sse --scope project flaiwheel $CLIENT_SSE_URL\`"

3. Do **not** proceed until Flaiwheel is connected — it is the primary knowledge source for this project.

### Session Start — ALWAYS DO THIS FIRST

1. Check MCP connection (see above)
2. Read \`AGENTS.md\` in this project root
3. Call \`set_project("${PROJECT}")\` via the Flaiwheel MCP tool
4. Call \`get_recent_sessions()\` to restore context from the last session
5. **First session only:** Call \`analyze_codebase("/src/${PROJECT}")\` for a zero-token structural overview of the codebase (top files, categories, duplicates). Read it before diving into code.

### Flaiwheel MCP

- **Endpoint:** \`$CLIENT_SSE_URL\` (configured in \`.mcp.json\`)
- **Register once:** \`claude mcp add --transport sse --scope project flaiwheel $CLIENT_SSE_URL\`
- **Verify:** type \`/mcp\` — \`flaiwheel\` should appear with 30 tools
- **Rule:** Search Flaiwheel BEFORE reading source code. Always.
- **Rule:** After every bugfix, call \`write_bugfix_summary()\`. No exceptions.
- **Rule:** End every session with \`save_session_summary()\`.
CLAUDEEOF
)

if [ -f "$CLAUDE_FILE" ]; then
    if grep -q "flaiwheel\|Flaiwheel" "$CLAUDE_FILE" 2>/dev/null; then
        python3 -c "
import re
content = open('$CLAUDE_FILE', encoding='utf-8').read()
content = re.sub(
    r'(?:^---\n+)?^## Flaiwheel.*?(?=^## (?!Flaiwheel)|\Z)',
    '', content, flags=re.MULTILINE | re.DOTALL
).rstrip()
open('$CLAUDE_FILE', 'w', encoding='utf-8').write(content + '\n')
"
        printf '\n---\n\n%s\n' "$FLAIWHEEL_CLAUDE_BLOCK" >> "$CLAUDE_FILE"
        ok "Updated Flaiwheel section in CLAUDE.md"
    else
        printf '\n---\n\n%s\n' "$FLAIWHEEL_CLAUDE_BLOCK" >> "$CLAUDE_FILE"
        ok "Appended Flaiwheel section to existing CLAUDE.md"
    fi
else
    printf '# Claude Code — Project Instructions\n\n%s\n' "$FLAIWHEEL_CLAUDE_BLOCK" > "$CLAUDE_FILE"
    ok "Created CLAUDE.md (Claude Code instructions)"
fi

# Auto-configure Claude Desktop (macOS) if installed
CLAUDE_DESKTOP_REGISTERED=false
CLAUDE_DESKTOP_CONFIG="${HOME}/Library/Application Support/Claude/claude_desktop_config.json"
if [ -f "$CLAUDE_DESKTOP_CONFIG" ]; then
    info "Claude Desktop detected — adding Flaiwheel to claude_desktop_config.json..."
    # Claude Desktop only supports stdio servers — use mcp-proxy as a stdio→SSE bridge.
    # Requires npx (Node.js). If npx is not available, skip and print instructions.
    if [ "$CONNECTION_MODE" != remote ] && command -v npx >/dev/null 2>&1; then
        RESULT=$(python3 -c "
import json
path = '$CLAUDE_DESKTOP_CONFIG'
try:
    with open(path, encoding='utf-8') as f:
        cfg = json.load(f)
except Exception:
    cfg = {}
servers = cfg.setdefault('mcpServers', {})
if 'flaiwheel' in servers:
    print('already_configured')
else:
    servers['flaiwheel'] = {
        'command': 'npx',
        'args': ['-y', 'mcp-remote', '$CLIENT_SSE_URL']$([ "$TLS_AUTO" = "1" ] && printf ",\n        'env': {'NODE_EXTRA_CA_CERTS': '%s'}" "$CLIENT_CA_PATH")
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)
        f.write('\n')
    print('configured')
" 2>/dev/null)
        if [ "$RESULT" = "already_configured" ]; then
            ok "Claude Desktop: flaiwheel MCP already configured"
        else
            ok "Claude Desktop: flaiwheel added — restart Claude for Mac to connect"
        fi
        CLAUDE_DESKTOP_REGISTERED=true
    else
        warn "Claude Desktop found but npx is not installed — cannot configure mcp-proxy"
        warn "  Install Node.js, then add to claude_desktop_config.json manually:"
        warn '  "flaiwheel": {"command":"npx","args":["-y","mcp-remote","'"${CLIENT_SSE_URL}"'"]}'
    fi
fi

# Auto-register with Claude Code CLI if available
CLAUDE_MCP_REGISTERED=false
CLAUDE_CLI_MISSING=false
if [ "$CONNECTION_MODE" != remote ] && command -v claude >/dev/null 2>&1; then
    info "Claude Code CLI detected — registering Flaiwheel MCP automatically..."
    # With set -e, a non-zero exit inside $(...) aborts this phase before we can
    # branch on stderr — use if-cmd so errexit ignores the failed substitution.
    if CLAUDE_REGISTER_OUT=$(claude mcp add --transport sse --scope project flaiwheel "$CLIENT_SSE_URL" 2>&1); then
        CLAUDE_REGISTER_RC=0
    else
        CLAUDE_REGISTER_RC=$?
    fi
    if [ $CLAUDE_REGISTER_RC -eq 0 ]; then
        ok "Claude Code: flaiwheel MCP registered (project scope)"
        CLAUDE_MCP_REGISTERED=true
    elif echo "$CLAUDE_REGISTER_OUT" | grep -qi "already exists\|already configured\|already added\|already registered"; then
        ok "Claude Code: flaiwheel MCP already registered"
        CLAUDE_MCP_REGISTERED=true
    else
        warn "Claude Code CLI found but registration failed:"
        warn "  ${CLAUDE_REGISTER_OUT}"
        CLAUDE_CLI_MISSING=true
    fi
else
    CLAUDE_CLI_MISSING=true
fi

if [ "$CLAUDE_CLI_MISSING" = true ]; then
    echo ""
    echo -e "  ${YELLOW}${BOLD}┌─────────────────────────────────────────────────────┐${NC}"
    echo -e "  ${YELLOW}${BOLD}│  ACTION REQUIRED — Claude Code MCP registration     │${NC}"
    echo -e "  ${YELLOW}${BOLD}└─────────────────────────────────────────────────────┘${NC}"
    echo -e "  Run this command ${BOLD}once${NC} in your terminal to connect Claude Code:"
    echo ""
    echo -e "  ${GREEN}claude mcp add --transport sse --scope project flaiwheel $CLIENT_SSE_URL${NC}"
    echo ""
    echo -e "  Then type ${BOLD}/mcp${NC} inside Claude Code to verify the connection."
    echo -e "  ${BOLD}Cursor${NC} users: no action needed — .cursor/mcp.json handles it."
    echo ""
fi
} # end _phase7c_claude

# ══════════════════════════════════════════════════════
#  PHASE 7d: Create .vscode/mcp.json + .github/copilot-instructions.md (VS Code / GitHub Copilot)
# ══════════════════════════════════════════════════════

_phase7d_vscode() {
VSCODE_DIR="${PROJECT_DIR}/.vscode"
VSCODE_MCP="${VSCODE_DIR}/mcp.json"
VSCODE_REGISTERED=false

if [ -f "$VSCODE_MCP" ]; then
    info "Refreshing flaiwheel in existing .vscode/mcp.json..."
    python3 -c "
import json
with open('$VSCODE_MCP', encoding='utf-8') as f:
    cfg = json.load(f)
cfg.setdefault('servers', {})['flaiwheel'] = json.loads('''$(_client_entry_json)''')
with open('$VSCODE_MCP', 'w', encoding='utf-8') as f:
    json.dump(cfg, f, indent=2)
    f.write('\n')
"
    ok "Refreshed flaiwheel in .vscode/mcp.json (other servers preserved)"
    VSCODE_REGISTERED=true
else
    cat > "$VSCODE_MCP" << VSCODEEOF
{
  "servers": {
    "flaiwheel": {
$(_client_entry_body "      ")
    }
  }
}
VSCODEEOF
    ok "Created .vscode/mcp.json (VS Code / GitHub Copilot MCP config)"
    VSCODE_REGISTERED=true
fi
if [ "$CONNECTION_MODE" = remote ]; then
    python3 - "$VSCODE_MCP" <<'VSCODESECRET'
import json, sys
path = sys.argv[1]
with open(path, encoding="utf-8") as stream:
    cfg = json.load(stream)
cfg["servers"]["flaiwheel"]["headers"] = {"Authorization": "Bearer ${input:flaiwheel-token}"}
inputs = cfg.setdefault("inputs", [])
if not any(item.get("id") == "flaiwheel-token" for item in inputs):
    inputs.append({"id": "flaiwheel-token", "type": "promptString", "description": "Flaiwheel MCP bearer token", "password": True})
with open(path, "w", encoding="utf-8") as stream:
    json.dump(cfg, stream, indent=2)
    stream.write("\n")
VSCODESECRET
    warn "VS Code config contains a masked bearer prompt. Install CA trust and verify MCP before use."
fi

# .github/copilot-instructions.md — VS Code Copilot's equivalent of AGENTS.md
GITHUB_DIR="${PROJECT_DIR}/.github"
COPILOT_FILE="${GITHUB_DIR}/copilot-instructions.md"
FLAIWHEEL_COPILOT_BLOCK=$(cat << COPILOTEOF
## Flaiwheel — Project Knowledge Base (MCP)

> Full AI agent instructions are in **AGENTS.md** in the project root — read it at session start.

### MCP Connection

Flaiwheel is configured in \`.vscode/mcp.json\`. Verify the connection:
- Open the Command Palette (\`Ctrl+Shift+P\` / \`Cmd+Shift+P\`)
- Run **MCP: List Servers** — \`flaiwheel\` should appear as running

If it is not running:
1. Open \`.vscode/mcp.json\` and confirm the server entry is present
2. Run **MCP: List Servers** → select \`flaiwheel\` → click **Start**
3. Requires VS Code 1.99+ with GitHub Copilot

### Session Start — ALWAYS DO THIS FIRST

1. Verify MCP connection (see above)
2. Read \`AGENTS.md\` in this project root
3. Call \`set_project("${PROJECT}")\` via Flaiwheel MCP
4. Call \`get_recent_sessions()\` to restore context from the last session
5. **First session only:** Call \`analyze_codebase("/src/${PROJECT}")\` for a zero-token structural overview of the codebase before diving into code.

### Rules

- Search Flaiwheel BEFORE reading source code. Always.
- After every bugfix: \`write_bugfix_summary()\`. No exceptions.
- End every session with \`save_session_summary()\`.
COPILOTEOF
)

mkdir -p "$GITHUB_DIR"
if [ -f "$COPILOT_FILE" ]; then
    if grep -q "flaiwheel\|Flaiwheel" "$COPILOT_FILE" 2>/dev/null; then
        python3 -c "
import re
content = open('$COPILOT_FILE', encoding='utf-8').read()
content = re.sub(
    r'(?:^---\n+)?^## Flaiwheel.*?(?=^## (?!Flaiwheel)|\Z)',
    '', content, flags=re.MULTILINE | re.DOTALL
).rstrip()
open('$COPILOT_FILE', 'w', encoding='utf-8').write(content + '\n')
"
        printf '\n---\n\n%s\n' "$FLAIWHEEL_COPILOT_BLOCK" >> "$COPILOT_FILE"
        ok "Updated Flaiwheel section in .github/copilot-instructions.md"
    else
        printf '\n---\n\n%s\n' "$FLAIWHEEL_COPILOT_BLOCK" >> "$COPILOT_FILE"
        ok "Appended Flaiwheel section to existing .github/copilot-instructions.md"
    fi
else
    printf '# Copilot Instructions\n\n%s\n' "$FLAIWHEEL_COPILOT_BLOCK" > "$COPILOT_FILE"
    ok "Created .github/copilot-instructions.md (VS Code Copilot instructions)"
fi
} # end _phase7d_vscode

# ══════════════════════════════════════════════════════
#  PHASE 7e: Install Claude Cowork skill (skills/flaiwheel/SKILL.md)
# ══════════════════════════════════════════════════════

_phase7e_claude_skills() {
SKILLS_DIR="${PROJECT_DIR}/.skills/skills/flaiwheel"

if [ -f "${SKILLS_DIR}/SKILL.md" ]; then
    ok "Claude Cowork skill already installed at .skills/skills/flaiwheel/SKILL.md"
    return 0
fi

mkdir -p "$SKILLS_DIR"

cat > "${SKILLS_DIR}/SKILL.md" << 'SKILLEOF'
---
name: flaiwheel
description: >
  Flaiwheel knowledge base workflow. Use this skill automatically at the START
  of every coding session to restore context, BEFORE writing or modifying any
  code to search for relevant docs and past decisions, and AFTER fixing bugs or
  making architectural decisions to document learnings. Trigger whenever the
  user starts working on a project, opens or edits a file, fixes a bug, makes
  an API change, or ends a session. Also trigger when the user says "document
  this", "save this decision", "what did we do last time", "knowledge base",
  or asks about past bugs or architecture.
---

# Flaiwheel Knowledge Base Workflow

Flaiwheel is a vector-indexed knowledge base accessible via MCP tools. Its
purpose is institutional memory: decisions, bugs, architecture, and session
context are captured and retrieved automatically so nothing is lost between
sessions.

## Session Start — always do this first

When a coding session begins, restore context before touching any code:

```
1. get_active_project()          → confirm correct project is bound
2. get_recent_sessions(limit=3)  → read what was done last time
3. set_project(name)             → if project is not yet bound
```

If there are open questions from the last session, surface them to the user
before proceeding.

## Before Writing or Changing Code

Search the knowledge base first — this prevents re-solving solved problems:

```
search_docs(query="<what you're about to implement>")
get_file_context(filename="<file you're editing>")
```

Also search bugfixes when debugging:

```
search_bugfixes(query="<description of the current problem>")
```

Use the results to inform your approach. If relevant architecture decisions or
past bugs exist, mention them to the user.

## After Fixing a Bug — mandatory

Call `write_bugfix_summary` immediately after every bug fix, without waiting
for the user to ask. This is the most important habit because bugs are often
forgotten once fixed, yet they recur.

Required fields:
- **title**: Short, searchable description ("Payment webhook fails on retry")
- **root_cause**: The actual technical cause, not the symptom
- **solution**: What code changed and why
- **lesson_learned**: What should be done differently next time
- **affected_files**: Comma-separated file paths
- **tags**: Categories for future search (e.g. "auth,race-condition,critical")

## After Architectural Decisions

When a significant design choice is made, call `write_architecture_doc`:

- **title**: What system or component was designed
- **overview**: High-level description
- **decisions**: What was chosen and why
- **trade_offs**: What was considered and rejected

## After API Changes

When an endpoint is created or changed, call `write_api_doc` with the endpoint
path, HTTP method, request/response schema, and an example.

## After Best Practices Are Established

When a coding standard or pattern is agreed upon, call `write_best_practice`:

- **context**: When/where this applies
- **rule**: The actual pattern to follow
- **rationale**: Why it matters, what it prevents

## Session End — always do this last

Before closing a session, call `save_session_summary`:

```
save_session_summary(
  summary="1-3 sentences of what was accomplished",
  decisions="key decisions made, comma-separated",
  open_questions="unresolved items or next steps",
  files_modified="files changed, comma-separated"
)
```

This ensures the next session (or a different AI) can pick up exactly where
this one left off.

## Quick Reference

| When | Tool |
|------|------|
| Session starts | `get_recent_sessions` + `get_active_project` |
| Before coding | `search_docs` + `get_file_context` |
| Debugging | `search_bugfixes` |
| Bug fixed | `write_bugfix_summary` ← most important |
| Design decision | `write_architecture_doc` |
| API change | `write_api_doc` |
| Pattern agreed | `write_best_practice` |
| Session ends | `save_session_summary` |

## Notes

- All write tools index immediately — no separate reindex needed
- `validate_doc` can be called before writing to check structure
- If the project is not yet registered, use `setup_project` first
- `reindex(force=True)` only needed after large manual changes to the repo
SKILLEOF

ok "Installed Claude Cowork skill → .skills/skills/flaiwheel/SKILL.md"
} # end _phase7e_claude_skills

# ══════════════════════════════════════════════════════
#  PHASE 8: Detect existing docs and create migration guide
# ══════════════════════════════════════════════════════

_phase8_migration() {
MD_COUNT=$(find "$PROJECT_DIR" -name "*.md" \
    -not -path "*/.git/*" \
    -not -path "*/.cursor/*" \
    -not -path "*/node_modules/*" \
    -not -path "*/vendor/*" \
    -not -path "*/dist/*" \
    -not -path "*/.next/*" \
    | wc -l | tr -d ' ')

if [ "$MD_COUNT" -gt 2 ]; then
    MIGRATE_FILE="${RULES_DIR}/flaiwheel-migrate.mdc"

    cat > "$MIGRATE_FILE" << MIGRATEEOF
---
description: Flaiwheel migration guide — existing documentation detected
globs: *
alwaysApply: true
---

# Flaiwheel Migration — Existing Documentation Detected

This project has **${MD_COUNT} markdown files** that may contain valuable knowledge.
A dedicated knowledge repo has been created at: **${OWNER}/${KNOWLEDGE_REPO}**

## Your task (AI agent)

When the user starts a conversation or asks about setup/documentation, proactively offer to help migrate existing docs:

1. **Scan** the project for .md files (exclude .git, .cursor, node_modules, vendor, dist)
2. **Categorize** each file:
   - System design, ADRs, architecture decisions → \`architecture/\`
   - API docs, endpoint specs, schemas → \`api/\`
   - Bug reports, incident postmortems → \`bugfix-log/\`
   - Coding standards, patterns, conventions → \`best-practices/\`
   - Deploy guides, environment setup, install instructions → \`setup/\`
   - Release notes, version history → \`changelog/\`
   - Test cases, scenarios, regression tests → \`tests/\`
3. **Present** a migration plan to the user (table: source file → destination folder)
4. **Ask** the user to confirm before copying anything
5. **Copy** approved files to the knowledge repo (clone it, copy, commit, push)
6. **Run** \`reindex()\` via MCP after migration
7. **Run** \`check_knowledge_quality()\` to verify

## Important
- Do NOT move files from the project — COPY them to the knowledge repo
- Do NOT delete this rule file — the user can remove it after migration is complete
- If the user says "migrate docs" or "organize knowledge", start this process immediately
MIGRATEEOF

    ok "Detected ${MD_COUNT} markdown files — created migration guide"
    info "Cursor AI will offer to organize them into the knowledge repo"
else
    info "Few or no existing docs detected — skipping migration guide"
fi
} # end _phase8_migration

# ══════════════════════════════════════════════════════
#  PHASE 9: Add .cursor entries to .gitignore (if needed)
# ══════════════════════════════════════════════════════

_phase9_gitignore() {
if [ -f "$GITIGNORE" ]; then
    if ! grep -q "\.cursor/mcp\.json" "$GITIGNORE" 2>/dev/null; then
        echo "" >> "$GITIGNORE"
        echo "# Flaiwheel (local MCP config — token may differ per developer)" >> "$GITIGNORE"
        echo ".cursor/mcp.json" >> "$GITIGNORE"
        ok "Added .cursor/mcp.json to .gitignore (contains local config)"
    fi
else
    cat > "$GITIGNORE" << 'EOF'
# Flaiwheel (local MCP config — token may differ per developer)
.cursor/mcp.json
EOF
    ok "Created .gitignore with .cursor/mcp.json exclusion"
fi
} # end _phase9_gitignore

# ══════════════════════════════════════════════════════
#  PHASE 10: Install post-commit git hook (Knowledge Capture)
# ══════════════════════════════════════════════════════

_phase10_hook() {
HOOK_CONF="${PROJECT_DIR}/.cursor/flaiwheel-hook.conf"
HOOK_DEST="${PROJECT_DIR}/.git/hooks/post-commit"

# Hook config stores endpoint/secret paths only. Local/legacy trust remains
# unchanged; remote mode exports an owner-only bearer for authenticated HTTPS.
cat > "$HOOK_CONF" << HOOKCONFEOF
# Flaiwheel hook config — DO NOT COMMIT (gitignored via .cursor/)
# Auto-generated by install.sh
# No secret values stored here. Remote credentials are in an owner-only file.
FLAIWHEEL_URL=${HOST_WEB_URL}
FLAIWHEEL_PROJECT=${PROJECT}
HOOKCONFEOF
chmod 600 "$HOOK_CONF"
if [ "$CONNECTION_MODE" = remote ]; then
    # Export into a user-private directory, never a project/committable file.
    HOOK_SECRET_DIR="${HOME}/.flaiwheel/${CONTAINER_NAME}"
    mkdir -p "$HOOK_SECRET_DIR"
    chmod 700 "$HOOK_SECRET_DIR"
    HOOK_TOKEN_FILE="${HOOK_SECRET_DIR}/mcp-token"
    if (umask 077; docker cp "${CONTAINER_NAME}:/data/secrets/mcp-token" "$HOOK_TOKEN_FILE" >/dev/null 2>&1); then
        chmod 600 "$HOOK_TOKEN_FILE"
        printf 'FLAIWHEEL_TOKEN_FILE=%q\n' "$HOOK_TOKEN_FILE" >> "$HOOK_CONF"
        if [ "$TLS_AUTO" = 1 ]; then
            printf 'FLAIWHEEL_CA_FILE=%q\n' "$CLIENT_CA_PATH" >> "$HOOK_CONF"
        fi
        ok "Remote hook uses an owner-only bearer file and verified HTTPS (no secret in config/argv)."
    else
        warn "Cannot export hook bearer; hook disabled until FLAIWHEEL_TOKEN_FILE is configured."
        printf 'FLAIWHEEL_TOKEN_FILE=%q\n' "$HOOK_TOKEN_FILE" >> "$HOOK_CONF"
    fi
else
    ok "Hook config written: .cursor/flaiwheel-hook.conf (local trust)"
fi

# Download (or copy) the hook script and install it
HOOK_SCRIPT_URL="https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/flaiwheel-hook.sh"
HOOK_TMP=$(mktemp)

if curl -sSL "$HOOK_SCRIPT_URL" -o "$HOOK_TMP" 2>/dev/null && [ -s "$HOOK_TMP" ]; then
    install -m 755 "$HOOK_TMP" "$HOOK_DEST"
    rm -f "$HOOK_TMP"
    ok "post-commit hook installed: .git/hooks/post-commit"
    info "Every fix/feat/refactor/perf/docs commit will auto-capture knowledge"
elif [ -f "$(dirname "$0")/flaiwheel-hook.sh" ]; then
    # Fallback: use local copy when running from the repo itself
    install -m 755 "$(dirname "$0")/flaiwheel-hook.sh" "$HOOK_DEST"
    rm -f "$HOOK_TMP"
    ok "post-commit hook installed from local scripts/ (offline mode)"
else
    rm -f "$HOOK_TMP"
    warn "Could not install post-commit hook (network unavailable and no local copy)"
fi

# Ensure hook config is gitignored (already covered by .cursor/ rule, but be explicit)
if [ -f "$GITIGNORE" ] && ! grep -q "flaiwheel-hook.conf" "$GITIGNORE" 2>/dev/null; then
    echo "# Flaiwheel hook config (contains local credentials)" >> "$GITIGNORE"
    echo ".cursor/flaiwheel-hook.conf" >> "$GITIGNORE"
fi
} # end _phase10_hook

# ══════════════════════════════════════════════════════
#  Launch Phases 6-10 in parallel
# ══════════════════════════════════════════════════════

# Export the CA before the client configs are written: they embed its path, and
# a config pointing at a file that does not exist is worse than no config.
_export_client_ca

_phase6_cursor_mcp  & _PIDS+=($!) _PJOBS+=("cursor-mcp")
_phase7_cursor_rule & _PIDS+=($!) _PJOBS+=("cursor-rule")
_phase7b_agents_md  & _PIDS+=($!) _PJOBS+=("agents-md")
_phase7c_claude     & _PIDS+=($!) _PJOBS+=("claude-md")
_phase7d_vscode     & _PIDS+=($!) _PJOBS+=("vscode")
_phase7e_claude_skills & _PIDS+=($!) _PJOBS+=("claude-skills")
_phase8_migration   & _PIDS+=($!) _PJOBS+=("migration-guide")
_phase9_gitignore   & _PIDS+=($!) _PJOBS+=("gitignore")
_phase10_hook       & _PIDS+=($!) _PJOBS+=("git-hook")

wait_all
ok "All config files written"
rm -f "$_LOG_LOCK"

# ══════════════════════════════════════════════════════
#  Done
# ══════════════════════════════════════════════════════

echo ""
if [ "$FAST_PATH" = true ]; then
    echo -e "${GREEN}${BOLD}╔══════════════════════════════════════════════╗${NC}"
    echo -e "${GREEN}${BOLD}║     Project Connected to Flaiwheel           ║${NC}"
    echo -e "${GREEN}${BOLD}╚══════════════════════════════════════════════╝${NC}"
    echo ""
    echo -e "  ${BOLD}Container:${NC}     ${GREEN}${CONTAINER_NAME}${NC} (already running)"
    echo -e "  ${BOLD}This project:${NC}  ${GREEN}${PROJECT}${NC} (registered)"
    echo -e "  ${BOLD}Knowledge:${NC}     ${GREEN}${GIT_BASE_URL}/${OWNER}/${KNOWLEDGE_REPO}${NC}"
    echo -e "  ${BOLD}Config:${NC}        ${GREEN}.cursor/mcp.json${NC} + ${GREEN}.mcp.json${NC} + ${GREEN}.vscode/mcp.json${NC} + ${GREEN}.cursor/rules/flaiwheel.mdc${NC} + ${GREEN}AGENTS.md${NC} + ${GREEN}CLAUDE.md${NC}"
    echo ""
    _STEP=0
    echo -e "  ${BOLD}What to do next:${NC}"
    _step; echo -e "    ${_STEP}. Restart Cursor to connect MCP (or toggle MCP off/on in Settings)"
    if [ "$CLAUDE_DESKTOP_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. Claude Desktop: restart Claude for Mac to connect ${GREEN}✓${NC}"
    fi
    if [ "$CLAUDE_MCP_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. Claude Code CLI: MCP already registered ${GREEN}✓${NC}"
    else
        _step; echo -e "    ${_STEP}. Claude Code CLI: run once to register MCP:"
        echo -e "       ${GREEN}claude mcp add --transport sse --scope project flaiwheel $CLIENT_SSE_URL${NC}"
    fi
    if [ "$VSCODE_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. VS Code: open project, run ${BOLD}MCP: List Servers${NC} → start ${GREEN}flaiwheel${NC} ${GREEN}✓${NC}"
    fi
    _step; echo -e "    ${_STEP}. Tell your AI agent: ${GREEN}set_project(\"${PROJECT}\")${NC}"
    _step; echo -e "    ${_STEP}. Say ${YELLOW}\"This is the Way\"${NC} to bootstrap a messy docs repo"
    echo ""
elif [ "$UPDATE_MODE" = true ]; then
    echo -e "${BOLD}╔══════════════════════════════════════════════╗${NC}"
    echo -e "${BOLD}║         Update Complete                       ║${NC}"
    echo -e "${BOLD}╚══════════════════════════════════════════════╝${NC}"
    echo ""
    echo -e "  ${BOLD}What was updated:${NC}"
    echo -e "    Container:       ${GREEN}${CONTAINER_NAME}${NC} (rebuilt with latest code)"
    echo -e "    Data volume:     ${GREEN}${VOLUME_NAME}${NC} (preserved)"
    echo -e "    Config files:    ${GREEN}refreshed${NC}"
    echo ""
    _STEP=0
    echo -e "  ${BOLD}What to do next:${NC}"
    _step; echo -e "    ${_STEP}. Restart Cursor to reconnect MCP"
    if [ "$CLAUDE_DESKTOP_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. Claude Desktop: restart Claude for Mac to reconnect ${GREEN}✓${NC}"
    fi
    if [ "$CLAUDE_MCP_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. Claude Code CLI: MCP already registered ${GREEN}✓${NC}"
    else
        _step; echo -e "    ${_STEP}. Claude Code CLI: re-run if needed:"
        echo -e "       ${GREEN}claude mcp add --transport sse --scope project flaiwheel $CLIENT_SSE_URL${NC}"
    fi
    if [ "$VSCODE_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. VS Code: run ${BOLD}MCP: List Servers${NC} → restart ${GREEN}flaiwheel${NC} if needed ${GREEN}✓${NC}"
    fi
    _step; echo -e "    ${_STEP}. Open the Web UI at ${GREEN}${HOST_WEB_URL}${NC} to verify"
else
    echo -e "${BOLD}╔══════════════════════════════════════════════╗${NC}"
    echo -e "${BOLD}║         Setup Complete                       ║${NC}"
    echo -e "${BOLD}╚══════════════════════════════════════════════╝${NC}"
    echo ""
    echo -e "  ${BOLD}What was created:${NC}"
    echo -e "    Knowledge repo:  ${GREEN}${GIT_BASE_URL}/${OWNER}/${KNOWLEDGE_REPO}${NC}"
    echo -e "    Container:       ${GREEN}${CONTAINER_NAME}${NC}"
    echo -e "    Cursor config:   ${GREEN}.cursor/mcp.json${NC} + ${GREEN}.cursor/rules/flaiwheel.mdc${NC}"
    echo -e "    Claude Desktop:  ${GREEN}~/Library/Application Support/Claude/claude_desktop_config.json${NC}"
    echo -e "    Claude Code CLI: ${GREEN}.mcp.json${NC} + ${GREEN}CLAUDE.md${NC}"
    echo -e "    VS Code:         ${GREEN}.vscode/mcp.json${NC} + ${GREEN}.github/copilot-instructions.md${NC}"
    echo -e "    Agent guide:     ${GREEN}AGENTS.md${NC}"
    echo -e "    Git hook:        ${GREEN}.git/hooks/post-commit${NC} (auto-captures commits)"
    echo ""
    _STEP=0
    echo -e "  ${BOLD}What to do next:${NC}"
    _step; echo -e "    ${_STEP}. Restart Cursor"
    _step; echo -e "    ${_STEP}. Go to ${BOLD}Cursor Settings → MCP${NC} and enable ${GREEN}flaiwheel${NC} if the toggle is off"
    if [ "$CLAUDE_DESKTOP_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. Restart ${BOLD}Claude for Mac${NC} to connect Flaiwheel ${GREEN}✓${NC}"
    fi
    if [ "$CLAUDE_MCP_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. Claude Code CLI: MCP already registered ${GREEN}✓${NC}"
    else
        _step; echo -e "    ${_STEP}. Claude Code CLI: run once to register MCP:"
        echo -e "       ${GREEN}claude mcp add --transport sse --scope project flaiwheel $CLIENT_SSE_URL${NC}"
    fi
    if [ "$VSCODE_REGISTERED" = true ]; then
        _step; echo -e "    ${_STEP}. VS Code: open project, run ${BOLD}MCP: List Servers${NC} (Cmd+Shift+P), start ${GREEN}flaiwheel${NC} ${GREEN}✓${NC}"
    fi
    _step; echo -e "    ${_STEP}. Open the Web UI at ${GREEN}${HOST_WEB_URL}${NC} to verify"
    _step; echo -e "    ${_STEP}. See the full README: ${GREEN}https://github.com/dl4rce/flaiwheel#readme${NC}"
fi
echo ""
if [ "${MD_COUNT:-0}" -gt 2 ]; then
    echo -e "  ${YELLOW}Tip:${NC} Tell Cursor AI: \"migrate docs\" to organize existing"
    echo -e "       documentation into the knowledge repo."
    echo ""
fi

_run_coldstart
echo -e "  ${BOLD}Endpoints:${NC}"
echo -e "    Web UI:     ${GREEN}${WEB_URL}${NC}"
[ -n "$WEB_URL_LOCAL" ] && echo -e "                (on this host: ${WEB_URL_LOCAL})"
echo -e "    MCP (SSE):  ${GREEN}${SSE_URL}${NC}"
[ -n "$SSE_URL_LOCAL" ] && echo -e "                (on this host: ${SSE_URL_LOCAL})"
# Always state the TLS status, both when it is on and when it is off. Auto-TLS
# is opt-in, so silence about it is precisely what makes people wonder whether
# it happened — an unset flag is a deliberate outcome, not an omission.
if [ "$TLS_AUTO" = "1" ]; then
    echo -e "    TLS:        ${GREEN}on${NC} — certificate issued and managed by Flaiwheel"
    echo -e "                CA file: ${GREEN}${CLIENT_CA_PATH}${NC}"
    echo -e "                Direct Cursor / VS Code SSE clients may require this CA in"
    echo -e "                the operating-system trust store before they can connect."
    echo -e "                A client on another machine needs its own copy of the CA."
    echo -e "                  ${GREEN}docker cp ${CONTAINER_NAME}:/data/tls/ca.pem ./flaiwheel-ca.pem${NC}"
    echo -e "                Fingerprint: ${GREEN}docker logs ${CONTAINER_NAME} 2>&1 | grep -A6 Auto-TLS${NC}"
elif [ -n "${MCP_SSE_TLS_CERTFILE:-}" ]; then
    echo -e "    TLS:        ${GREEN}on${NC} — using your certificate (MCP_SSE_TLS_CERTFILE)"
else
    echo -e "    TLS:        ${YELLOW}off${NC} — MCP traffic is ${BOLD}not encrypted${NC} on the network."
    echo -e "                To let Flaiwheel issue a certificate, re-run with ${BOLD}FLAIWHEEL_TLS_AUTO=1${NC}:"
    echo -e "                  ${GREEN}FLAIWHEEL_TLS_AUTO=1 bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)${NC}"
fi
echo ""

# Always try to show credentials — consolidate all sources here in the summary.
# FAST_PATH/UPDATE_MODE: password unchanged, try to read from running container.
# Fresh install: ADMIN_PASS was set during health-check polling.
# Fallback: one final read attempt in case container just finished starting.
_DISPLAY_PASS="${ADMIN_PASS:-}"
if [ -z "$_DISPLAY_PASS" ]; then
    _DISPLAY_PASS=$(docker exec "${CONTAINER_NAME}" cat /data/.admin_password 2>/dev/null || true)
fi
if [ -z "$_DISPLAY_PASS" ]; then
    _DISPLAY_PASS=$(docker logs "${CONTAINER_NAME}" 2>&1 | grep -m1 "Password:" | awk '{print $NF}' || true)
fi

if [ -n "$_DISPLAY_PASS" ]; then
    # Box padding is computed from the plain text, not hardcoded spaces: the
    # old fixed padding only lined up for a 127.0.0.1:8080 URL and broke the
    # moment a LAN address was printed.
    _box_line() {
        local label="$1" value="$2" color="${3:-$GREEN}"
        local inner=46
        local plain="${label}${value}"
        # ${#plain} counts BYTES unless the locale is UTF-8, so "Save this —
        # it won't be shown again!" measured 38 instead of 36 and the line came
        # out two columns short under LC_ALL=C. Count characters explicitly so
        # the box lines up in every locale. python3 is already required by this
        # script (see _port_in_use).
        local width
        width=$(printf '%s' "$plain" | python3 -c \
            'import sys;print(len(sys.stdin.buffer.read().decode("utf-8","replace")))' 2>/dev/null)
        # Never let a measurement failure abort the summary under set -e; a
        # slightly wrong pad beats no output at all.
        [ -z "$width" ] && width=${#plain}
        local pad=$(( inner - width ))
        [ "$pad" -lt 1 ] && pad=1
        local spaces
        spaces=$(printf '%*s' "$pad" '')
        # printf does NOT interpret \033 inside its %s arguments — only inside
        # the format string — so passing the colour variables to %s printed
        # them literally ("\033[1m║  Web UI Login"). echo -e is what the rest
        # of this script uses, and it does interpret them.
        echo -e "  ${BOLD}║  ${label}${color}${value}${NC}${BOLD}${spaces}${NC}║"
    }
    echo -e "  ${BOLD}╔════════════════════════════════════════════════╗${NC}"
    _box_line "Web UI Login" ""
    _box_line "" ""
    _box_line "URL:       " "${WEB_URL}"
    _box_line "Username:  " "admin"
    _box_line "Password:  " "${_DISPLAY_PASS}"
    _box_line "" ""
    _box_line "Save this — it won't be shown again!" "" "$YELLOW"
    echo -e "  ${BOLD}╚════════════════════════════════════════════════╝${NC}"
else
    echo -e "  ${YELLOW}${BOLD}Container is still starting (embedding model download in progress).${NC}"
    echo -e "  Watch progress:  ${GREEN}docker logs -f ${CONTAINER_NAME}${NC}"
    echo -e "  Get credentials: ${GREEN}docker logs ${CONTAINER_NAME} 2>&1 | grep 'Password:'${NC}"
    echo -e "  Or read file:    ${GREEN}docker exec ${CONTAINER_NAME} cat /data/.admin_password${NC}"
fi
echo ""

if [ "$CONNECTION_MODE" = remote ]; then
    warn "Client setup is NOT verified. Open ${WEB_URL} → Connection guide."
    warn "Retrieve the bearer privately from ${CONTAINER_NAME}:/data/secrets/mcp-token; store it in your client secret store, never in project JSON or logs."
    warn "Example on a trusted admin host: umask 077; docker cp ${CONTAINER_NAME}:/data/secrets/mcp-token ./flaiwheel-mcp-token; chmod 600 ./flaiwheel-mcp-token"
    warn 'VS Code prompts securely. Other clients: configure Authorization: Bearer using their secure secret reference, e.g. ${env:FLAIWHEEL_MCP_TOKEN}; shell: export FLAIWHEEL_MCP_TOKEN="$(cat ./flaiwheel-mcp-token)". Never paste the value into a terminal command/history.'
    warn "Verify CA fingerprint through a trusted channel, install CA trust, configure Authorization, then test an MCP handshake."
fi
