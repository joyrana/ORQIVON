# Changelog

Notable changes to ORQIVON. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Open-source project files: contributing guide with DCO sign-off, code of conduct, security
  policy, support, governance and trademark notes, issue and pull request templates, CODEOWNERS
  and Dependabot.
- Release workflow: tagging `vX.Y.Z` publishes signed container images and the Helm chart to GitHub
  Container Registry and creates a GitHub release.
- DCO check on pull requests.
- Compliance pack (data flows, control mapping, AI system card), API versioning policy, roadmap, and guides
  for SAML through a broker and for rotating secrets.
- Monthly model budgets for a project (Settings) and the whole workspace (`MAX_COST_USD_PER_MONTH`).
- Helm: optional autoscaling for the API and web, disruption budgets for workers and web, and a Grafana
  dashboard.
- Database connection pool settings (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`,
  `DB_POOL_RECYCLE_S`).
- API tokens people create themselves: read-only or read and write, optionally for one project, always
  expiring. `create-token` issues one on the server for a first administrator or break-glass access.
- Approval gates can require a recent second factor (`APPROVAL_MFA_GATES`), verified by the identity
  provider.
- Data lifecycle: retention settings, project deletion with a grace period, `export-user` and
  `erase-user` commands, and workspace-wide audit export (`GET /api/v1/audit/export`).
- Security workflow: CodeQL, gitleaks over the full history, image vulnerability scans and OpenSSF
  Scorecard.

### Changed
- Every install path (CI, `setup.sh`, `make setup`, container images) installs exactly what
  `services/api/uv.lock` pins; image dependencies are hash-checked.
- Finished runs' checkpoints and background jobs are now deleted after 30 days, and dead tokens after
  90. Set the `RETENTION_*_DAYS` settings to 0 before upgrading to keep them.
- The worker has its own image, `ghcr.io/joyrana/orqivon-worker`; the API image no longer carries
  pytest. Helm: set `image.worker` if you mirror images.
- The Helm chart now defaults to the published images (`ghcr.io/joyrana/orqivon-api` and
  `orqivon-web`).

### Fixed
- Under load, API requests could wait on each other for a second database connection until they timed
  out. Rate limiting now has its own small pool.
- Projects with any history could not be deleted: the foreign key from the append-only audit trail
  made the database refuse. The trail now keeps the ids of deleted projects.

## [0.1.0]

First public version: requirements intake from BRDs and transcripts, backlog, architecture,
model-backed coding in a sandbox, testing, verification, security gate, release gate and
deployment through your own pipeline, with human approvals throughout. See the README.
