# Security Policy

## Version guidance

Use the current release and review its changelog before upgrading. The connection
profiles described below are introduced in v3.18 (Unreleased); older releases
and configurations retain their historical behavior. This document does not
establish a maintenance lifetime or support window for a release series.

## Reporting a Vulnerability

**Please do not open public GitHub issues for security vulnerabilities.**

Report security issues by emailing **[security@4rce.com](mailto:security@4rce.com)** (or [info@4rce.com](mailto:info@4rce.com)).

Include:
- A description of the vulnerability and its potential impact
- Steps to reproduce or a proof-of-concept
- Affected version(s)

You will receive an acknowledgement within **48 hours** and a resolution timeline within **7 days**.

## Scope

Flaiwheel runs entirely self-hosted inside a Docker container on your own infrastructure. There is no Flaiwheel cloud backend, no telemetry sent to external servers, and no SaaS component.

**In scope:**
- Vulnerabilities in the Flaiwheel MCP server or Web UI
- Dependency vulnerabilities in `pyproject.toml`
- Docker image security issues
- Authentication/authorization bypass

**Out of scope:**
- Security of the AI agent or IDE you connect to Flaiwheel
- Security of the Git hosting platform (GitHub, GitLab, etc.) you use for knowledge repos
- Findings from automated scanners without proof of exploitability

## Connection security (v3.18)

### Local, remote and legacy are distinct deployment profiles

- **New installer default: `local`.** ENTER selects HTTP Web/MCP with both Docker
  host publications restricted to `127.0.0.1`. Local Web requests are trusted
  without credentials, including Docker bridge peers. This is safe only while
  the host publications are restricted: it is **not** an application-layer
  loopback/peer-IP guard. Manual Docker deployments must use
  `-p 127.0.0.1:8080:8080 -p 127.0.0.1:8081:8081`; do not expose local mode with
  host networking, public publications or a forwarding proxy.
- **Explicit `remote`.** Both Web and MCP serve native HTTPS using the same
  certificate. Web remains on port `8080`, now with `https://`; MCP is
  `https://<host>:8081/sse` unless host ports are remapped. Web UI/API routes
  (including connection metadata, CA download and webhooks) require the shared
  bearer or administrator Basic authentication. The public `/health` probe
  exposes only `status`, `version` and `zombie_count`, never project/Git metrics;
  detailed `/api/health` requires authentication. Every MCP
  route, including SSE message POSTs and reconnects, requires the bearer.
  Loopback, bridge peers and forwarded headers do not bypass remote auth.
- **Raw runtime default: `legacy`.** Unset `MCP_CONNECTION_MODE` preserves the old
  behavior, including legacy Web loopback trust and independently configured
  MCP TLS. It does not imply safe host publications or upgrade an old LAN HTTP
  installation into an authenticated remote service. Review both ports.

Ordinary installer updates preserve existing modes, bindings, configuration and
certificate mounts. They do not silently migrate legacy deployments or
silently downgrade remote to HTTP. Mode changes require an explicit container
recreation with backed-up persistent `/data` and `/docs` and complete deployment
settings; the Web Connection guide is not a mode/TLS toggle. See the
[README migration guide](README.md#3b-connection-profiles-and-remote-deployment).

### Remote TLS and endpoint validation

Remote requires SSE, `MCP_MCP_AUTH_REQUIRED=true`, absolute HTTPS
`MCP_EXTERNAL_WEB_URL` and `MCP_EXTERNAL_MCP_URL`, and native TLS. Select a
persistent generated private CA (`MCP_SSE_TLS_AUTO=true`) or both
`MCP_SSE_TLS_CERTFILE` (full chain) and `MCP_SSE_TLS_KEYFILE`. Incomplete,
unreadable or invalid TLS material fails startup rather than serving HTTP.
Supplied certificates must cover the advertised hostname/IP and be renewed by
the operator. The installer accepts a read-only directory containing
`server.crt` and `server.key`. No public ACME issuance, automatic renewal of
operator certificates or Caddy deployment is provided.

Generated material persists in `/data/tls` (`MCP_SSE_TLS_DIR` override). Keep
private keys owner-only and protect backups. Copy only the public `ca.pem` to
clients through authenticated administrative access. Compare its SHA-256
certificate fingerprint with the server's fingerprint over a separately trusted
channel **before** installing it as a root. The authenticated Connection guide
provides the public CA download and fingerprint, not private keys or the bearer.
Do not bootstrap trust by ignoring a browser certificate warning.

Direct Cursor/Electron and VS Code SSE clients use their operating-system trust
store; an `env` object on a direct SSE server entry does not establish trust.
Stdio adapters such as `mcp-remote` can use `NODE_EXTRA_CA_CERTS` for the child
process. Install trust separately on every client, fully restart the client,
and verify the actual HTTPS endpoint and authenticated MCP handshake. A config
file or exported CA is not proof of readiness. Never disable verification with
`NODE_TLS_REJECT_UNAUTHORIZED=0`, `curl -k` or equivalent overrides.

### Bearer handling

`MCP_MCP_TOKEN_FILE` defaults to `/data/secrets/mcp-token`. The generated shared
bearer persists across restarts in an owned regular `0600` file; symlink paths
and group/world-readable files are rejected. It is an administrator-level
shared credential, not a per-user/read-only authorization system. Never expose
it in URLs, public API/config responses, project JSON, logs or shell history.
Deliver it through authenticated SSH/SCP or a secret manager, retain owner-only
permissions and use supported client secret references or masked prompts.
Revoking a distributed shared token requires coordinating replacement with all
clients; do not assume deleting a local client file revokes access.

Remote post-commit hooks use `FLAIWHEEL_TOKEN_FILE` and optional
`FLAIWHEEL_CA_FILE` for verified HTTPS. The installer exports a private copy to
`$HOME/.flaiwheel/<container-name>/mcp-token`; hook configuration stores paths,
not the bearer. The hook passes credentials through curl configuration on stdin,
not command-line arguments. Protect those files and never enable shell tracing
around secrets. Webhook HMAC is separate from transport authentication: standard
GitHub webhook delivery cannot supply the shared bearer, so use an authenticated
relay or polling rather than opening an unauthenticated exception.

### Host/Origin checks and network boundaries

The MCP DNS-rebinding guard validates Host/Origin and retains loopback entries;
`MCP_SSE_ALLOWED_HOSTS` adds explicitly configured hostnames (with or without a
port). An HTTP 421 is a Host check failure, **not** proof that a socket is
loopback-bound. Allowlisting a hostname adds neither encryption nor
authentication. Keep `MCP_SSE_DNS_REBINDING_PROTECTION=true`; disabling it removes
both Host and Origin checks. `FASTMCP_HOST` is not the supported configuration
knob; use `MCP_SSE_HOST` for the internal bind and restrict Docker's host
publications separately.

Restrict remote ports with host/network firewalls to authorized clients. VPNs,
SSH tunnels and reverse proxies do not automatically make every request arrive
as localhost or remove certificate/authentication requirements. Keep an existing
proxy deployment in legacy mode until deliberately migrating its full topology;
remote mode does not offer a plain-HTTP proxy backend.

## Image dependency security policy

Image builds use `security-constraints.txt` for patched dependency floors and
apply available Debian package updates. Optional Brotli bindings are constrained
but not installed unless required. The native Debian Brotli library uses the
vendor's security backport; a lower upstream version number does not by itself
mean the package is vulnerable.

Gitleaks is compiled from release source using a patched Go toolchain and module
versions. The runtime contains `uv` rather than pip's vendored dependency tree.
For maintenance installs use `uv pip install --system`, with the security
constraints supplied when installing application dependencies.

The v3.16.0 arm64 candidate scan found no fixable HIGH/CRITICAL vulnerabilities.
It still reported 53 Debian package occurrences and four Chroma advisories
without vendor fixes. This is not a vulnerability-free image claim. Keep the
service restricted to trusted clients and review new vendor fixes before the
next rebuild. The production deployment must be rebuilt/replaced separately;
source updates do not patch an already running container.

## Dependency Auditing

Project dependencies can be audited with `pip-audit` against the OSV database. Results depend on the resolved versions, platform and advisory database at scan time; historical scans are not a guarantee about the current release.

**`mcp` is pinned to `>=1.23.0,<2.0.0`.** Below 1.23.0 the MCP Python SDK shipped DNS-rebinding protection **disabled by default** for HTTP-based servers (CVE-2025-66416 / GHSA-9h52-p55h-vw2f): an unauthenticated localhost server could be reached by a malicious website via DNS rebinding, invoking tools on the user's behalf. 1.23.0 enables the guard automatically for loopback binds. Flaiwheel now passes `TransportSecuritySettings` explicitly, so the guard is on regardless — but the floor prevents a fresh resolve from landing on a build where the surrounding behaviour differs from what is documented and tested here.

## Disclosure Policy

We follow responsible disclosure. Once a fix is released, we will publish a summary in `CHANGELOG.md`. Credit will be given to reporters who wish to be acknowledged.
