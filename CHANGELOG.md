# Changelog

Notable changes to ORQIVON. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-24

The first published release.

**Before you rely on it:** models have been measured only on a small sample repository. gpt-oss-20b finished it in all
three runs; smaller models usually stopped for a person
([results](https://github.com/joyrana/ORQIVON/blob/main/docs/testing/model-results.md)). There has been no
independent penetration test. Git hosts, deployment pipelines and the work-tool connections have only been
tested against stand-ins. TrustGraph is tested against 3.2.1, which its makers still mark as a development
version. See the [AI system card](https://github.com/joyrana/ORQIVON/blob/main/docs/compliance/ai-system-card.md) and
[threat model](https://github.com/joyrana/ORQIVON/blob/main/docs/security/threat-model.md).

### Added
- `./try.sh`: one command that starts everything in Docker with a finished sample delivery, or with a local Ollama
  model (`--model`).
- `MODEL_NAME`: connect any OpenAI-compatible model by name, without a registry file. Docker Compose now passes model
  settings through; before, it ignored them.
- A project website, and screenshots that a script retakes from the running product.
- Knowledge graph on an SDLC ontology: traceability, impact and gap queries, with optional
  [TrustGraph](https://trustgraph.ai) for questions in plain language.
- Domain packs that give the business analyst agent reference knowledge, starting with equities.
- Open-source project files: contributing guide with DCO sign-off, code of conduct, security
  policy, support, governance and trademark notes, issue and pull request templates, CODEOWNERS
  and Dependabot.
- Release workflow: tagging `vX.Y.Z` publishes signed container images and the Helm chart to GitHub
  Container Registry and creates a GitHub release.
- DCO check on pull requests.
- Compliance pack (data flows, control mapping, AI system card), API versioning policy, roadmap, and a guide for
  rotating secrets.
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
- S3-compatible storage for uploads and release artifacts (`STORAGE_BACKEND=s3`), and encryption of stored
  files with keys in Vault, AWS KMS or a variable (`STORAGE_ENCRYPTION`).
- Several API and worker servers without a shared disk (`DATA_DIR_SHARED=false`): files and unpushed agent work go
  to S3, and each server keeps copies it can rebuild.
- `Idempotency-Key` on every `POST`, so a request that timed out can be repeated safely.
- Signed webhooks for workflow events (`webhooks:` in `INTEGRATIONS_FILE`).
- Integration credentials can come from files (`NAME_FILE`, `SECRETS_DIR`, Helm `secretFiles`) and are read
  on every use, so rotating them needs no restart.
- SAML 2.0 sign-in (`saml_providers` in the identity file).
- Custom roles, and approval gates that need several people (`POLICY_FILE`).
- An Administration page and `/api/v1/admin` endpoints for people, API tokens and the audit trail.
- Project owners can remove members in the project settings.
- Traceability page: where an artifact comes from, what it affects, and gaps in coverage.
- Choose domain packs in the project settings.
- Accessibility checks (WCAG 2.1 A and AA rules) on every page in CI, with a statement of what is not yet
  verified.
- Translatable interface, with a first Hindi draft of the main screens.
- Data-flow analysis for Python, JavaScript and TypeScript in the security gate: caller-controlled data reaching
  SQL, a shell, `eval`, file paths, fetched URLs, templates, redirects or HTML.
- An optional classifier for instructions aimed at an AI in uploaded documents (`INJECTION_GUARD_URL`), and an
  evaluation set of attacks and look-alikes.
- `agentic-sdlc restore-drill` and a weekly job (`backup.drill`) that prove the newest backup can be restored.
- Load test, capacity figures and service-level targets with alerts.
- Weekly CI against a real TrustGraph, under load, and for domain packs that are old or have lost a source.
- `values-production.yaml` for the Helm chart, with generated code in gVisor.
- Data processing agreement template.
- Hourly hash-chained seals over the audit trail, and `agentic-sdlc audit-verify` to check them.
- Measurements of real open models, for reading requirements and for a whole delivery, that anyone can repeat.
- CI against real services: Keycloak (OpenID Connect and SAML), an S3 server, Vault, and the Helm chart on
  Kubernetes with and without gVisor.
- One fully open-source edition (ADR-0009), a maintainers file with a route to becoming one, and a help wanted list.

### Changed
- Every install path (CI, `setup.sh`, `make setup`, container images) installs exactly what
  `services/api/uv.lock` pins; image dependencies are hash-checked.
- Finished runs' checkpoints and background jobs are now deleted after 30 days, and dead tokens after
  90. Set the `RETENTION_*_DAYS` settings to 0 before upgrading to keep them.
- The worker has its own image, `ghcr.io/joyrana/orqivon-worker`; the API image no longer carries
  pytest. Helm: set `image.worker` if you mirror images.
- The Helm chart now defaults to the published images (`ghcr.io/joyrana/orqivon-api` and
  `orqivon-web`).
- Every read of a stored file checks that its content matches its hash.

### Fixed
- **A real model gets further.** The developer agent runs the repository's own tests on its change and corrects what it
  broke before handing over. It sees the code its files import. A repair that passes fewer acceptance tests than an
  earlier attempt is undone instead of built upon.
- When a repair needs a file outside the approved scope, the run asks the project owner instead of using up its
  attempts.
- An acceptance criterion that a planning model left out of the backlog was never tested, and nothing said so.
- Files up to 80,000 characters can be changed, with find-and-replace edits above 12,000. The limit was 40,000, and a
  file near it did not fit in an answer.
- Models that think before they answer no longer use up the answer's limit on it, and OpenAI's reasoning models, which
  refuse `max_tokens` and `temperature`, work.
- An answer that is cut off is asked for again, and its tokens count towards the budget: they were recorded as none.
- A retry shows the model the answer that was rejected. A prompt too long for the model's context is refused with a
  message; servers cut it silently, instructions first.
- `MODEL_INPUT_PRICE` and `MODEL_OUTPUT_PRICE` make spending limits apply to a model connected by name.
- A step interrupted just after pushing its branch could never be repeated.
- A worker told to stop while it was still starting went on taking jobs until it was killed in the middle of one.
- The architecture step no longer requires fields its schema does not define, which stopped real models. A skill whose
  schema does so no longer loads.
- Every agent tells the model why its last answer was rejected, and Python that does not parse goes back to it.
- When tests cannot start, the defect says why. A defect that survives a repair stays one record, and the
  developer agent gets only what still fails.
- A failing acceptance test for a requirement that was missed becomes a defect instead of "flaky tests".
- Saving a project's limits erased its `model_privacy` setting, which could let a project restricted to
  self-hosted models use external ones.
- The web image used an abandoned nginx build with known critical vulnerabilities; it now uses the
  maintained one.
- Under load, API requests could wait on each other for a second database connection until they timed
  out. Rate limiting now has its own small pool.
- Projects with any history could not be deleted: the foreign key from the append-only audit trail
  made the database refuse. The trail now keeps the ids of deleted projects.
- The audit export could skip an event if a longer-running transaction recorded a later one first.
- Uploads over 1 MB failed in the Docker Compose setup.

### Security
- Passages that look like instructions to an AI are now removed before a document is sent to a model. Before,
  only the rule-based extractor skipped them; a model was told to ignore them.
- A single sign-on can only be finished in the browser that started it. Before, an attacker could trick
  someone into being signed in to the attacker's account.
- The web app sends a content security policy and other protective headers.
- Requests over the upload limit are refused before they are read, also before sign-in.
- In production, metrics are no longer readable through the ingress when `METRICS_TOKEN` is not set.

## [0.1.0]

Development version, never published as a release: requirements intake from BRDs and transcripts, backlog, architecture,
model-backed coding in a sandbox, testing, verification, security gate, release gate and
deployment through your own pipeline, with human approvals throughout. See the README.
