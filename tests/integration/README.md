# Local GitLab integration regression

Opt-in only; ordinary pytest runs skip these tests. Requires Docker running with
at least 6 GiB RAM available (8 GiB recommended), approximately 10 GiB disk, Git,
and the existing Flaiwheel development Python environment. The helper inspects
then pulls official GitLab CE `18.6.1-ce.0` with `linux/amd64`; Apple Silicon uses
Docker's amd64 emulation. First startup can take 20 minutes under emulation.

```bash
FLAIWHEEL_GITLAB_INTEGRATION=1 .venv/bin/python -m pytest \
  tests/integration/test_gitlab.py --basetemp=.pytest-gitlab-work -q -s --tb=short
```

The suite creates uniquely named Docker container/volumes, publishes HTTP only
on an ephemeral `127.0.0.1` high port, and never mounts the checkout. It changes no
existing service. A bootstrap administrator API token is created inside **this
new disposable GitLab only** using Rails; API calls then provision nested groups,
two private projects, and short-lived repository-scoped group/project tokens.
Only generated dummy Markdown is pushed. Neither project code nor real tokens
are sent to GitLab or an external provider. The image download is the only
external service required. Git tracing, system/user configuration, credential
helpers, proxy settings, and inherited MCP configuration are isolated for Git
operations. Tokens remain in process memory or the disposable server and are
never printed or written to fixture files.

Coverage: authenticated clone/push/pull, default `oauth2` and explicit username,
explicit GitLab provider for the self-managed loopback host, nested group paths,
two private repositories,
invalid credentials for clone/push/pull, token replacement on an existing clone,
credential-free persistent origin/config, and cross-project token isolation.
The indexer is a dummy object; all Git transport and GitLab authorization are real.

Normal completion or failure removes only the newly created container and
volumes, along with dummy local worktrees. Do not interrupt with SIGKILL: Python
cannot execute fixture cleanup after SIGKILL or host shutdown. If interrupted,
identify the specific `flaiwheel-gitlab-it-*` container printed at startup and
its `-config`, `-logs`, `-data` volumes; remove those exact resources only.
No runtime or installer is changed by this suite. GitLab image cache remains.

## Production two-container E2E (real indexer and installer)

This separate opt-in runs the cached production image, real local embedding
model, and a separate GitLab CE server. It creates a private test CA, validates
GitLab HTTPS on host and Docker network, and installs that CA in the production
container's standard trust store. TLS verification is never disabled.

Requirements: the production image `flaiwheel-gitlab-staging:local` built from
the checkout, an actual `glab` executable, modern Bash, the existing development
Python environment, and Docker with 8 GiB RAM. Model downloads require public
Hugging Face access; only model downloads, never dummy documents, go externally.

```bash
FLAIWHEEL_GITLAB_E2E=1 \
FLAIWHEEL_E2E_GLAB=/absolute/path/to/glab \
FLAIWHEEL_E2E_IMAGE=flaiwheel-gitlab-staging:local \
.venv/bin/python -m pytest tests/integration/test_gitlab_e2e.py \
  --basetemp=.pytest-gitlab-e2e -q -s --tb=short
```

The E2E covers Web project add and explicit indexing, real embedding search,
MCP SSE initialize/discovery/binding/write/search, GitLab API confirmation of
pushed documents, remote API edit and pull/reindex/search, invalid credentials
and token rotation, restart with persisted model/index/project state, and
GitHub-provider configuration coexistence without contacting GitHub. It does
not claim live GitHub transport coverage.

The unmodified installer runs under a PTY from a generated source repository,
using the real glab binary and real Docker/Git subprocesses. Isolated HOME and
helper adapters route canonical `gitlab.test` URLs to loopback HTTPS, preserve
the local checkout version instead of fetching mutable release metadata,
redirect installer scratch allocations into its owned workspace, and provide
macOS advisory locking. No provider API responses are mocked. The harness
asserts no unrelated Flaiwheel service can be selected before allowing installer
execution; the installer uses its normal existing-service registration path.
Only this sandbox's resources are removed, including temporary glab credentials.
Sanitized last-container diagnostics are written to `.gitlab-e2e-diagnostics.log`
for startup/indexing failures; remove after inspection. No production service,
release, repository commit, or real source checkout is modified.
