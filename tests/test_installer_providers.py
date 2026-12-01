"""Execute installer provider helpers with fake CLIs; no provider/network required."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import shutil
import uuid

import pytest

INSTALLER = Path(__file__).resolve().parents[1] / "scripts" / "install.sh"
SOURCE = INSTALLER.read_text()
HELPERS = SOURCE.split("_parse_project_remote() {", 1)[1].split(
    "# ── Cold-Start functions", 1
)[0]
HELPERS = "_parse_project_remote() {" + HELPERS
PRELUDE = 'fail() { echo "$1" >&2; exit 1; }; set -e; exec 3>&2\n' + HELPERS


def shell(body, env=None):
    variables = {k: v for k, v in os.environ.items() if not k.startswith("FLAIWHEEL_GIT_") and k not in ("GITLAB_TOKEN", "GITLAB_ACCESS_TOKEN", "OAUTH_TOKEN")}
    variables.update(env or {})
    return subprocess.run(
        ["bash", "-c", PRELUDE + "\n" + body],
        env=variables, capture_output=True, text=True,
    )


@pytest.mark.parametrize(
    "remote,provider,expected",
    [
        ("git@github.com:team/app.git", "auto", "github|github.com|team|app"),
        ("https://github.com/team/app", "auto", "github|github.com|team|app"),
        ("git@gitlab.com:team/sub/app.git", "auto", "gitlab|gitlab.com|team/sub|app"),
        ("https://gitlab.example/team/sub/app.git", "gitlab", "gitlab|gitlab.example|team/sub|app"),
        ("ssh://git@gitlab.example:2222/team/sub/app.git", "gitlab", "gitlab|gitlab.example|team/sub|app"),
        ("https://gitlab.example:8443/team/app.git", "gitlab", "gitlab|gitlab.example:8443|team|app"),
    ],
)
def test_remote_detection(remote, provider, expected):
    result = shell(
        f'_parse_project_remote "{remote}"; printf "%s|%s|%s|%s" "$GIT_PROVIDER" "$GIT_HOST" "$OWNER" "$REPO_NAME"',
        {"FLAIWHEEL_GIT_PROVIDER": provider},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == expected


@pytest.mark.parametrize(
    "remote,provider",
    [
        ("https://unknown.example/team/app.git", "auto"),
        ("https://github.com/team/app.git", "gitlab"),
        ("https://gitlab.com/team/app.git", "github"),
        ("https://gitlab.com/team/app.git", "bogus"),
        ("https://secret@gitlab.com/team/app.git", "auto"),
        ("file:///team/app.git", "auto"),
        ("https://gitlab.com/team/../app.git", "auto"),
    ],
)
def test_remote_refuses_ambiguous_or_unsafe_input(remote, provider):
    result = shell(f'_parse_project_remote "{remote}"', {"FLAIWHEEL_GIT_PROVIDER": provider})
    assert result.returncode != 0


@pytest.mark.parametrize("provider,host", [("gitlab", "gitlab.example"), ("github", "github.com")])
def test_auth_is_provider_and_host_scoped(provider, host):
    result = shell(
        '''
        gh() { printf 'gh:%s\\n' "$*" >&3; echo github-secret; }
        glab() {
            printf 'glab:%s\\n' "$*" >&3
            case "$*" in
                "auth status --hostname "*) return 0 ;;
                "config get token --host "*) echo gitlab-secret ;;
                *) return 1 ;;
            esac
        }
        _ensure_github_auth() { gh auth status --hostname "$GIT_HOST" >/dev/null; }
        _parse_project_remote "https://''' + host + '''/team/app.git"
        _ensure_provider_auth
        printf '%s' "$GIT_TOKEN"
        ''', {"FLAIWHEEL_GIT_PROVIDER": provider, "GH_TOKEN": "unrelated-github-secret"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"{provider}-secret"
    assert (f"auth token --hostname {host}" if provider == "github" else f"config get token --host {host}") in result.stderr
    assert ("gh:" if provider == "gitlab" else "glab:") not in result.stderr


def test_gitlab_nested_namespace_lookup_and_private_creation():
    result = shell('''
        glab() {
            printf '%s\\n' "$*" >&3
            case "$*" in
                *"--jq"*) return 1 ;;
                *" user") echo '{"username":"alice"}' ;;
                *"groups/"*) echo '{"id":42}' ;;
            esac
        }
        _parse_project_remote https://gitlab.example/team/sub/app.git
        PROJECT=app KNOWLEDGE_REPO=app-knowledge
        _repo_exists
        _create_knowledge_repo
        ''', {"FLAIWHEEL_GIT_PROVIDER": "gitlab"})
    assert result.returncode == 0, result.stderr
    assert "projects/team%2Fsub%2Fapp-knowledge" in result.stderr
    assert "groups/team%2Fsub" in result.stderr
    assert "--hostname gitlab.example --method POST projects" in result.stderr
    for argument in ("namespace_id=42", "visibility=private"):
        assert argument in result.stderr


def test_gitlab_personal_namespace_does_not_require_group_lookup():
    result = shell('''
        glab() {
            printf '%s\\n' "$*" >&3
            case "$*" in *"--jq"*) return 1 ;;
                *" user") echo '{"username":"alice"}' ;; esac
        }
        _parse_project_remote https://gitlab.com/alice/app.git
        PROJECT=app KNOWLEDGE_REPO=app-knowledge
        _create_knowledge_repo
        ''')
    assert result.returncode == 0, result.stderr
    assert "default_branch=" not in result.stderr
    assert "groups/" not in result.stderr
    assert "--method POST projects" in result.stderr
    assert "namespace_id=" not in result.stderr


def test_git_credentials_are_host_scoped_and_not_in_clone_remote():
    result = shell('''
        git() { printf '%s\\n' "$@"; env | grep '^GIT_CONFIG_' >&3; }
        _parse_project_remote https://gitlab.com/team/sub/app.git
        GIT_TOKEN=gitlab-secret
        _provider_git clone https://gitlab.com/team/sub/app-knowledge.git target
        ''', {"GH_TOKEN": "github-secret"})
    assert result.returncode == 0, result.stderr
    assert "GIT_CONFIG_KEY_2=credential.helper" in result.stderr
    assert "GIT_CONFIG_VALUE_2=\n" in result.stderr
    assert "GIT_CONFIG_KEY_1=http.followRedirects" in result.stderr
    assert "GIT_CONFIG_VALUE_1=false" in result.stderr
    assert "Authorization" not in result.stdout
    assert "GIT_CONFIG_KEY_0=http.https://gitlab.com/team/sub/app-knowledge.git.extraHeader" in result.stderr
    assert "GIT_CONFIG_VALUE_0=Authorization: Basic " in result.stderr
    assert "https://gitlab.com/team/sub/app-knowledge.git\ntarget" in result.stdout
    assert "github-secret" not in result.stdout
    assert "gitlab-secret@" not in result.stdout


def test_coldstart_uses_selected_host_and_provider_credentials():
    coldstart = "_run_coldstart() {" + SOURCE.split("_run_coldstart() {", 1)[1].split("\n}\n", 1)[0] + "\n}"
    result = shell(coldstart + '''
        info() { :; }; ok() { :; }; warn() { :; }
        docker() {
            case "$*" in *"test -"*) return 1 ;; esac
            printf '%s\\n' "$*" >&3
            env | grep '^GIT_CONFIG_' >&3
        }
        _do_coldstart_analysis() { echo analyzed; }
        _parse_project_remote https://gitlab.example/team/sub/app.git
        PROJECT=app CONTAINER_NAME=flaiwheel-app GIT_TOKEN=gitlab-secret _COLDSTART_ANSWER=y
        _run_coldstart
        ''', {"FLAIWHEEL_GIT_PROVIDER": "gitlab", "GH_TOKEN": "github-secret"})
    assert result.returncode == 0, result.stderr
    assert "clone --depth 1 https://gitlab.example/team/sub/app.git /src/app" in result.stderr
    assert "GIT_CONFIG_KEY_0=http.https://gitlab.example/team/sub/app.git.extraHeader" in result.stderr
    assert "GIT_CONFIG_VALUE_1=false" in result.stderr
    command = next(line for line in result.stderr.splitlines() if "clone --depth" in line)
    assert "Authorization" not in command
    assert "gitlab-secret" not in command
    assert "-e GIT_CONFIG_VALUE_0 " in command
    assert "github-secret" not in result.stderr
    assert "analyzed" in result.stdout


def test_registration_and_update_keep_provider_contract():
    assert SOURCE.count('\\"git_provider\\": \\"${GIT_PROVIDER}\\"') == 2
    assert SOURCE.count('\\"git_username\\": \\"${GIT_USERNAME}\\"') == 2
    assert '-e MCP_GIT_PROVIDER="$git_provider"' in SOURCE
    assert '"${OLD_GIT_TOKEN:-}"' in SOURCE
    assert '"${OLD_GIT_PROVIDER:-auto}"' in SOURCE
    # Provider and username remain in carried MCP settings on update.
    exclusion = next(line for line in SOURCE.splitlines() if "grep -vE '^MCP_(GIT_REPO_URL" in line)
    assert "GIT_PROVIDER" not in exclusion
    assert "GIT_USERNAME" not in exclusion
    assert 'CLONE_URL="$FLAIWHEEL_REPO"' in SOURCE
    assert 'https://github.com/${OWNER}' not in SOURCE


@pytest.mark.parametrize("updating", [False, True])
def test_container_provider_and_update_credentials(updating):
    start = "start_container() {" + SOURCE.split("start_container() {", 1)[1].split("\n    }\n", 1)[0] + "\n}"
    inherited = "MCP_GIT_PROVIDER=gitlab\nMCP_GIT_USERNAME=deploy-user" if updating else ""
    result = shell(start + '''
        docker() { printf '%s\\n' "$@"; }
        GIT_PROVIDER=github GIT_TOKEN=current-project-token
        KNOWLEDGE_REPO_URL=https://github.com/current/app-knowledge.git
        CONTAINER_NAME=flaiwheel-app TLS_AUTO=0
        WEB_BIND=127.0.0.1 WEB_PORT=8080 SSE_BIND=127.0.0.1 SSE_PORT=8081
        VOLUME_NAME=data DOCS_VOLUME_NAME=docs IMAGE_NAME=flaiwheel:latest
        ''' + f"OLD_MCP_ENV='{inherited}'\n" + (
            'start_container https://gitlab.example/old/knowledge.git true "" old-gitlab-token gitlab deploy-user'
            if updating else "start_container"
        ))
    assert result.returncode == 0, result.stderr
    args = result.stdout.splitlines()
    providers = [arg for arg in args if arg.startswith("MCP_GIT_PROVIDER=")]
    assert providers[-1] == ("MCP_GIT_PROVIDER=gitlab" if updating else "MCP_GIT_PROVIDER=github")
    assert ("MCP_GIT_TOKEN=old-gitlab-token" if updating else "MCP_GIT_TOKEN=current-project-token") in args
    if updating:
        assert "MCP_GIT_USERNAME=deploy-user" in args
        assert "MCP_GIT_REPO_URL=https://gitlab.example/old/knowledge.git" in args


@pytest.mark.parametrize("old_provider,old_token", [("auto", "github-secret"), ("auto", ""), ("github", "github-secret")])
def test_legacy_update_never_pairs_old_token_with_new_provider(old_provider, old_token):
    start = "start_container() {" + SOURCE.split("start_container() {", 1)[1].split("\n    }\n", 1)[0] + "\n}"
    result = shell(start + '''
        docker() { printf '%s\\n' "$@"; }
        GIT_PROVIDER=gitlab GIT_USERNAME=oauth2 GIT_TOKEN=new-gitlab-secret
        KNOWLEDGE_REPO_URL=https://gitlab.com/new/app.git TLS_AUTO=0
        ''' + f'start_container https://github.com/old/knowledge.git true "" "{old_token}" "{old_provider}" ""')
    assert result.returncode == 0, result.stderr
    args = result.stdout.splitlines()
    assert f"MCP_GIT_PROVIDER={old_provider}" in args
    assert f"MCP_GIT_TOKEN={old_token}" in args
    assert "MCP_GIT_PROVIDER=gitlab" not in args
    assert "MCP_GIT_TOKEN=new-gitlab-secret" not in args


def test_provider_git_rejects_foreign_clone_host():
    result = shell('''
        git() { echo should-not-run; }
        _parse_project_remote https://gitlab.com/team/app.git
        GIT_TOKEN=secret
        _provider_git clone https://github.com/team/app.git target
        ''')
    assert result.returncode != 0
    assert "should-not-run" not in result.stdout


def test_provider_push_uses_origin_repo_scope_without_secret_arguments():
    result = shell('''
        git() {
            if [ "$1" = remote ]; then
                echo https://gitlab.com/team/sub/app-knowledge.git
            else
                printf '%s\\n' "$@"
                env | grep '^GIT_CONFIG_' >&3
            fi
        }
        _parse_project_remote https://gitlab.com/team/sub/app.git
        GIT_TOKEN=gitlab-secret
        _provider_git push origin main
        ''')
    assert result.returncode == 0, result.stderr
    assert result.stdout == "push\norigin\nmain\n"
    assert "GIT_CONFIG_KEY_0=http.https://gitlab.com/team/sub/app-knowledge.git.extraHeader" in result.stderr
    assert "GIT_CONFIG_VALUE_1=false" in result.stderr
    assert "GIT_CONFIG_KEY_2=credential.helper" in result.stderr


@pytest.mark.parametrize("remote_branch", ["master", "trunk"])
def test_initialization_creates_main_despite_user_and_remote_defaults(remote_branch):
    # Keep disposable Git repositories inside the workspace, never /tmp.
    work = INSTALLER.parents[1] / (".installer-branch-test-" + uuid.uuid4().hex)
    work.mkdir()
    try:
        result = shell('''
            cd "$BRANCH_TEST_DIR"
            export GIT_CONFIG_GLOBAL="$PWD/gitconfig" GIT_CONFIG_NOSYSTEM=1
            export GIT_AUTHOR_NAME=Installer GIT_AUTHOR_EMAIL=installer@example.test
            export GIT_COMMITTER_NAME=Installer GIT_COMMITTER_EMAIL=installer@example.test
            git config --global init.defaultBranch trunk
            git init --bare --initial-branch="$REMOTE_BRANCH" remote.git
            git clone remote.git clone
            cd clone
            test "$(git config --global init.defaultBranch)" = trunk
            test "$(git symbolic-ref --short HEAD)" = "$REMOTE_BRANCH"
            mkdir architecture api bugfix-log best-practices setup changelog tests
            printf 'Knowledge base\\n' > README.md
            printf 'Tools\\n' > FLAIWHEEL_TOOLS.md
            _provider_git() { git "$@"; }
            _initialize_knowledge_repo
            test "$(git symbolic-ref --short HEAD)" = main
            test "$(git rev-parse --abbrev-ref main@{upstream})" = origin/main
            test "$(git rev-parse HEAD)" = "$(git --git-dir=../remote.git rev-parse refs/heads/main)"
            test "$(git --git-dir=../remote.git for-each-ref --format='%(refname)')" = refs/heads/main
            ''', {"BRANCH_TEST_DIR": str(work), "REMOTE_BRANCH": remote_branch})
        assert result.returncode == 0, result.stdout + result.stderr
        assert '_initialize_knowledge_repo || fail ' in SOURCE
    finally:
        shutil.rmtree(work)


@pytest.mark.parametrize("tokens,expected", [
    ({"GITLAB_TOKEN": "primary", "GITLAB_ACCESS_TOKEN": "access", "OAUTH_TOKEN": "oauth"}, "primary"),
    ({"GITLAB_ACCESS_TOKEN": "access", "OAUTH_TOKEN": "oauth"}, "access"),
    ({"OAUTH_TOKEN": "oauth"}, "oauth"),
])
def test_gitlab_environment_tokens_match_glab_precedence(tokens, expected):
    result = shell('''
        glab() {
            case "$*" in "auth status --hostname gitlab.example") return 0 ;; esac
            echo unexpected-command >&3; return 1
        }
        _parse_project_remote https://gitlab.example/team/app.git
        _ensure_provider_auth
        printf '%s' "$GIT_TOKEN"
        ''', {"FLAIWHEEL_GIT_PROVIDER": "gitlab", "GH_TOKEN": "github-secret", **tokens})
    assert result.returncode == 0, result.stderr
    assert result.stdout == expected
    assert "unexpected-command" not in result.stderr
