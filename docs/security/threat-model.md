# Threat Model

Method: STRIDE over the trust boundaries below. Each threat lists the control and its
verification status. "Residual" lists what is not mitigated.

## Assets

Source documents (may contain confidential business information), requirements and design
artifacts, repository contents, credentials (Git tokens, deployment tokens, model API keys),
approval records, audit log, deployment targets.

## Trust boundaries

1. Browser ↔ API (authenticated users of varying roles).
2. API/worker ↔ untrusted content (uploaded documents, repository files, model output).
3. Worker ↔ sandbox (generated/untrusted code execution).
4. Platform ↔ external systems (Git hosting, CI/CD, model endpoints).

## Threats and controls

| # | Threat | Control | Status |
|---|---|---|---|
| T1 | Spoofed user / stolen token | Opaque tokens, sha256-hashed at rest, expiry + revocation; HTTPS required outside dev | Implemented; OIDC SSO with PKCE, full ID-token validation, single-use state, verified email, no account takeover by email; SCIM deactivation revokes all sessions (`test_sso_scim.py`) |
| T2 | Agent approves its own work | Approvals require a *human* principal holding the gate role; service accounts have no roles | Verified by tests |
| T3 | Approval for a different artifact than reviewed | Approval binds to content hash; changed artifact → request `stale`, decision 409 | Verified by tests |
| T4 | Cross-project data access | Every route resolves project membership; deny by default | Verified by tests |
| T5 | Prompt injection in documents | Content is passed to models only inside delimited data sections; system policy never sourced from documents; passages addressed to an AI are removed before a model sees the document and put to a reviewer, found by patterns that see through common disguises and by an optional classifier; extracted items must quote text that exists at the cited locator; TrustGraph GraphRAG answers are returned to agents marked untrusted and screened by the same detector | Verified (`evals/injection`, `test_taint_and_injection.py`); reworded instructions get past the patterns (residual) |
| T6 | Malicious DOCX (zip bomb, XXE, path traversal) | Size limit, zip entry count/uncompressed-size limits, magic check, `python-docx` (lxml with entity resolution disabled), no archive extraction to disk | Verified by tests |
| T7 | Generated code escapes / exfiltrates | Sandbox: separate network namespace (no network), PID namespace, non-root uid, `no_new_privs`, all capabilities dropped, masked secret paths, scrubbed environment, CPU/memory/file/process limits, wall-clock timeout | Verified by tests (namespace backend) |
| T8 | Sandbox reads host files | Namespace backend builds a fresh root (read-only `/usr`, toolchains, dependency caches, a minimal generated `/etc` plus a short read-only allow-list, private `/dev` `/proc` `/tmp`, the one workspace) and `pivot_root`s into it; the old root is detached. Docker backend: read-only image root, optional gVisor (`SANDBOX_DOCKER_RUNTIME=runsc`) | Verified by tests: a world-readable host file and another run's workspace are not visible; root, `/usr` and toolchain are read-only. The masking-only fallback (`SANDBOX_ISOLATED_ROOT=false`) is shown by a test to be weaker |
| T9 | Path traversal via patches / filenames | Patch paths validated (no absolute, no `..`, no `.git/`); upload filenames never used as paths | Verified by tests |
| T10 | Secret leakage to logs/events/prompts | Redaction filter on logs and tool-invocation arguments; secrets never placed in model prompts or sandbox env | Verified for redaction; review-based elsewhere |
| T11 | Tampering with audit log | DB trigger rejects UPDATE/DELETE on `audit_events`; hourly hash-chained seals reveal changes made by a database superuser if the seals are also kept elsewhere | Verified by tests |
| T12 | Unauthorized deployment | Production adapter disabled by default; release gate requires `release_approver`; deploy adapter refuses without an approved, non-stale decision | Verified by tests |
| T13 | Resource exhaustion (runaway loops, cost) | Bounded repair/revision loops; per-run token/cost/call/time budgets; per-token API rate limiting | Verified by tests (loops, budgets, rate limit) |
| T14 | Replayed / duplicate commands | Job dedup keys; single active run per project; spurious resumes do not advance a gate | Verified by tests |
| T15 | Supply chain | Pinned dependency ranges; `pip-audit` and `npm audit --audit-level=high` in CI | Running in CI; two low-severity npm advisories open (KaTeX via Mermaid, no fix without a Mermaid downgrade) |
| T16 | Privileged skill modification by untrusted input | Skills load only from the repository `skills/` directory at startup; no API to install skills | Verified by design (no endpoint) |
| T17 | Repository content configures platform git (e.g. a committed `.gitconfig` + `.gitattributes` filter runs a command on `git add`) | Every platform git process uses a private HOME and `GIT_CONFIG_GLOBAL` written by the platform; system config ignored; hooks disabled | Verified by tests (`test_git_hardening.py`); found during Phase 8 review, exploit reproduced on the earlier code |
| T18 | Sandboxed code modifies the sandbox toolchain to persist into later runs | Toolchain owned by root, no group/other write, no POSIX ACLs; the sandbox refuses to start otherwise | Verified by tests; found when CI runners granted write via inherited ACLs |
| T19 | Patch weakens the test suite to pass verification | Patch policy rejects deleted test files, net removal of test functions and new skip/xfail/disabled/focus markers in Python, Go, JavaScript, Java and C#; acceptance tests are written by QA from the criteria before any code exists and never shown to the developer agent | Verified by tests and the `patch_policy` evaluation |
| T20 | Git hosting credential leaks or is misused | Credentials only in the worker's environment/files, never in the DB; passed to git as a per-URL extraHeader via `GIT_CONFIG_*` env (not argv, not disk); sent only to the connection's own host (clone-URL host check, API base check, no redirects); redacted from errors; GitHub App tokens are per repository, least permission, one hour | Verified by tests (`test_remote_git.py`) |
| T21 | Platform pushes over, or merges into, protected code | Pushes only `asw/` branches, never forced; no merge operation exists; per-connection `operations` allow-list (read / push / pull_request / checks) | Verified by tests |
| T22 | Release on code the host's CI has not passed | Release readiness requires the host's CI to be green on the exact released commit (configurable to a warning per project); red CI escalates | Verified by tests |
| T23 | Model endpoint receives project content it should not | `MODEL_PRIVACY_POLICY=self_hosted_only` by default; external endpoints must be declared and their models labelled external; projects can narrow, not widen | Verified by tests |
| T24 | Worker pod privileges abused on Kubernetes | The worker gets only the capabilities namespace creation needs (SYS_ADMIN, SETUID, SETGID, SETPCAP, CHOWN, FOWNER, DAC_OVERRIDE, KILL); code under test gets none, runs as an unprivileged uid in its own root filesystem; no service-account token; no inbound traffic; optional gVisor RuntimeClass; worker-only secrets kept off the API | Chart policy checked in CI; sandbox tests run under exactly the chart's capability set |
| T25 | Backup leaks or is tampered with | Backups written owner-only and atomically; SHA-256 per part checked before restore touches anything; restore refuses non-empty targets and newer schemas; DB password passed via PGPASSWORD, not argv; off-cluster copy and encryption at rest documented | Verified by tests (`test_backup.py`) |
| T26 | An agent (or a person) ships a secret, injectable code or a vulnerable dependency | Security agent scans the cumulative change after regression; introduced findings at or above the project's severity (and any new secret) block and return as defects through the bounded repair loop; release requires a passing scan of the exact release commit; existing findings are shown to the approver; an incomplete scan escalates | Verified by tests (`test_repo_scanning.py`, `test_security_gate.py`) and the `security_scanning` evaluation (recall 1.0, false positives 0.0) |
| T27 | Risk acceptance used to wave findings through | Only project owners and release approvers, only people, only for findings a scan of the project actually reported, with a recorded reason; audited and revocable; committed critical credentials cannot be accepted | Verified by tests |
| T28 | Integrations leak credentials or project content | Connections declared by the operator only; credentials from environment variables, never stored or returned; requests only to the declared host, https, no redirects; chat messages carry titles and links only; backlog export sends backlog content the project chose to export | Verified by tests (`test_worktools.py`) |
| T29 | Malicious PDF or Confluence page | PDFs: structure, encryption, size and page-count checks before parsing; scripts, actions and attachments ignored (text only); pure-Python parser, no rendering. Confluence storage format parsed as text with macros' parameters dropped; imported content goes through the same injection checks as uploads | Verified by tests; parser DoS bounded by size and page limits (residual) |
| T30 | Deployment pipeline misused to ship an unapproved or wrong build | Targets declared by the operator only, each limited to the environments it lists; a project can bind only a declared target; trigger only after a non-stale approval of the exact release content; the pipeline receives the commit and artifact SHA-256 and success is accepted only for that revision; smoke checks of the artifact and the health URL re-verified; production needs `production_deploy_enabled` and its own approval; trigger token from the worker environment, never stored, logged or returned | Verified by tests (`test_deployments.py`) against fake GitHub, Jenkins, Azure DevOps and Argo CD servers; a pipeline that deploys something other than what it was handed is outside the platform's control (residual) |
| T31 | Data kept longer than allowed, or destroyed by mistake or malice | Retention settings applied daily; project deletion needs the owner or an administrator, the typed key and a grace period in which it can be cancelled; the audit trail survives; people can be exported and pseudonymised | Verified by tests (`test_data_lifecycle.py`); free text that names a person, backups and external systems are outside erasure (residual) |
| T32 | A leaked API token | Read or write scope, optional single project, enforced expiry, last use shown, revocable; no token can approve, manage members, accept risks, delete projects or mint tokens | Verified by tests (`test_token_scopes_mfa.py`) |
| T33 | An approver's stolen or unattended session | `APPROVAL_MFA_GATES` requires a second factor within a set time, proven by signed ID-token claims (`amr`/`acr` and `auth_time`); missing proof refuses | Verified by tests; off by default, and it depends on the identity provider's claims (residual) |
| T34 | Someone reads or alters files in storage directly | Optional envelope encryption (AES-256-GCM, master key in Vault or KMS), bound to the file's key so files cannot be swapped; every read checks the content hash, encrypted or not | Verified by tests (`test_storage.py`); off by default, and the database holds extracted text (residual) |
| T35 | Forged, replayed or redirected sign-in answers | SAML: signed assertions only, library checks in strict mode plus our own for request binding and audience; one use per sign-in; every sign-in bound to the browser by an HttpOnly cookie | Verified by tests (`test_saml.py`, 16 attacks); not yet tried against commercial providers (residual) |
| T36 | An administrator abuses or loses control of the workspace | Administrators cannot approve or change deliverables; changes need a session, are audited, and nobody can remove their own access; release gates can require several people | Verified by tests (`test_admin_and_policy.py`) |

## Residual risks (honest list)

- The namespace sandbox shares the host kernel; a kernel vulnerability could break isolation.
  For untrusted code on shared hosts, use the Docker backend with gVisor (`runsc`).
- Dev authentication mode seeds known tokens; it refuses to start when `APP_ENV=production`.
- Injection detection by patterns misses reworded instructions (0 of 5 in our own test set); a classifier
  (`INJECTION_GUARD_URL`) is optional and none has been measured. The real control is that
  documents cannot change policy, tools or permissions.
- Built-in data-flow analysis covers Python, JavaScript and TypeScript, one file at a time; other languages
  have line patterns only. Add a SARIF analyser (Semgrep, CodeQL) for depth.
- Contradiction detection is heuristic: recall is 1.0 on the 20 labelled cases, but unusual
  synonyms for the same subject can still be missed.
