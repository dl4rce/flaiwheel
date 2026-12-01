# Manual local-service E2E

Before a release, run **Actions → Local service E2E → Run workflow** on the
release candidate branch. The workflow builds the production `Dockerfile` from
that checkout before installing test dependencies, then runs
`tests/integration/test_local_service.py` with `FLAIWHEEL_LOCAL_E2E=1` and
`FLAIWHEEL_E2E_IMAGE=flaiwheel:local-e2e`.

The GitHub-hosted runner provides Docker; no repository secrets, registry push,
or external knowledge repository are required. Dependency/image downloads and
the first local embedding-model download require network access. The disposable
service harness owns container and volume cleanup.

Add real Docker/MCP/Web feature regressions to this suite as features land. A
green run validates the scenarios present in the suite, not unimplemented
feature coverage. This manual workflow does not automatically gate releases;
review its successful run for the exact release candidate commit.
