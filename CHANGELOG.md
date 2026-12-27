# Changelog

All notable changes to Flaiwheel are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/).

---

## [3.22.2] — 2026-12-27 — PDF security update

### Security

- Require `pypdf>=7.2.0,<8.0.0` to address [CVE-2026-150312](https://github.com/advisories/GHSA-vxwm-8m4v-3m2w), which can cause excessive memory use when processing crafted PDF CMaps. Existing installations must upgrade or rebuild their environment to receive the patched dependency.

## [3.22.1] — 2026-12-04 — Clearer navigation and onboarding

### Changed

- Keep the Flaiwheel Web UI task-first while adding sticky section navigation, an Impact link and an immediately reachable Operations shortcut.
- Add a compact project bar with version, health and synchronization status, while keeping the full maintenance controls below normal search/review workflows.
- Move historical and local-only search scope into a closed “Search options” disclosure and replace the status emoji logo with the brand mark.
- Reduce README onboarding from release-history-first to Quick Start-first, with explicit platform, data-flow, impact and tenant-isolation limits. Historical detail now points to the changelog instead of dominating the main documentation.
- Simplify the public homepage, move installation earlier, compact secondary product content, and remove nonworking Research and footer historical-whitepaper links. Current v1.8 downloads and GitHub Pages hosting remain intact.

### Fixed

- Make operational access discoverable without expanding large configuration forms during routine knowledge work.
- Remove public destinations that were not functioning and avoid leaving outdated paper versions in the footer.
- Constrain the Chroma OpenTelemetry family below its incompatible 1.46 logger signature so fresh full installs resolve to a FastAPI-compatible API, not only machines with an older cached environment.
- Reuse the entrypoint's persisted SentenceTransformers cache during runtime startup. Cached installations no longer repeat an external Hugging Face lookup merely because the configured model is named rather than addressed by its local path.

## [3.22.0] — 2026-12-01 — Task-focused administration and impact evidence

### Added

- Attention-first Knowledge Health catalog with project-wide counts, compact cursor-paged results and on-demand evidence/full text/history. The UI shows at most 25 rows per page rather than expanding every document in a large knowledge repository.
- Per-project **Learn from other projects** checklist, current-source select-all with individual exclusions, separate source permission and an advanced overview. New sources are never selected automatically.
- **Current system information** cards grouped by exact stable subject/environment, guided property entry, evidence/verification labels and human-review-derived last-confirmed dates. Competing assertions remain separate.
- Compact Connection guide transport/authentication summary and copyable MCP address, with client-specific setup, certificate trust and technical details available on demand.
- Task-level impact registration/assessment routes and panel separating observed search activity, useful knowledge reused, reported CI findings, optional estimated effort ranges and reported duration differences. Assessment/range coverage and human-confirmed versus agent-reported basis remain explicit.
- [Impact methodology](docs/impact-methodology.md) documenting task identity, corrections, window/coverage rules, optional illustrative ranges and official DX, DORA and METR measurement references.

### Changed

- Plain unverified knowledge is no longer automatically an urgent review item. **Needs attention** highlights pending reviews/proposals, overdue reviews, changed-since-verification content, conflicting decisions and audit warnings; **Search all** retains discovery of other documents.
- Learning activates for a destination when its non-empty source checklist is explicitly saved; an empty selection remains local. Legacy globally paused settings require per-destination decisions without silently activating unrelated grants. Source revocation removes incoming grants and re-opt-in does not restore them.
- System-information UI requests a bounded 25-assertion view and warns about incomplete cards/competing values. Raw fact API defaults, temporal controls and MCP tools remain compatible.
- Impact corrections replace the prior assessment for a stable project/task identity without moving its first-recorded cohort date. Search hits no longer imply minutes saved; unsupported legacy time-saved/regressions-avoided estimates are null. CI findings and signed duration differences remain reports, not verified benefit or additional effort savings.

### Boundaries

- Administrator Basic authentication and exact document/review snapshot guards remain required for knowledge decisions. Card actions open the existing review workflow; AI proposals and recorded timestamps do not verify claims.
- Sharing remains direct, non-transitive, source-opted-in and limited to configured bugfix searches inside a trusted organization. Writes, ordinary search scope and active-project binding do not change; this is not tenant isolation.
- Generated client setup does not prove CA trust, secure credential delivery or a successful MCP handshake. Impact labels identify submission routes, not independent human identity or causal productivity gains. Illustrative ranges are opt-in, not calibrated benchmarks.

## [3.21.1] — 2026-12-01 — Upgrade provenance repair

### Fixed

- Deduplicate unchanged-document provenance updates by chunk ID before Chroma metadata refresh. Repeated identical sections in legacy documents no longer cause duplicate-ID warnings; source content and existing embeddings remain unchanged.

## [3.21.0] — 2026-12-01 — Structured temporal facts

### Added

- Project-local append-only Markdown assertions with stable entities, evidence references, independent observed/recorded/valid timestamps and unverified defaults.
- Facts Web panel/API and four MCP tools for creation, lifecycle-aware listing, explicit single-valued conflict candidates and bounded dependency/replacement impact traversal.
- Infrastructure-fact indexing/type/quality support and ordinary YAML/manual-record compatibility, with optional field defaults and strict malformed-record handling.

### Boundaries

- Unknown valid time is not inferred; half-open UTC-aware historical queries exclude unknown starts. Replacement records do not automatically invalidate or close earlier assertions.
- Human review uses existing revision-bound Knowledge Health controls. No cloud extraction, automatic entity merging, external graph database or implicit cross-project traversal is introduced.

## [3.20.0] — 2026-12-01 — Shared bugfix knowledge and brand UI

### Added

- Disabled-by-default directional bugfix sharing with explicit source opt-ins, administrator matrix, revision-guarded saves and persisted grant pruning on project removal.
- Source-project/local-shared provenance, bounded rank fusion, partial-result warnings and local-only overrides for bugfix search. Historical bugfix retrieval requires explicit local scope.
- Responsive brand-aligned local admin styling and navigation, accessible matrix controls and locally served assets without new frontend dependencies.

### Boundaries

- Ordinary document/type searches, active project and write targets remain unchanged; no transitive sharing or repository copying. This is trusted-organization reuse, not tenant isolation.
- Lifecycle filtering applies to shared results. Invalid policy disables sharing with warning; stale saves cannot silently restore revoked grants.

## [3.19.0] — 2026-12-01 — Local knowledge lifecycle

### Added

- Knowledge Health Web panel with exact document inspection, independent lifecycle/verification/review dates, human-admin decisions, proposals and history.
- Git-backed immutable review events with document-revision and observed-review-head preconditions; stale/concurrent decisions require explicit reconciliation.
- MCP inspect/propose/history tools without confirmation authority, and explicit historical search with provenance/verification warnings.

### Changed

- Search consults live source/review state before ranking; confirmed-outdated, missing persisted and stale indexed sources are excluded from ordinary results. Legacy existing sources remain unverified until provenance is reindexed and reviewed separately.
- Normal reindex refreshes raw-file provenance without re-embedding unchanged extracted text. Candidate retrieval expands only when filtering requires it, with a bounded cap.
- Administrator Basic credentials are required for review decisions even in local mode; MCP bearer/local trust cannot approve. Overdue review dates and AI proposals never automatically invalidate knowledge.

## [3.18.0] — 2026-12-01 — Local by default, remote by choice

### Added

- Explicit connection profiles: new installer ENTER selects local HTTP with both Docker host publications restricted to `127.0.0.1`; remote requires explicit selection and client setup.
- Remote native TLS for both Web and MCP, with a persistent private CA or an operator-supplied full chain/key. No automatic public ACME issuance or Caddy deployment.
- Shared persisted owner-only bearer authentication for every remote MCP route and Web UI/API routes; Web also accepts administrator Basic authentication, without loopback/forwarded-header bypass. Public remote `/health` exposes only status, version and zombie count; detailed `/api/health` remains authenticated.
- Authenticated Connection guide metadata and public CA download with SHA-256 fingerprint, endpoint URLs and unverified client-readiness status. Private keys and bearer values are not exposed.
- Remote post-commit hook bearer-file and optional CA-file configuration, using verified HTTPS and curl configuration on stdin rather than putting the bearer in process arguments. Installer-exported bearer copies remain outside the project with owner-only permissions.

### Compatibility and migration

- Raw runtime configurations without `MCP_CONNECTION_MODE` remain `legacy`. Installer updates preserve existing profiles, host bindings, settings, persistent volumes and certificate mounts; they do not automatically secure an old LAN HTTP deployment.
- Remote requires HTTPS external Web/MCP URLs, SSE, native TLS and required bearer auth; invalid TLS fails closed and an installer TLS downgrade is rejected.
- Migrating profile requires explicit deployment recreation while preserving `/data` and `/docs`, not a Web UI toggle. Remote Web changes from HTTP to HTTPS on the same existing port `8080`; update bookmarks, clients and API callers.
- Each remote client requires secure bearer delivery, verified CA trust (when privately issued), and an authenticated MCP handshake. Generated configuration alone is not a readiness claim.

> Older entries below are historical release behavior, including previous HTTP defaults and MCP-only TLS guidance; use the current README connection guide for new deployments.

## [3.17.0] — 2026-12-01 — GitLab alongside GitHub

### Added

- GitLab.com and self-managed GitLab knowledge repositories alongside existing GitHub projects, including nested groups, provider selection, and optional HTTPS usernames in project settings and MCP setup.
- GitLab installer onboarding using authenticated `glab`, with private knowledge-repository creation in the source namespace. GitHub onboarding and the public software download source remain unchanged.
- Opt-in disposable local GitLab integration regression tests for private repository clone, push, pull and credential failures, alongside provider/installer/API unit tests.
- Production two-container end-to-end coverage with verified GitLab HTTPS, real embeddings/MCP/Web operations, restart persistence and PTY-driven onboarding using actual `glab` commands.

### Changed

- Git credentials are repository-scoped subprocess settings rather than embedded in newly cloned remote URLs; credential helpers and redirects are disabled for explicit token authentication. Existing credential-bearing remotes are not automatically migrated.
- Global credential fallback is restricted to the same repository origin (scheme, hostname and port). Cross-host projects must configure their own token; this prevents GitHub credentials being reused for GitLab.
- Project credential updates now reach the active Git watcher without a restart.

## [3.16.1] — 2026-11-28 — Git sync and process hardening

### Fixed

- Run installer-created containers with Docker's init process to reap adopted orphan processes. Existing containers require recreation; Compose deployments should set `init: true`.
- Back off repeated failed auto-pushes, expose the failure state and next retry in `/health`, and retry committed changes after a failed push without requiring another edit. Changes continue to be committed locally during the cooldown. Scan pending commits before retrying when gitleaks is enabled.
- Warn during new-project setup when a bounded, noninteractive Git reachability or push dry-run check fails. A successful dry-run cannot guarantee write permission or detect every archived repository.
- Report visible Linux PID-namespace zombies in `/health` and warn at 500; monitor the host independently. Git subprocess calls already use `subprocess.run()`; no global `waitpid(-1)` is used because it could steal a subprocess owned by another thread.

### Upgrading

- Rebuild the image and recreate the service with an init reaper while preserving configuration, `/data` and `/docs`; keep a rollback container and backup. Restarting an existing container does not enable `--init`.

## [3.16.0] — 2026-10-26 — Dependency security refresh

### Security

- Refresh Docker base packages and apply available Debian security updates during the runtime build, including the native Brotli decoder fix for CVE-2026-111497.
- Add `security-constraints.txt` to reject vulnerable optional Python Brotli bindings (`brotlicffi<1.2.1.0`, `Brotli<1.2.1`) without installing unused compression extras.
- Require patched Pillow, filelock and Python packaging tools in the image. Resolve non-PyTorch dependencies from PyPI instead of the CPU wheel index, which carried stale packaging tools.
- Build gitleaks 8.30.1 from release source with Go 1.27.3 and patched compression and cryptography modules instead of using the upstream binary's stale dependencies.
- Remove pip and its vulnerable vendored libraries from the runtime image; `uv pip install --system` remains available for explicit maintenance installs.

### Upgrading

- Rebuild the image with fresh base layers and dependency resolution. Existing containers do not receive dependency fixes until replaced with the rebuilt image; preserve `/data`, `/docs` and deployment settings.
- No MCP client configuration changes are required.

## [3.15.3] — 2026-09-11 — Plain HTTP remains the default

### Changed

- A new installation uses `http://host:8081/sse`. An update preserves its deployed mode unless `FLAIWHEEL_TLS_AUTO=0` or `1` is set explicitly. Automatic TLS remains opt-in.
- An explicit `FLAIWHEEL_TLS_AUTO=0` now removes an inherited `MCP_SSE_TLS_AUTO=true`, bypasses the current-version fast path, and recreates the container with HTTP while preserving its volumes and other `MCP_*` settings.
- Leaving `FLAIWHEEL_TLS_AUTO` unset during an update preserves the deployed TLS mode. `FLAIWHEEL_TLS_AUTO=1` enables it. Values other than `0` or `1` are rejected.
- Direct Cursor and VS Code SSE configurations no longer include `NODE_EXTRA_CA_CERTS`. These entries do not launch a child process; TLS is handled by Electron and may require the generated CA in the operating-system trust store. `NODE_EXTRA_CA_CERTS` remains in the `mcp-remote` child-process configuration where it applies.
- The installer summary reports the operating-system trust-store requirement when automatic TLS is enabled.

### Configuration

```bash
# Default and recommended: HTTP
bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)

# Explicitly return an existing TLS installation to HTTP
FLAIWHEEL_TLS_AUTO=0 bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)

# Optional TLS; client CA trust is required
FLAIWHEEL_TLS_AUTO=1 bash <(curl -sSL https://raw.githubusercontent.com/dl4rce/flaiwheel/main/scripts/install.sh)
```

---

## [3.15.2] — 2026-09-11 — TLS clients actually connect

**Enabling automatic TLS produced clients that could not connect.** `v3.15.0` added certificate issuance, but every client configuration the installer wrote still pointed at `http://localhost:8081/sse` with no trust anchor. Against an HTTPS listener that fails at the transport layer, and even with a corrected URL the self-signed certificate is rejected until the CA is trusted. The installer reported "MCP registered" in both cases.

### Fixed

- **Client configurations now follow the endpoint's scheme.** Cursor (`.cursor/mcp.json`), Claude Code (`.mcp.json`), VS Code / GitHub Copilot (`.vscode/mcp.json`), Claude Desktop (`mcp-remote`), and the `claude mcp add` command all use the same URL the installer advertises. When TLS is active they are written with `https://` and a `NODE_EXTRA_CA_CERTS` entry pointing at the CA.
- **The CA is exported where clients can read it.** The certificate lives in a Docker volume, which is not a path a client process can open. It is now copied to `${HOME}/.flaiwheel/ca.pem` before client configs are written, so a config never references a file that does not exist. Override the location with `FLAIWHEEL_CLIENT_CA_PATH`.
- **Certificates no longer contain values that change on every container start.** Automatic TLS previously added the container hostname and its Docker bridge address to the certificate. Both are per-container values, so a recreated container presented a certificate missing entries the previous one had; the completeness check then re-issued the leaf — and the CA with it — invalidating every client that had already trusted it. Certificates are now derived only from `MCP_SSE_ALLOWED_HOSTS` and loopback, which are stable configuration.
- The closing summary quotes the exported CA path rather than the in-volume path, and states separately what a client on **another machine** must do.

### Notes

- Loopback is always certifiable, so agents on the Flaiwheel host connect with no extra configuration. A client on a different machine needs the CA copied to it and the `NODE_EXTRA_CA_CERTS` entry added to its own MCP config.
- Existing certificates are reused, not replaced: the required names are a subset of what earlier versions issued, so upgrading does not change the CA and previously trusted clients keep working.

---

## [3.15.1] — 2026-09-11 — The installer summary renders correctly again

**Three defects in the closing summary, all introduced by `v3.14.3` and `v3.15.0`.** The summary is the only thing an operator reads after an install or upgrade, so a broken one makes a successful run look like a failed one.

### Fixed

- **The login box printed its colour codes as literal text.** `v3.14.3` rewrote the padding helper to use `printf` and passed the colour variables as `%s` arguments. `printf` expands `\033` inside its *format string* only — never inside an argument — so every line rendered as `\033[1m║  Web UI Login`. The helper now uses `echo -e`, as the rest of the script already did. The commit that introduced this was itself titled "align every line of the summary login box".
- **The pad was counted in bytes, not characters.** `${#plain}` counts bytes outside a UTF-8 locale, so `Save this — it won't be shown again!` measured 38 instead of 36 and the line came out two columns short whenever `LC_ALL` was not UTF-8. The width is now measured explicitly in characters. Both the box and its contents were verified aligned under `LC_ALL=C`, `en_US.UTF-8` and `C.UTF-8`.
- **Step numbers skipped values.** The "What to do next" numbers were literals, but Claude Desktop, Claude Code and VS Code entries are conditional — a run with only Cursor and Claude Code printed `1. ... 3. ... 5.`. Numbering is now a running counter reset at the start of each block.

### Added

- **The summary states the TLS status explicitly, on every run.** It reports `on` with the CA path and the client `NODE_EXTRA_CA_CERTS` hint, `on` with your own certificate, or `off` with the one-line command to enable Flaiwheel-issued certificates. Silence about an opt-in security feature is what leaves an operator unsure whether it took effect.

### Tests

**455 passing** (439 → 455). The 16 new assertions in `tests/test_installer_safety.py` cover rendered output rather than source text: the box is executed in a real shell and checked for literal escape sequences, uniform width and locale independence, across three locales, and the step lists are rendered with several client-detection combinations and checked for contiguous numbering. **11 of the 16 fail against the `v3.15.0` installer and pass here**; the remainder guard invariants that happen to hold in both.

The pre-existing alignment tests had been constructing the helper with `BOLD=''` and `GREEN=''`, which made the padding output identical while hiding the `printf` defect entirely — the reason it shipped. They now use real escape sequences.

## [3.15.0] — 2026-09-11 — Flaiwheel issues its own TLS certificate

**A LAN deployment can now be encrypted without the operator ever running a certificate tool.**

For a private-address deployment (illustrated by documentation-only `192.0.2.10`), the previous encryption options were `openssl` by hand or a TLS-terminating proxy. Either way the operator had to *obtain* a certificate before they could encrypt anything — an unreasonable prerequisite for a self-hosted tool whose whole premise is that it runs with one command.

### Added

- **`MCP_SSE_TLS_AUTO=true`** — when no certificate is configured, Flaiwheel generates a private CA and a server certificate on first start. Everything on its side is automatic. Installed via `install.sh` with `FLAIWHEEL_TLS_AUTO=1`.
- **Subject names are derived, not asked for.** The certificate covers the `MCP_SSE_ALLOWED_HOSTS` entries, the hostname, loopback, the bound address and the machine's LAN address. A name missing here is a client-side verification failure, so the list deliberately over-includes.
- **Persistent and idempotent.** Material lives in `MCP_SSE_TLS_DIR` (`/data/tls`) and is **reused** while it is valid and still covers the requested names, so restarts and upgrades do not change the fingerprint a client pinned. Stale, mismatched or host-incomplete material is re-issued, with the reason logged.
- **The startup log prints what a client needs**: the SHA-256 fingerprint and the exact `NODE_EXTRA_CA_CERTS=...` line for the client's `env` block.

### Notes

**The one step Flaiwheel cannot automate.** It cannot write to another machine's trust store — the container has no access to it, which is why even `mkcert` needs a per-machine install step. Clients must be told once. The README and `SECURITY.md` state this plainly rather than implying the setup is fully transparent.

**Opt-in, and fail-closed.** Auto TLS changes the endpoint from `http://` to `https://`; enabling it by default would break every existing client on upgrade — the same class of failure as the installer regressions earlier today. If provisioning fails, startup aborts rather than quietly serving cleartext.

**No verification-disabling escape hatch.** `NODE_TLS_REJECT_UNAUTHORIZED=0` is not offered, documented or endorsed anywhere in this path: it disables verification for the whole client process and defends against nothing.

**`cryptography` is now a declared dependency** (`>=42,<51`). It was already present transitively, but leaving it to another package would turn a TLS provisioning failure into a startup abort. The bound is the next *breaking* release, not the next minor one: cryptography's first component is its breaking unit, and capping lower would have forced a needless downgrade of the `50.0.1` already installed in the container.

### Verification

**439 tests** (395 → 439). The certificate tests build real material and load it back with `cryptography` — chain signature verified, SANs read from the extension, key permissions checked, staleness and mismatched-key regeneration exercised. Beyond the unit tests, the generated material was used to start a real `uvicorn` listener: a client trusting only the generated CA completed a **TLSv1.3** handshake and received a `200`, while a client using the system trust store **rejected** it (`self-signed certificate in certificate chain`). Both directions asserted, because a certificate that no client rejects proves nothing.

## [3.14.4] — 2026-09-11 — The port check recognises its own container

**Fixes a second defect in the `3.14.1`/`3.14.2` port check, found by running the check against the real deployment rather than a fixture.**

`3.14.2` taught the checker to inherit the existing host bindings before probing, which fixed the proxy-fronted case. But the checker still identified the port's owner by grepping `docker ps` output for `":<port>->"`, and **Docker coalesces adjacent published ports into a range**, rendering two mappings as one token:

```
0.0.0.0:8080-8081->8080-8081/tcp
```

A grep for `:8081->` matches **nothing** in that string, so `_port_container 8081` returned empty. The check therefore could not recognise the port as belonging to the container it was about to replace, reported it as a foreign conflict, and refused to upgrade a healthy deployment — the same user-visible failure as `3.14.1`, by a different mechanism.

This surfaced only because the check was executed against the live host; the source-level tests passed throughout, because the defect was in how Docker *renders* port mappings, not in the script's own logic.

### Fixed
- **`_port_container()` now reads each container's exact `HostConfig.PortBindings`** instead of parsing `docker ps` text, so coalesced ranges, `0.0.0.0` vs `127.0.0.1` binds and multi-mapping containers are all handled.

### Notes
**395 tests** (394 → 395). A guard test asserting the detection reads `PortBindings` rather than `docker ps` text is included, since every previous assertion passed while the behaviour was broken.

## [3.14.3] — 2026-09-11 — The summary prints the address you can actually reach

The closing summary printed `http://127.0.0.1:8080` and `http://127.0.0.1:8081/sse` even on a LAN deployment bound to `0.0.0.0`. Loopback is not an address a LAN user can open, so a correctly-configured remote install looked local-only — and the Web UI login box was worse: it presented `127.0.0.1:8080` as **the** login URL.

### Fixed
- **Endpoints are shown as the reachable address.** When a service is bound to `0.0.0.0`, the summary now prints the host's LAN IP (fictional documentation example: `http://192.0.2.10:8080`) and notes the loopback equivalent beneath it. A loopback-bound deployment still prints `127.0.0.1`, which is then the truth.
- **The Web UI login box shows the same reachable URL**, and now pads **every** line from the label/value lengths instead of hardcoded spaces. It was previously 2 characters short of its own border and only lined up for a `127.0.0.1:8080` address; the `Save this — it won't be shown again!` warning was written as a separate literal, so it missed the padding entirely and overflowed by one character.

Internal health probes, project registration and doc indexing still use loopback — only what is *printed* changes.

### Notes
**394 tests** (389 → 394). Five of them render the closing box in a real shell and assert every line has an **identical width** across three different address lengths — the alignment defect is only visible in rendered output, not in the source. The URL construction was verified for all four combinations of bind (`0.0.0.0` / `127.0.0.1`) and LAN-IP detection.

## [3.14.2] — 2026-09-11 — The port check judges your real deployment

**Fixes a regression introduced in 3.14.1, which could refuse to upgrade a perfectly healthy deployment.**

`3.14.1` added a port-conflict check so the installer could never again take a shared host down. The check was correct; its **ordering** was not. It ran *before* the installer read the existing container's host bindings, so it validated the **defaults** (`0.0.0.0:8080` and `0.0.0.0:8081`) instead of the shape actually deployed.

On a proxy-fronted host — the exact case `3.14.1` was written to protect — that meant: the deployment runs MCP on `127.0.0.1:18081` behind nginx holding `:8081`, the check looked for a conflict on `:8081`, found nginx, and **aborted the upgrade**. A guard meant to prevent an outage had become an inability to update at all.

### Fixed
- **Existing host bindings are now inherited *before* the conflict check**, so the check judges the real deployment. In update mode the installer reads `8080/tcp` and `8081/tcp` from `HostConfig.PortBindings` first, logs them (`Existing bindings: Web UI …, MCP SSE …`), *then* probes those ports. A container that owns a port is recognised as the container being replaced, so the normal upgrade path needs no special flags again.
- **An empty `HostIp` is normalised to `0.0.0.0`.** Docker reports an unpinned bind as `""`, not `"0.0.0.0"`; emitting it verbatim would have produced an invalid `-p :8080:8080`.

### Notes
- **2 further tests (387 → 389)**, both failing against `3.14.1`: one asserts that binding inheritance precedes the port check, the other that an empty host IP is normalised. Verified against the real `docker inspect` output of a live proxy-fronted deployment, not a synthetic fixture.
- Explains the `3.14.1` failure mode precisely: `[!] Host port 8081 (MCP SSE) is already in use. [!] Held by host process: nginx` — followed by a refusal to update. The check was working; the deployment shape was simply not consulted yet.
- Nothing else in `3.14.1` changes. If you are on a default single-host install, `3.14.1` and `3.14.2` behave identically.

## [3.14.1] — 2026-09-11 — The installer stops breaking shared deployments

**An upgrade must never be able to turn into an outage.** On 2026-09-11 the stock installer took a 12-project shared server down: it removed the running container, then failed to create its replacement because a host process (nginx) already owned the published port. The old container was gone, the new one never started, and every client lost the endpoint. This release fixes the four ways that could happen — and makes the destructive parts of the installer opt-in rather than unconditional.

The root cause of the port failure was not a missing check. It was a check that **could not run**: the port-conflict precheck sat in the `else` arm of the exact-container-name test, so for the normal container name — `flaiwheel-<project>` — it was skipped entirely. Even when it did run it grepped `docker ps`, which is structurally blind to anything that is not a Docker container.

### Fixed
- **The port precheck now runs on every path, including the exact-name match.** It probes the real listening socket (a `bind()` attempt) instead of grepping the container list, so a host process, a system service or a manually created container all count as conflicts. On conflict it names the holder and **refuses to continue** rather than destroying the working container first — with the `FLAIWHEEL_*_PORT` / `_BIND` overrides printed in the error.
- **`/docs` is mounted again.** The image declares `VOLUME [/docs, /data]` and sets `MCP_DOCS_PATH=/docs`, but the installer only ever mapped `/data`. A start could therefore succeed against an **empty** knowledge directory and report success. Both volumes are now created, mounted, and preserved across upgrades — and a post-start check treats a missing `/data` or `/docs` mount as a **hard error** instead of a warning.
- **The image is built *before* the old container is removed.** The previous order (stop → remove → build) meant a failed build left the host with no Flaiwheel running at all: a failed upgrade, not a rollback. A build failure now leaves the existing container untouched and serving.
- **Every `MCP_*` variable is carried across an upgrade**, not just `MCP_GIT_REPO_URL`, `MCP_GIT_AUTO_PUSH` and `MCP_WEBHOOK_SECRET`. Reranker, chunk-strategy, gitleaks, branch and transport settings used to be silently dropped while the upgrade still reported success — configuration loss that looks exactly like a clean release.

### Changed
- **Host ports and bind addresses are configurable:** `FLAIWHEEL_WEB_PORT`, `FLAIWHEEL_SSE_PORT`, `FLAIWHEEL_WEB_BIND`, `FLAIWHEEL_SSE_BIND`. Defaults are unchanged (`0.0.0.0:8080` and `0.0.0.0:8081`), and an upgrade **inherits the existing container's real bindings** when no override is given — so a host that already remaps ports keeps its shape. Host-side health, registration and indexing calls follow the configured port instead of assuming `8080`.
- **Destructive host-wide cleanup is now opt-in.** `docker image prune -af`, `docker container prune -f` and `systemctl stop docker` affect **every** project on the host, not just Flaiwheel — the last of those stops every container on the machine. They now require `FLAIWHEEL_AGGRESSIVE_CLEANUP=1`. Without it, a single-purpose host still gets build-cache pruning, and a host running anything else gets no host-wide deletion at all, with a message saying so.

### Notes
- **17 new tests (370 → 387)** in `tests/test_installer_safety.py`, asserting the structural invariants above against `scripts/install.sh`. They are regression tests in the real sense: **16 of the 17 fail against the previous installer** and pass against this one.
- **Known limitation, documented rather than hidden:** `FLAIWHEEL_SSE_PORT` changes the container's published port only. Client configuration files that the installer generates for other tools still reference the default `8081`, because the templates that write them are quoted heredocs that do not expand variables — rewriting them was out of scope for a bugfix. If you remap the SSE port, update the client configs yourself.
- The installer remains unsuitable for a **shared server with a fronting proxy** as a routine upgrade path; the durable procedure for that host stays a purpose-written recreate script. What changed is that the stock installer now **refuses** instead of half-preserving and taking the service down.
- `scripts/install.sh` was backed up (SHA-256 verified) before editing, at `~/.flaiwheel-backups/20260911T175322Z/`.

## [3.14.0] — 2026-09-11 — Remote MCP without a reverse proxy

**A native remote/LAN MCP endpoint, without adding a component.** Until now there was no supported way to serve the SSE endpoint to a non-localhost client: the socket bound `0.0.0.0` while the application layer answered `HTTP 421 Invalid Host header` to every non-loopback `Host`. The only working remedy was a proxy that rewrites `Host: localhost` — a moving part the product should not require, and one that adds a boot-ordering dependency.

The root cause was not the bind address. Flaiwheel constructs `FastMCP` itself and passed neither `host` nor `transport_security`, so the SDK's loopback-only DNS-rebinding allowlist always applied. `FASTMCP_HOST` and `FASTMCP_TRANSPORT_SECURITY__ENABLE_DNS_REBINDING_PROTECTION` look like the fix and are **silently inert**: `FastMCP.__init__` passes both values into its `Settings(...)` as explicit init arguments, and pydantic-settings gives init arguments precedence over environment variables. Verified empirically before and after the change.

### Added
- **Configurable MCP transport security.** `MCP_SSE_ALLOWED_HOSTS` adds a deployment's own hostnames to the guard's allowlist; each entry is registered **both** bare and as `host:*`, because the SDK matches an exact string first and then `startswith(base + ":")` — so one entry covers `flaiwheel.example.com` and `flaiwheel.example.com:8081`. `MCP_SSE_ALLOWED_ORIGINS` handles browser-based clients, which are the only ones that send an `Origin`. `MCP_SSE_HOST` makes the bind address configurable.
- **`build_transport_security(config)`** — a testable, module-level builder that always passes an explicit `TransportSecuritySettings` into `FastMCP`. This is the reason the fix is safe: passing `host='0.0.0.0'` *without* `transport_security` makes the SDK skip its auto-enable entirely, i.e. DNS-rebinding protection silently switches **off**. Binding wide must not mean guarding nothing, so protection stays on with a wider allowlist instead of being disabled.
- **Native TLS — remote MCP encrypted with no proxy at all.** `MCP_SSE_TLS_CERTFILE` + `MCP_SSE_TLS_KEYFILE` serve the SSE endpoint over HTTPS directly, which is what the transport-security ADR requires for any non-localhost deployment and what previously forced a proxy into the topology. Verified end-to-end against a real TLS listener: TLSv1.3 negotiated, an allowlisted host answered `200` over HTTPS, `evil.example.com` still got `421`, and a **plain HTTP request to the same port was rejected** — so the encryption is real and not a cosmetic flag.
- **TLS fails closed.** If only one of the pair is set, or the path is unreadable (or a directory), Flaiwheel **refuses to start** with an explicit `FATAL:` message instead of quietly serving plaintext. An operator who asked for encryption must never silently receive cleartext — a silent downgrade is a security bug, and it would be invisible in exactly the way the telemetry divergences were.
- **Remote/LAN deployment section in `README.md`** with the `MCP_SSE_ALLOWED_HOSTS` example, the native-TLS recipe, and the client-side URL, plus the `FASTMCP_HOST` warning that would otherwise waste someone's afternoon.
- **`Transport Security (MCP SSE)` section in `SECURITY.md`** — the default loopback posture, the allowlist, and a table of which deployment shapes need TLS from which layer.

### Changed
- **`pydantic-settings` floor raised `>=2.0.0` → `>=2.7.0`** for the `NoDecode` annotation, which lets a list-valued setting accept a comma-separated string as well as JSON. Without it, `-e MCP_SSE_ALLOWED_HOSTS=flaiwheel.example.com` — the syntax people naturally type into `docker run` — raises `SettingsError` and **crashes startup**. Raised deliberately, within the same major, per the dependency policy in `pyproject.toml`.
- **`mcp` floor raised `>=1.0.0` → `>=1.23.0`** (CVE-2025-66416 / GHSA-9h52-p55h-vw2f). Before 1.23.0 the SDK disabled DNS rebinding protection by default and `FastMCP` had no auto-enable, so a fresh install could legitimately resolve to a build where the guard this release configures, documents and tests **does not exist**. It is also the first release guaranteed to accept the `host` and `transport_security` arguments Flaiwheel now passes explicitly. Behaviourally inert on every current install — the resolved version was already 1.26.0/1.29.0 — but it stops a fresh resolve from silently landing somewhere this release's guarantees do not hold.
- **The `0.0.0.0` SSE bind is preserved as the default.** `__main__` previously hardcoded it; defaulting to `127.0.0.1` would have silently broken every existing published-port deployment. Narrowing is now opt-in.
- **Startup warns when the deployment is not loopback-only** — both when remote hosts are allowlisted (reminding that SSE is cleartext and TLS belongs at a proxy or tunnel) and when DNS-rebinding protection has been switched off.

### Notes
- **Loopback entries are never dropped.** `127.0.0.1`, `localhost` and `[::1]` stay on the allowlist, so container health checks, `ssh -L` port forwards and existing Host-rewriting proxies keep working untouched. An unconfigured install behaves exactly as before and still rejects remote hosts.
- **35 new tests (335 → 370)** covering list parsing (comma, JSON, blanks, duplicates), guard construction, backwards compatibility, TLS resolution including every fail-closed case (cert-only, key-only, missing file, directory), and — through the SDK's real `TransportSecurityMiddleware` — that a configured host passes while lookalike suffixes such as `flaiwheel.example.com.evil.com` are still rejected with `421`, and a disallowed `Origin` with `403`.
- **Allowlisting alone adds no encryption; native TLS is the answer.** MCP traffic carries document content and write operations, so TLS is required for any non-localhost deployment — now available **in the container** (`MCP_SSE_TLS_CERTFILE` + `MCP_SSE_TLS_KEYFILE`), so a proxy or overlay VPN is optional for both reachability *and* confidentiality. The Web UI port is not covered and remains plain HTTP.
- The characterisation test recorded on 2026-09-11 still passes, correctly: it asserts **SDK** behaviour, which is unchanged and still worth knowing. What flips is the operational expectation — the Host-rewriting proxy is no longer required for remote clients to connect.
- Closes the near-term roadmap item *"Remote / LAN deployment — serving MCP without a reverse proxy"*.

## [3.13.0] — 2026-08-19 — Observability

**Monitors the local↔remote repository relationship.** Flaiwheel can now tell whether its knowledge repository is still connected to its remote.

Everything shipped in 3.12.x reports on *pushes that were attempted*. A clone can drift from its remote without producing a failed push, leaving synchronization failures invisible. "Nothing to push (already in sync)" and genuinely being in sync were rendered identically. This release makes the local↔remote relationship itself a first-class, monitored fact.

### Added
- **Divergence detection — `GitWatcher.check_divergence()`.** Compares `HEAD` against `@{u}` with `git rev-list --left-right --count` and classifies the result as `synced`, `ahead`, `behind`, `diverged`, `no-upstream`, or `unknown`. The states are deliberately distinct rather than a boolean: `behind` is the *normal* state between two pulls and must not raise an alarm, whereas `ahead` (commits that exist only locally), `diverged` (histories split — pushes will be rejected) and `no-upstream` (writes landing in a repo that pushes nowhere) each mean knowledge is not being backed up, for different reasons and with different fixes.
- **Divergence is checked on the `noop` path.** This is the entire point. A repository with nothing to commit is precisely where a disconnected clone hides, so that path — the one that used to return an unconditional "already in sync" — now establishes whether that claim is *true*. It is also checked after every successful push (confirming the commit actually landed), after a rejected push (a rejection is the classic symptom of divergence — now named instead of leaving the caller to parse a git error), and on every pull, including a failed `--ff-only` pull, which refuses in exactly the diverged case.
- **`HealthTracker` records divergence and escalates on it.** New `divergence_status`, `commits_ahead`, `commits_behind`, and `last_divergence_at`. `is_healthy` returns `False` for `diverged`, `ahead`, and `no-upstream`. A repository that indexes perfectly and pushes nothing can no longer report itself healthy. `unknown` is never persisted as a state — a transient fetch failure must not erase a real `diverged` verdict.
- **`/health` exposes the divergence fields** on both the per-project and aggregate endpoints, alongside the push metrics added in 3.12.3.
- **Agents are told directly.** Every `write_*` tool result now appends an explicit warning when the repository has diverged, is ahead, or tracks no upstream — including on `noop`. A warning that lives only in an endpoint nobody polls does not exist; the agent writing the document is the one that needs to know it did not leave the machine.

### Notes
- 19 new tests (**335 total**), exercising real temp repositories: a force-pushed rewritten upstream (the real-world trigger — a secret purge or a squash silently desynchronises every clone), a repo with no upstream, `behind` treated as healthy, and `unknown` not clearing a prior verdict.
- **Watcher path-scoping concerns were retracted as a misdiagnosis.** Each project owns its Git checkout. The porcelain off-by-one fixed in v3.12.2 could omit the leading dot from `.flaiwheel/telemetry.json` in logs, making project-local files look like shared state. Repeated malformed paths can reflect the same parsing bug, not cross-project contamination. A log line is evidence of a symptom, not of a cause.

## [3.12.3] — 2026-08-19

Preventive hardening. No user-visible behaviour changes; these items improve dependency safety and synchronization observability.

### Changed
- **Every dependency is now capped below the next major.** Eleven requirements were unbounded `>=X`. That is a promise no upstream makes, and it fails silently: the breaking release lands, existing environments keep working off a stale resolve, and the failure only appears on the next fresh install — CI, a Docker rebuild, or a new contributor's checkout. This is exactly how `mcp` 2.0.0 took out CI and the Docker build together in v3.12.0, three weeks after release, while every developer machine stayed green. Verified that a clean install resolves to byte-identical versions as before (`chromadb` 1.5.9, `fastapi` 0.141.1, `pypdf` 6.16.1, …), so the caps constrain the future without moving anything today. Raise a cap deliberately, with the suite green against the new major.

### Added
- **Consecutive-push-failure tracking.** `HealthTracker` recorded only `last_push_ok`, a single boolean that the next attempt overwrites — so one transient blip and a repository that had been failing for weeks were indistinguishable. `push_failures_consecutive` now increments on failure and resets on success. Past `PUSH_FAILURE_THRESHOLD` (3) `/health` reports `degraded`, so sustained failure escalates instead of staying invisible. A single failure deliberately does **not** degrade — crying wolf on transients is how alerts get ignored.
- **`/health` now reports the push state and names the failing projects.** Added `last_push_ok`, `last_push_error`, `push_failures_consecutive`, and `degraded_projects`. Previously the aggregate endpoint could report `degraded` while showing only the default project's metrics, leaving no way to tell *which* of the repositories was broken.
- **Documented the pre-deploy image smoke test.** An image can build cleanly and still fail every import at runtime when a transitive dependency breaks on a fresh resolve — the v3.12.0 rollback in full. The README manual-install path now runs `from flaiwheel.server import create_mcp_server` inside the image before any container is started, and documents renaming rather than removing the previous container so rollback is instant.

### Notes
- 6 new tests (**316 total**). The escalation test was verified to fail against the previous code.
- Still open at this release: divergence detection (no `HEAD..@{u}` comparison exists yet) and investigation of watcher path scoping.

## [3.12.2] — 2026-08-19

### Fixed
- **Auto-commit silently dropped the first changed file when it was modified in the worktree.** `_push_local_changes()` called `status.stdout.strip()` before splitting into lines. Porcelain lines are `XY <path>` where `X` or `Y` may be a space — a file modified in the worktree but not staged is reported as `" M path"`. Stripping the whole output removes the leading space of the **first line only**, so the subsequent `line[3:]` truncated that filename's first character: `.flaiwheel/telemetry.json` became `flaiwheel/telemetry.json` and `git add` failed with `pathspec did not match any files`. The commit then aborted with "no changes added to commit". Now iterates the raw stdout.
- **Renamed and copied files were never staged.** Porcelain reports these as `old -> new`; the whole string was passed to `git add`. The new path is now extracted for `R`/`C` status codes.

### Notes
- Both bugs are older than v3.12.0 and were **invisible until v3.12.0 made push failures visible** — they were found within minutes of deploying it, on the very first real push. This is the intended payoff of that release.
- 2 new regression tests (310 total), each verified to fail against the previous code.

## [3.12.1] — 2026-08-19

### Fixed
- **Pinned `mcp[cli]` to `<2.0.0`.** The dependency was declared as `mcp[cli]>=1.0.0` with no upper bound. `mcp` 2.0.0 (released 2026-07-28) removed `mcp.server.fastmcp` entirely — `FastMCP` is replaced by a new `mcp.server.mcpserver` API — so `from mcp.server.fastmcp import FastMCP, Context` at `server.py:18` raises `ModuleNotFoundError` and every import of the server fails. Any environment that resolved dependencies fresh after that date (CI, a Docker rebuild, a new contributor's checkout) got a completely broken install, while existing environments with a stale lock kept working. Now bounded to the 1.x line, which resolves to 1.29.0.

### Notes
- Migrating to the `mcp` 2.x `mcpserver` API is separate, deliberate work — not something to absorb accidentally through an unbounded version range.
- Nothing else changed; `3.12.0` and `3.12.1` are functionally identical apart from the dependency bound. Use `3.12.1`.

## [3.12.0] — 2026-08-19

### Fixed
- **Auto-push reported success from configuration instead of outcome.** `_write_knowledge_doc()` rendered `Auto-pushed to remote: {cfg.git_auto_push and bool(cfg.git_repo_url)}` — an expression that evaluates whether auto-push is *enabled*, never whether the push *worked*. With both settings present it was permanently `True`, potentially masking rejected non-fast-forward pushes and knowledge documents that existed only locally. `push_pending()` now returns `{"status": "ok"|"noop"|"disabled"|"failed"|"blocked", "files": int, "error": str|None}` and the MCP layer renders that status. A failure reads **"Auto-push: FAILED — this doc is NOT on the remote"** with the git stderr attached.
- **Push failures were swallowed.** `push_pending()` caught every exception in a bare `except` that only called `diag()`, so no error could reach the MCP tool result — the correct value sat in `health.last_push_error` the whole time, one lookup away from the reporting code. Exceptions are now recorded to `HealthTracker` *and* returned to the caller.
- **A failing `git commit` aborted the push path via an unchecked `check=True`.** The commit result is now inspected and reported like any other failure.
- **`web.py` bootstrap-execute discarded the push result in a `try/except: pass`.** Both `web.py` write paths now include a `push` object in their JSON response.

### Added
- **Secret scanning on the write path (`MCP_GITLEAKS_MODE`).** Flaiwheel's commits are machine-generated and never human-reviewed, so gitleaks now runs against the *staged* changes in `_push_local_changes()` before the commit is created. This is deliberately not a git hook: hooks are per-clone, invisible, and lost on re-clone, whereas the knowledge repo is cloned by the container at runtime.
  - `block` (default) — refuse to commit, return `status: "blocked"` plus the findings (file, line, rule, description) through the same channel as every other result, so the calling agent can redact and retry.
  - `warn` — commit and push, surface findings in the result.
  - `off` — disable scanning.
  - Honours a `.gitleaks.toml` in the knowledge repo for allowlisting false positives.
  - Implemented by materialising the staged blobs to a temp dir and running `gitleaks dir`, **not** `gitleaks git --staged` — the latter reports "0 commits scanned" and finds nothing on freshly-staged files, which would have made this gate a permanent silent pass. That is precisely the failure mode this release exists to eliminate, so it is called out in the code.
  - **A missing or malfunctioning scanner is reported as `unavailable`, never treated as a pass.** The prior arrangement had gitleaks installed on the *host* while commits were created inside the container — genuinely installed and genuinely useless.
- **gitleaks 8.30.0 is installed in the runtime image** (amd64 + arm64), pinned via the `GITLEAKS_VERSION` build arg.
- **Secret scanning selector in the Web UI** under Git configuration.
- **`tests/test_watcher_push.py`** — 8 integration tests against real temp git repos: push ok/noop/disabled, a rejected push surfacing as `failed` with health recorded, gitleaks block (asserting nothing was committed), warn, clean, and unavailable-scanner visibility. The gitleaks cases skip when the binary is absent.

### Notes
- Backwards-compatible for anyone reading the human-readable tool output. If you *parse* the `Auto-pushed to remote: True` line, it is now `Auto-push: ok (N file(s) pushed to remote)`.
- Existing installs get `block` mode by default. If your knowledge repo contains content that trips gitleaks, either allowlist it in `.gitleaks.toml` or set `MCP_GITLEAKS_MODE=warn`.
- Still open at this release and **not** addressed here: explicit divergence detection (`git rev-list --count @{u}..HEAD`), a consecutive-push-failure counter with escalation, and investigation of watcher path scoping across multiple project repos.

## [3.11.0] — 2026-05-22

### Added
- **Two-tier telemetry persistence with cold-start recovery** — per-project summary counters are now mirrored from the Docker volume into each knowledge repo at `<docs_path>/.flaiwheel/telemetry.json`. After `docker volume rm flaiwheel-data` (or a brand-new Docker host), `hydrate_from_mirrors()` reconstructs the in-memory summary from these per-project files on the next start, so dashboards do not reset to zero. The hot tier remains authoritative when both exist; mirrors only fill gaps. Mirror writes are rate-limited (60s/project) so we don't churn one Git commit per tool call. Events (`events.jsonl`) intentionally stay in the volume only — too noisy for the knowledge repo.
- **Reset Telemetry button on each per-project tile** — zeroes a single project's summary counters across both storage tiers (hot tier + mirror). Wired to a new `POST /api/telemetry/reset?project=<name>` endpoint and a `mcp.reset_project_telemetry()` server hook. Event history is preserved so the rolling 30-day impact metrics remain reproducible after a reset.
- **"Structured Relations Workflow" section** added to `AGENTS.md` and to both install.sh agent-instruction templates. Three concrete rules teach agents how to populate `fixes` / `replaces` / `depends_on` and when to flip `status: superseded` — without this, agents would never know the v3.10.x graph-edge mechanics exist.
- **9 new tests in `tests/test_telemetry.py`** covering mirror writes, rate limiting, cold-start hydration, hot-tier authority, reset semantics, and edge cases (unknown project, empty name).

### Changed
- **Client Configuration → "VS Code" tab renamed to "VS Code + Copilot"** with explicit help text mentioning GitHub Copilot agent mode and the `MCP: List Servers` Command Palette verification. The `.vscode/mcp.json` config file Flaiwheel emits is the same file Copilot reads — no separate snippet needed. (No tab added; the existing one was just under-labelled.)
- **`indexer._iter_docs`, `quality._check_*`, `bootstrap._scan_files`** now skip any path component starting with `.flaiwheel`, so the new mirror file (and any future internal metadata) never pollutes the index, quality report, or codebase-bootstrap output.

### Notes
- The mirror file lives **inside** the knowledge repo by design — that repo is the part the user already version-controls and (typically) backs up off-host, so persistence comes for free. If you don't want telemetry committed, add `.flaiwheel/` to your knowledge repo's `.gitignore`; Flaiwheel will still read/write the local file but `push_pending` will skip it.
- Fully backwards-compatible. Existing installs continue to work; mirror files materialise organically on the next save and hydrate on the next cold start.

## [3.10.1] — 2026-05-22

### Added
- **Auto-emit frontmatter from every structured writer** — `write_bugfix_summary`, `write_architecture_doc`, `write_api_doc`, `write_best_practice`, `write_setup_doc`, `write_changelog_entry`, and `write_test_case` now prepend a canonical YAML frontmatter block (id, type, status=active, empty relation lists) to every new doc. Every newly written knowledge doc becomes a graph node automatically — no manual edits, no agent ceremony.
- **`flaiwheel.frontmatter.emit()`** — deterministic, ordered renderer used by all writers. Stable diffs when a same-day doc is overwritten.
- **8 new tests in `TestFrontmatterAutoEmission`** — one per writer plus an end-to-end `relations()` round-trip that confirms inbound-edge resolution between two writer-created docs.

### Notes
- Entity IDs are derived from the existing filename slug (`adr-YYYY-MM-DD-<slug>`, `bugfix-YYYY-MM-DD-<slug>`, `api-<slug>`, `best-practice-<slug>`, `setup-<slug>`, `changelog-<version-slug>`, `test-YYYY-MM-DD-<slug>`). Stable, predictable, never reused.
- Writers still don't accept explicit `replaces` / `depends_on` arguments — that is a separate, opt-in API and intentionally not part of this minor. To declare a relation today, edit the emitted frontmatter directly or write the doc manually.
- Fully backwards-compatible. Existing docs without frontmatter continue to work; they just don't become graph nodes until they're rewritten.

## [3.10.0] — 2026-05-22

### Added

- **Structured relations (v1)** — two new MCP tools, `relations(entity_id)` and `timeline(entity_id)`, derive a project-scoped knowledge graph from YAML frontmatter on existing markdown docs. No new persistent store, no `graph_add`/`invalidate` writes — markdown stays the single source of truth and Git history is the validity window. Recognised relation keys: `replaces`, `depends_on`, `fixes`, `implements`; scalar keys: `id`, `type`, `status`, `superseded_at`. See `.project/ROADMAP.md` → "Structured relations via frontmatter" for rationale.
- **`GitWatcher.log_for_file(rel_path, limit)`** — read-only helper returning newest-first commits for a file (`hash`, `author`, ISO `date`, `subject`). Backs the `timeline()` tool.
- **`flaiwheel.frontmatter`** — stdlib-only YAML subset parser for the small set of frontmatter keys Flaiwheel needs (scalars, flow lists, block lists). No new pip dependency.
- **`validate_doc()` frontmatter checks** — warns on unknown relation keys (info severity) and invalid `status` values (warning severity).

### Changed

- **Quality checks now strip frontmatter** before the heading-structure regex, so a leading `---`-fenced block does not confuse the "first heading is h1" check.

### Deferred

- The previously planned SQLite ER store (`graph_add` / `graph_invalidate` / `valid_from` / `valid_to` columns) is parked as v2, gated on a real query becoming measurably too slow on v1. AST-driven code↔symbol edges (v3) remain merged with backlog #13.

---

## [3.9.40] — 2026-05-13

### Fixed

- **Installer parallel job `claude-md`** — `claude mcp add` was invoked inside command substitution with `set -e`, so any non-zero exit aborted `_phase7c_claude` before the “already registered” handling. Output is now captured with `if OUT=$(claude …); then … else … fi` (errexit-safe), with broader “already registered” matching.
- **Installer `_FW_VERSION` vs GitHub CDN** — when online, the installer reads `version` from `main` `pyproject.toml` so Docker rebuild and fast-path version checks match the published release even when raw `install.sh` on `main` is briefly stale at the edge.

---

## [3.9.33] — 2026-03-25

### Fixed
- **Glama "Try in Browser" crash loop** — `entrypoint.sh` was printing banner text and downloading embedding models to stdout before launching Python. In stdio mode stdout is reserved for JSON-RPC; those prints corrupted the MCP stream causing Glama to crash and retrigger rebuilds. `entrypoint.sh` now detects `MCP_TRANSPORT=stdio` and immediately `exec`s `python -m flaiwheel`, skipping all stdout output and model downloads.

---

## [3.9.30] — 2026-03-25

### Fixed
- Internal tag (same fix as 3.9.33, superseded).

---

## [3.9.29] — 2026-03-23

### Fixed
- **Glama stdio crash** — `AuthManager` tried to write `/data/config.json` on first startup, crashing with `OSError: Read-only file system` before the MCP server could start. In `stdio_cold_start` mode, `AuthManager` is now skipped entirely (no Web-UI auth needed for stdio).
- **`config.save()` resilient to read-only `/data`** — wrapped in try/except so a read-only filesystem logs a warning instead of crashing.
- **Remaining 36 `print()` calls → `diag()`** — `watcher.py`, `indexer.py`, `readers.py`, and `bootstrap.py` still had `print()` on stdout. All diagnostics now go to stderr via `logutil.diag()`. Zero `print()` calls remain outside of `logutil.py`.

---

## [3.9.28] — 2026-03-22

### Fixed
- **MCP stdio / Glama "no tools detected"** — MCP over stdio uses **stdout exclusively for JSON-RPC**. All startup/bootstrap diagnostics now write to **stderr** via new `logutil.diag()`. Previously every `print()` on stdout corrupted the JSON-RPC stream so MCP clients (Glama Inspector, Claude) could not parse `tools/list` and reported zero tools.
- **stdio cold-start with empty Docker volume** — cold-start logic now also triggers when `/data` exists as an empty Docker volume with no `projects.json` and no docs (previously only skipped when `/data` was absent, so the full bootstrap always ran under Glama).

---

## [3.9.27] — 2026-03-21

### Changed
- **License file layout** — single canonical `LICENSE` (BSL 1.1) with full Additional Use Grant inline; removed `LICENSE.md` so GitHub Licensee no longer reports “Unknown, Unknown licenses” from dual files.
- **References** — all `LICENSE.md` pointers updated to `LICENSE` across README, `pyproject.toml`, Dockerfile, scripts, and source headers.

### Added
- **`[inspect]` optional dependency group** — lightweight deps for Glama MCP directory builds (no torch/CUDA pull); stdio cold-start skips heavy init when `/data` is absent.
- **`glama.json`**, **`SECURITY.md`**, root **`LICENSE`** — Glama listing and security disclosure.

### Fixed
- **stdio / Glama** — cold-start path for `MCP_TRANSPORT=stdio` without embedding bootstrap; lazy `chromadb` import in `__main__.py`.

---

## [3.9.26] — 2026-03-16

### Added
- **Claude Cowork skill** — installer now writes `.skills/skills/flaiwheel/SKILL.md` to the project directory. When the project is opened in Claude (Cowork), the Flaiwheel workflow skill is available automatically: session-start context restore, pre-coding knowledge search, mandatory post-bugfix documentation, and session-end summarisation — all without manual configuration.
- `skills/flaiwheel/SKILL.md` committed to the repo as the canonical skill source for reference and manual install.

---

## [3.9.25] — 2026-03-07

### Added
- **WSL2 pre-flight block** — automatic WSL2 detection + iptables-legacy switch + docker group membership + daemon start + ~/.bashrc auto-start. All WSL2 setup is now zero-touch.

---

## [3.9.24] — 2026-03-07

### Fixed
- **installer: auto-install python3 as prerequisite #0** — minimal WSL2/Linux systems may not have python3. Added pre-flight check with auto-install via apt/dnf/yum/pacman/brew before any python3 calls are made.

---

## [3.9.23] — 2026-03-07

### Fixed
- **installer: iptables-legacy + docker group on WSL2** — run `update-alternatives --set iptables /usr/sbin/iptables-legacy` before starting Docker. Add user to docker group via `usermod -aG docker`. Applied in both post-install and daemon-start blocks.
- **All displayed install commands use `bash <(curl ...)`** — error messages, generated AGENTS.md, Cursor rules, and Claude instructions all updated.

---

## [3.9.22] — 2026-03-07

### Fixed
- **installer: use `bash <(curl ...)` to avoid WSL2 pipe write errors** — README updated to use process substitution as primary install form. re-exec falls back to `$HOME` tmp dir if `/tmp` write fails. Error message recommends `bash <(curl ...)` on curl:23.

---

## [3.9.21] — 2026-03-07

### Fixed
- **installer: sudo guard moved to line 3 (before re-exec)** — `curl: (23)` from `sudo curl|bash` truncated the script before the previous guard was reached. Guard now fires on the first bytes received. Duplicate guard removed.

---

## [3.9.20] — 2026-03-07

### Fixed
- **installer: poll Docker daemon readiness on WSL2** — replace fixed 5s sleep with 15×2s poll loop (30s max). Show `service docker start` output. Consolidate WSL detection into one variable.

---

## [3.9.19] — 2026-03-07

### Fixed
- **installer: Docker daemon start on WSL2** — detect WSL2 via `/proc/version`; use `service docker start` instead of `systemctl` (no systemd on WSL2). Better wait time (5s). Clear WSL2-specific error message with fix command and auto-start tip.

---

## [3.9.18] — 2026-03-07

### Fixed
- **installer: block sudo invocation at startup** — detect `SUDO_USER` immediately after color/function setup; exit with clear message if the entire installer was launched via `sudo`. Prevents `/root/.config/gh/` credential misplacement and `curl: (23)` pipe write failures on WSL.

---

## [3.9.17] — 2026-03-07

### Fixed
- **installer: `gh auth login` must not use sudo** — after auto-installing `gh` on Linux/WSL, the installer now pauses and tells the user to run `gh auth login` without `sudo`. Running auth with sudo stores credentials in `/root/.config/gh/`, which is invisible to the current user. Added explicit warning at both the post-install step and the pre-flight auth check.

---

## [3.9.16] — 2026-03-07

### Fixed
- **installer: sudo support for WSL and non-root Linux** — all Linux package manager commands (`apt-get`, `dnf`, `yum`, `zypper`, `pacman`), Docker install script, and `systemctl` calls now prefix with `sudo` when `id -u` is non-zero. Fixes `Permission denied` / lock file errors for WSL users and standard Linux desktop users who run the installer without root.

---

## [3.9.15] — 2026-03-05

### Improved
- **Cold-start classifier: extension + filename heuristics for non-code files** — the "other" bucket (YAML, TOML, SQL, env, Prisma, etc.) now gets classified by extension before the embedding classifier runs:
  - `.yml/.yaml/.toml/.env/.ini/.conf/.cfg` → `setup`
  - `.sql/.prisma/.graphql/.proto` → `architecture`
  - `CHANGELOG.md`, `HISTORY.md`, `RELEASES.md` (by stem) → `changelog`
  - `Dockerfile`, `docker-compose` (by stem) → `setup`
  - Markdown in `docs/` or `documentation/` dirs → `architecture`
  - Other markdown → embedding fallback (not forced into changelog)
- Eliminates the main cause of `changelog` over-classification on large mixed codebases.

---

## [3.9.14] — 2026-03-05

### Fixed
- **Fast-path no longer silently skips cold-start** — on fast-path (correct version already running), `_run_coldstart` now always prompts the user instead of silently returning when a cached report exists. Three prompt variants depending on state:
  - Cache exists → "Re-run to refresh? (y/N)" with pointer to cached report
  - Source cloned but no cache → "Run analysis now? (y/N)"
  - Nothing exists → full cold-start intro + "Run? (y/N)"
- **Removed duplicate `_run_coldstart` call** — was being called twice on fast-path (once inside the fast-path block, once at the global footer); consolidated to the single footer call.

---

## [3.9.13] — 2026-03-05

### Improved
- **Cold-start classification quality** — two-pass classifier in `code_analyzer.py`:
  - **Pass 1 (path heuristics):** high-confidence pattern matching on filename/path before any embedding call. Supabase edge functions → `api`, `test_*` / `*.spec.*` → `tests`, `config`/`settings` → `setup`, `utils`/`helpers` → `best-practices`, etc. Zero model cost, ~90% confidence.
  - **Pass 2 (embedding):** only runs for files not resolved by path heuristics. Uses new code-specific category templates tuned to what source code looks like (not documentation), replacing the doc-oriented `CATEGORY_TEMPLATES` that caused `changelog` over-classification.
- Result: `changelog` bucket correctly narrows to actual release note files instead of dominating the distribution on large mixed codebases.

---

## [3.9.12] — 2026-03-05

### Fixed
- Cold-start `y` answer was ignored when a cached report already existed. The cache check ran before checking `_COLDSTART_ANSWER`, so `y` (explicit re-run) was silently overridden by Case 1 (cache exists → skip). Fixed decision order:
  - `n` → always skip, print manual commands
  - not set (fast-path) → smart: cache→skip, src+no cache→run, nothing→ask
  - `y` → always run regardless of cache (re-clone + re-analyze)

---

## [3.9.11] — 2026-03-05

### Fixed
- `_run_coldstart: command not found` on fast-path. Both cold-start functions (`_run_coldstart`, `_do_coldstart_analysis`) were defined inside the `else` branch of the full install/update path, so they were not in scope when the fast-path called `_run_coldstart`. Moved both definitions to the top of the script (after the helper functions), before any conditional logic.

---

## [3.9.10] — 2026-03-05

### Fixed
- `LATEST_VERSION` was fetched from `https://raw.githubusercontent.com/.../main/...` which is served by GitHub's CDN with a cache TTL of several minutes. After a push, the CDN still served the old version, so `RUNNING_VERSION == LATEST_VERSION` and the fast-path triggered even though a newer version existed. Removed the HTTP fetch entirely — `LATEST_VERSION` is now simply `$_FW_VERSION` (the version embedded in the installer script itself). The installer is always re-pinned to the latest tag via the `curl|bash` self-update at startup, so `_FW_VERSION` is always the true latest. No HTTP call, no cache issue, no false fast-path.

---

## [3.9.9] — 2026-03-05

### Fixed
- **Cold-start runs on fast-path and for additional projects** — previously the cold-start question and analysis only ran on the full install/update path. When `install.sh` detected the correct version already running (fast-path), no cold-start was offered. Same issue when running from a different project directory: the source repo was never cloned and analysis never ran.

### Changed
- Cold-start logic extracted into a shared `_run_coldstart()` function called from **all three paths** (fast-path, update, fresh install).
- **Smart detection** — `_run_coldstart` now checks three states before deciding what to do:
  1. Cache `/data/coldstart-<project>.md` exists → report it's ready, skip silently
  2. `/src/<project>` cloned but no cache → run analysis immediately (no prompt)
  3. Nothing exists → ask the question (default N)

---

## [3.9.8] — 2026-03-05

### Added
- **Cold-start report caching** — `analyze_codebase()` now caches the report to `/data/coldstart-<project>.md` after the first run. Subsequent calls return the cached report instantly (<1s) instead of re-running the full 20-30s analysis. Call with `force=True` to regenerate after significant codebase changes.
- Installer now also writes the cache file during the initial cold-start run, so the first MCP call by any agent is instant.

### Changed
- `analyze_codebase()` now accepts an optional `force` parameter (default `False`).

---

## [3.9.7] — 2026-03-05

### Added
- **Cold-start report in agent Session Setup** — all four instruction templates (`AGENTS.md`, `.cursor/rules/flaiwheel.mdc`, `CLAUDE.md`, `.github/copilot-instructions.md`) now include a step in the Session Setup that tells the agent to call `analyze_codebase("/src/<project>")` on its first session. This gives every connected AI agent (Cursor, Claude Code, VS Code Copilot) an automatic structural overview of the codebase before it starts working — zero tokens, zero manual setup.

### Changed
- Tool count reference in `CLAUDE.md` template updated from 27 to 28.

---

## [3.9.6] — 2026-03-05

### Fixed
- Cold-start `analyze_codebase()` in the installer was calling `curl -X POST http://localhost:8081/tools/...` — but port 8081 is the **MCP SSE endpoint**, not a REST API. Every curl call returned "Not Found", the Python JSON parser failed silently, and the result was always empty. That's why the warm-up loop and analyze call both timed out after 180 seconds despite the model being ready.
- Replaced the entire HTTP approach with `docker exec python3 -c "..."` which runs the analyzer directly inside the container using the same code the MCP tool uses. No HTTP, no protocol mismatch, no warm-up needed — the embedding model is loaded inline as part of the exec. Tested: completes in ~20 seconds on a running container.

---

## [3.9.5] — 2026-03-05

### Fixed
- Cold-start `analyze_codebase()` was retrying the tool call but the embedding model was never actually loaded. `SentenceTransformerEmbeddingFunction` (ChromaDB) lazy-loads the model weights on the **first embed call**, not at container startup. The `/health` endpoint returns 200 as soon as the web server is up — long before the model is ready. The installer now explicitly **warms up the model** first by calling `search_docs("warmup")` and waiting until it returns a valid result (up to 3 minutes / 36 × 5s). Only then is `analyze_codebase()` called, guaranteeing the model is loaded and the report is generated.

---

## [3.9.4] — 2026-03-05

### Fixed
- Cold-start `analyze_codebase()` call in the installer now retries for up to 90 seconds (18 × 5s) instead of giving up immediately. On a fresh install the embedding model may still be downloading/loading when the call is made — the previous single-shot attempt would always fail and print "Report not available yet". Now prints a progress line and retries until the model is ready.

---

## [3.9.3] — 2026-03-05

### Fixed
- `LATEST_VERSION` in the fast-path check was fetched from the pinned tag (`v${_FW_VERSION}`) instead of `main`. If the user ran a cached installer from a previous session (with an older `_FW_VERSION`), `LATEST_VERSION` matched the running container and the fast-path triggered — silently skipping the update prompt even when a newer version existed. Now always fetches from `main` so the comparison reflects the true latest release.

---

## [3.9.2] — 2026-03-05

### Fixed
- Cold-start analysis prompt was placed after the final summary block, meaning it appeared **after** the long Docker rebuild — the user had already left by then. The prompt is now asked upfront (right after the embedding model selection), before the rebuild starts. All questions are gathered interactively first; the clone/analyze executes at the very end once the container is healthy.

---

## [3.9.1] — 2026-03-05

### Added
- **Cold-start one-time source repo clone** — `install.sh` now prompts at the end of install/update: `Run cold-start source code analysis? (y/N)`. Default is **N** so routine updates are unaffected. If confirmed, the installer performs a clean `git clone --depth 1` of the project's own source repo (derived from the already-known `OWNER/PROJECT` git remote) into `/src/<project>` inside the Docker container. GitHub token is reused automatically for private repos. After cloning, `analyze_codebase("/src/<project>")` is invoked via the MCP HTTP endpoint and the bootstrap report is printed inline.
- Manual fallback instructions are printed on skip or clone failure so the user always knows how to run it later.

### Changed
- `_FW_VERSION` in `install.sh` updated to `3.9.1` (was stuck at `3.8.3`).

---

## [3.9.0] — 2026-03-05

### Added
- **`analyze_codebase(path)`** — new MCP tool (28th tool) for zero-token cold-start analysis of legacy source code directories. Runs entirely server-side inside the Docker container. Uses Python's built-in `ast` module for Python parsing (no new dependencies), regex extraction for TypeScript/JavaScript, the existing MiniLM embedding model for nearest-centroid classification against Flaiwheel's 9 knowledge categories, and the existing cosine similarity deduplication pipeline (threshold 0.92). Returns a single `bootstrap_report.md` with: language distribution, inferred category map, top 20 files ranked by documentability score (docstrings, import density, public API surface, entry-point name patterns), near-duplicate file pairs, and undocumented directories. Reduces cold-start agent token cost by ~90% on large legacy repos.
- **`src/flaiwheel/code_analyzer.py`** — new module with zero new dependencies. Exports `CodebaseAnalyzer`, `format_codebase_report`, and extraction helpers `_extract_python`, `_extract_ts_js`, `_score_documentability`, `_walk_repo`.
- 20 new tests in `tests/test_code_analyzer.py` covering walker, Python/TS extractors, scoring, analyzer, deduplication, and report formatting.

### Changed
- Total MCP tools: 27 → 28.
- Test suite: 239 → 259 tests.

---

## [3.8.3] — 2026-03-04

### Fixed
- Installer now reconciles project registration in all paths (fast-path, update mode, fresh install). Previously, if a project was removed via the Web UI and `install.sh` was re-run, the container came back healthy but the project was silently missing from the registry. The installer now checks the `/api/projects` list and re-registers the current project if it is absent, in both the fast-path and the post-update-rebuild path.
- Fast-path project check now checks existence before POSTing, eliminating spurious "project may already exist" warnings on re-runs.

---

## [3.8.2] — 2026-03-04

### Fixed
- Installer temp file (`/tmp/flaiwheel-install-*.sh`) left behind after `curl | bash` could cause `mktemp: mkstemp failed: File exists` on subsequent runs. Now cleans up stale temp files before creating a new one, includes PID in the filename to prevent concurrent-run collisions, and schedules deletion of the temp file immediately after `exec` (the running process holds an open fd so execution continues unaffected).

---

## [3.8.1] — 2026-03-04

### Fixed
- Project creation via web UI no longer auto-indexes on add. `setup_new_project()` previously called `_initial_index()` immediately after cloning the knowledge repo, polluting the vector DB before the user had a chance to review content. Indexing is now intentionally deferred — the user must trigger it explicitly via "Git Pull + Reindex" or the `reindex()` MCP tool. Bootstrap indexing on server restart (existing projects) is unaffected.
- Aligned `__version__` in `src/flaiwheel/__init__.py` with `pyproject.toml` (was `3.8.0`, correctly bumped from `3.8.0` to `3.8.1`).

---

## [3.6.1] — 2026-03-03

### Fixed
- Web UI Client Configuration panel: added VS Code and Claude Code CLI tabs; fixed Claude Desktop tab (was showing SSE format, now correctly shows `mcp-remote` stdio bridge via `npx`).

---

## [3.6.0] — 2026-03-03

### Added
- **VS Code / GitHub Copilot support** — installer writes `.vscode/mcp.json` with native SSE config (no bridge, no Node.js required). Requires VS Code 1.99+ with GitHub Copilot. Works project-scope.
- **`.github/copilot-instructions.md`** — generated in project root with Flaiwheel session rules and MCP connection check instructions for VS Code Copilot.
- VS Code added to all installer summary output variants (FAST_PATH, UPDATE_MODE, fresh install).
- VS Code added to README Quick Start installer list, After Install table, and Manual Setup section.

---

## [3.5.0] — 2026-03-03

### Added
- **Claude Desktop (macOS app)** — installer auto-configures `~/Library/Application Support/Claude/claude_desktop_config.json` using `mcp-remote` as a stdio→SSE bridge. Requires Node.js/npx. Falls back with manual instructions if npx is absent.
- **Claude Code CLI** — installer auto-runs `claude mcp add --transport sse --scope project flaiwheel ...` if the `claude` CLI is on PATH. Falls back with a boxed `ACTION REQUIRED` prompt if not.
- **`CLAUDE.md`** — generated in project root with a first-session `/mcp` connection check; the AI agent proactively prompts the user with the registration command if Flaiwheel is not connected.
- **`.mcp.json`** — generated in project root for Claude Code CLI project-scope MCP config.
- **`AGENTS.md`** — generated in project root for all other agents.

### Fixed
- `mcp-proxy` replaced by `mcp-remote` for Claude Desktop bridge — `mcp-proxy` treated the SSE URL as a process to spawn (`ENOENT`); `mcp-remote` correctly acts as a stdio client connecting to a remote SSE endpoint.
- Test `test_execute_move_stages_targeted_paths` — filter used tuple comparison against list (`[:2] == ("git","add")`), always returning empty.
- Test `test_setup_keyword_path` — corrected expected value from `"docs"` to `"setup"` for `ops/install-guide.md`.

---

## [3.4.7] — 2026-03-03

### Fixed
- **Claude Desktop**: switched from `mcp-proxy` to `mcp-remote` as the stdio→SSE bridge. `mcp-proxy` treated the URL as a command to spawn (`ENOENT`). `mcp-remote` correctly connects to a remote SSE endpoint and exposes it as a local stdio server — which is what Claude Desktop requires.

---

## [3.4.6] — 2026-03-03

### Fixed
- **Claude Desktop crash on launch** — the previous release used `{"type":"sse","url":"..."}` which is not a valid format for Claude Desktop's `claude_desktop_config.json`. Claude Desktop only supports `stdio` servers. The installer now uses `mcp-proxy` as a stdio→SSE bridge: `{"command":"npx","args":["-y","mcp-proxy","http://localhost:8081/sse"]}`. Requires Node.js/npx; gracefully skipped with instructions if not available.

---

## [3.4.5] — 2026-03-03

### Improved
- `install.sh`: when `claude` CLI is not on PATH, print a prominent boxed `ACTION REQUIRED` prompt with the exact command to run — no longer a quiet `info` line that is easy to miss.
- `CLAUDE.md` template (written to user projects) and this repo's own `CLAUDE.md`: added a `⚠️ First-time setup` section that instructs the AI agent to check `/mcp` at session start and proactively tell the user to run the registration command if Flaiwheel is not connected.

---

## [3.4.4] — 2026-03-03

### Added
- `install.sh` now auto-registers Flaiwheel with the Claude Code CLI if `claude` is available on `$PATH`. Zero manual steps needed — the installer calls `claude mcp add --transport sse --scope project flaiwheel ...` automatically and prints `✓` in the summary. Falls back gracefully with the manual command if the CLI is not installed.

---

## [3.4.3] — 2026-03-03

### Fixed
- `install.sh` and `CLAUDE.md` now include the one-time Claude Code trust command (`claude mcp add --transport sse --scope project flaiwheel ...`) in the post-install instructions. Without this step the `.mcp.json` is silently ignored by Claude Code due to its project-scope security approval requirement.

---

## [3.4.2] — 2026-03-03

### Added
- `install.sh` now generates `.mcp.json` and `CLAUDE.md` in the project root so Claude Code connects to Flaiwheel and follows the same behavioral workflow as Cursor — both agents share one knowledge base out of the box.

### Fixed
- Test `test_execute_move_stages_targeted_paths`: filter used tuple comparison against a list (`[:2] == ("git", "add")`), always returning empty — corrected to list comparison.
- Test `test_setup_keyword_path`: expected `"docs"` for `ops/install-guide.md` which contains the `install` token; corrected expectation to `"setup"` to match actual classifier behaviour.

---

## [3.4.1] — 2026-03-03

### Fixed
- Search miss rate in the telemetry dashboard could exceed 100% because `search_bugfixes` calls were counted in the miss numerator but excluded from the denominator (`t.searches` only). Denominator now uses `t.searches + t.bugfix_searches`, consistent with the "Searches" stat box display.

---

## [3.4.0] — 2026-03-02

### Fixed
- `_path_category_hint` bugfix branch now uses the same token-based approach as all other categories — removes inconsistent regex-first detection path.

### Notes
- `install.sh` reads version dynamically from `__init__.py` — no stale hardcodes.
- `CHANGELOG.md` added to repo root for GitHub browsing.

---

## [3.3.0] — 2026-03-02

### Changed
- Path-based document classification now uses token-based signal extraction with confidence scores, avoiding substring false positives (e.g. `apiary` no longer maps to `api`).
- Bootstrap execution stages only touched files (`git add -- <paths>`) — no more global `git add -A` or hard-reset rollback patterns.
- `quality._detect_category` and `bootstrap._consensus` now share the same signal model via `_path_category_hint`.

### Added
- `FileInfo.category_by_path_confidence` field carries path confidence through the classification pipeline.
- Regression tests for false-positive path detection and scoped git staging behavior.

---

## [3.2.0] — 2026-03-01

### Added
- **Persistent telemetry** — MCP tool telemetry survives container restarts and updates.
- **Impact metrics API** — `GET /api/impact-metrics` tracks estimated time saved and regressions avoided.
- **CI guardrail ingestion** — CI can post PR outcomes to `POST /api/telemetry/ci-guardrail-report`.
- **Web UI impact card** — 30-day dashboard for time saved, regressions avoided, guardrail findings.

---

## [3.0.0] — 2026-02-28

### Added
- **Behavioral Directives** — Four machine-level directives (`SILENT_BACKGROUND_SEARCH`, `AUTO_CLOSE_THE_LOOP`, `REUSE_BEFORE_RECREATE`, `FILE_CONTEXT_PRELOAD`) force AI agents to use Flaiwheel silently without being asked.
- **post-commit git hook** — Every `fix:`, `feat:`, `refactor:`, `perf:`, `docs:` commit is captured as a structured knowledge doc automatically. Works from any editor, no credentials required.
- **`get_file_context(filename)`** — New MCP tool (#27) pre-loads spatial knowledge for any source file before editing. Complements `get_recent_sessions()` for full temporal + spatial context.
- REST endpoints: `POST /api/capture-commit`, `GET /api/search/by-file`.

### Stats
- 230 tests, 27 MCP tools, 2 new REST endpoints.

---

## [2.x] — Earlier

For 2.x release notes see the [GitHub Releases page](https://github.com/dl4rce/flaiwheel/releases).
