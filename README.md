<div align="center">

# ORQIVON

**From a business requirements document to a verified, approved staging release, carried out by
specialized agents with humans in charge of every consequential decision.**

[![Watch the product demo](https://img.shields.io/badge/%E2%96%B6%20Watch%20the%20product%20demo-YouTube-FF0000?logo=youtube&logoColor=white)](https://www.youtube.com/watch?v=HRkQVjkaygw)

[![CI](https://github.com/joyrana/ORQIVON/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/joyrana/ORQIVON/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](CONTRIBUTING.md)
![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-durable%20workflows-1C3C3C)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)
![Fluent UI](https://img.shields.io/badge/Fluent%20UI-v9-0078D4)
<br>
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![mypy](https://img.shields.io/badge/types-mypy-2A6DB2)
![Tests](https://img.shields.io/badge/tests-pytest%20%C2%B7%20Vitest%20%C2%B7%20Playwright-6E9F18)
![Evals](https://img.shields.io/badge/evals-baseline%20gated-8A2BE2)
[![Conventional Commits](https://img.shields.io/badge/Conventional%20Commits-1.0.0-FE5196?logo=conventionalcommits&logoColor=white)](https://www.conventionalcommits.org)
[![ADRs](https://img.shields.io/badge/ADRs-9-informational)](docs/decisions)

[Product demo](#product-demo) · [What works](#what-works-today) · [Architecture](#architecture) ·
[Lifecycle](#delivery-lifecycle) · [Security](#security-model) · [Quick start](#quick-start) ·
[Quality](#quality-gates) · [ADRs](#architecture-decision-records) · [Roadmap](#roadmap) ·
[Contributing](#contributing)

</div>

## Product demo

[![ORQIVON product demo on YouTube: a BRD to a verified, approved staging release](https://img.youtube.com/vi/HRkQVjkaygw/maxresdefault.jpg)](https://www.youtube.com/watch?v=HRkQVjkaygw)

A 5½-minute walkthrough of the real product: requirements that quote their sources, planning and
architecture, human approvals, sandboxed build and QA with a defect found and repaired, and a staging
release computed from evidence, plus the Business Analyst agent running on a local model.

![Architecture review: the Architect agent's options with trade-offs, waiting on a human decision](docs/images/architecture.png)

## Principles

- **Skill-driven, workflow-backed.** Agents run versioned skills with JSON-schema contracts
  inside a durable LangGraph workflow that survives restarts.
- **Least privilege.** A tool call succeeds only if both the agent and the skill allow it, scoped
  to one project, and every call is recorded with redacted arguments.
- **Untrusted by default.** Documents, repository files, tool results and model output are data,
  never instructions. Generated code runs only in a sandbox with its own minimal filesystem and no network.
- **Evidence over assertion.** Acceptance is decided from independent test evidence for the exact
  commit. Criteria without a test are reported as *unverifiable*, never as passed.
- **Humans decide.** Architecture, implementation scope and releases need a person in the right
  role, bound to the exact version they reviewed. Agents cannot approve anything.
- **Honest labels.** Every result records whether it came from a model, rules, a mock or a scripted
  fixture, and the UI shows it.

## What works today

The first vertical slice runs end to end, in CI, through the browser and through the Docker
Compose stack:

| # | Step | Who |
|---|---|---|
| 1 | Create a project and staff it with people in roles | Owner |
| 2 | Upload a BRD (`.docx`) or meeting transcript | Engineer |
| 3 | Extract requirements, rules, open questions and acceptance criteria, each quoting its source passage | Business Analyst agent |
| 4 | Review and edit acceptance criteria (versioned) | Reviewer |
| 5 | Plan an epic with dependent stories, estimates and milestones | Planner agent |
| 6 | Inspect the repository, compare design options, write an ADR | Architect agent |
| 7 | Approve that exact architecture version | Reviewer |
| 8 | Change code in a disposable clone, commit to an agent branch, run developer tests in the sandbox | Developer agent |
| 9 | Run an independent acceptance suite against the exact commit | QA agent |
| 10 | Map each criterion to evidence; failures become reproducible defects; bounded repair | BA Verification and QA agents |
| 11 | Re-run regression on the repaired commit | QA agent |
| 12 | Compute release readiness from recorded evidence only | Shipping agent |
| 13 | Approve the release to staging | Release approver (only) |
| 14 | Deploy atomically with integrity, smoke and health checks, rolling back on failure | Shipping agent |
| 15 | Record everything in an immutable audit trail; production stays disabled by policy | Platform |

> [!IMPORTANT]
> **What is real and what is not.** No model ships with the product. Connect any OpenAI-compatible
> endpoint (vLLM serving Qwen, Azure OpenAI, OpenRouter...) and the agents use it; `agentic-sdlc models check`
> verifies a deployment. **Small open models have been measured** on CI runners: they read requirements
> well (83% to 94% found) but none finished a delivery without a person ([results](docs/testing/model-results.md)).
> Larger models have not been measured. Pull requests are tested against a *scripted* model server, which
> proves how the platform handles model output, not a model's quality. Without a model, skills use
> deterministic rule-based strategies, and the sample repository's changes come from a **scripted fixture**.
> Every result is labeled with what produced it. See the [validation report](docs/validation-report.md) and
> [connecting models](docs/operations/models.md).

## Architecture

A modular monolith: one Python package serves the API and runs workflows in a separate worker.
Generated code never runs in either process ([ADR-0001](docs/decisions/0001-modular-monolith.md)).

```mermaid
flowchart LR
  subgraph Client
    UI["Web workspace<br/>React 19 · Fluent UI v9<br/>typed OpenAPI client"]
  end
  subgraph Platform["agentic_sdlc (Python)"]
    API["API · FastAPI /api/v1<br/>auth · RBAC · rate limit<br/>audit · SSE events"]
    WK["Worker<br/>LangGraph delivery graph<br/>job queue consumer"]
    SK["Skill runtime<br/>manifests · schemas<br/>tool gateway · budgets"]
    MR["Model router<br/>registry · license · cost"]
  end
  subgraph Isolation
    SB["Sandbox<br/>namespaces · own root · no network<br/>non-root · rlimits"]
  end
  PG[("PostgreSQL 16<br/>records · audit log<br/>job queue · checkpoints")]
  OS[("Object store<br/>content-addressed")]
  GIT[("Git origins<br/>agent/&lt;run&gt; branches")]
  STG[("Staging<br/>atomic releases")]
  LLM["Model endpoint<br/>OpenAI-compatible<br/>(optional)"]

  UI -- "REST + SSE" --> API
  API --> PG
  API --> OS
  API -- enqueue --> PG
  WK -- "claim (SKIP LOCKED)" --> PG
  WK --> SK
  SK --> MR
  MR -.-> LLM
  SK -- "tests · smoke · health" --> SB
  WK -- "platform-only git" --> GIT
  WK -- deploy --> STG
```

<details>
<summary><b>Module map</b></summary>

| Module | Responsibility |
|---|---|
| `core` | settings, database, hashing, errors, structured logging with redaction, tracing, storage, hardened git environment |
| `auth` | token authentication, principals, role → permission policy (deny by default) |
| `audit`, `events` | immutable audit log (a DB trigger forbids UPDATE/DELETE); typed events and SSE |
| `projects`, `documents`, `requirements`, `backlog` | domain services for each step of discovery and planning |
| `skills`, `skills_impl` | manifest contract, registry, runtime, tool gateway, skill implementations |
| `models` | model registry, providers, router, token accounting |
| `architecture`, `approvals` | proposals, ADRs, plans; version-bound approval requests and decisions |
| `execution` | sandbox backends, git workspaces, test runner, coding agents |
| `releases` | readiness policy, artifacts, deployment adapters, rollback |
| `workflows` | job queue, worker, intake and delivery graphs |
| `evals` | offline evaluation suites and baseline gate |

</details>

## Delivery lifecycle

### Agents and hand-offs

Solid arrows are implemented. The dashed arrow is implemented but switched off by default.

```mermaid
flowchart TB
  H(["Human: create project · upload BRD / transcript"]) --> BA["Business Analyst agent<br/>requirements · rules · open questions · criteria"]
  BA --> CQ{"Blocking questions?"}
  CQ -- "yes: human resolves" --> CQ
  CQ -- no --> PL["Planner agent<br/>epics · stories · dependencies · estimates"]
  PL --> AR["Architect agent<br/>repo analysis · options · ADR · plan"]
  AR --> G1{{"Human approval<br/>architecture"}}
  G1 -- "changes requested" --> AR
  G1 -- approved --> G2{{"Human approval<br/>implementation scope"}}
  G2 -- approved --> DEV["Developer agent<br/>isolated workspace · patch · agent branch"]
  DEV --> QA["QA agent<br/>independent acceptance tests"]
  QA --> BAV["BA Verification agent<br/>criterion-by-criterion verdicts"]
  BAV -- "defects found" --> BUG["Defects with reproduction steps<br/>linked bug work items"]
  BUG -- "bounded repair" --> DEV
  BAV -- verified --> REG["QA: regression on repaired commit"]
  REG --> SEC["Security agent<br/>secrets · code rules · vulnerable dependencies"]
  SEC -- "introduced findings" --> BUG
  SEC -- clean --> PR["Pull request on the Git host<br/>waits for its CI"]
  PR --> SH["Shipping agent<br/>readiness from evidence"]
  SH --> G3{{"Human approval<br/>release to staging"}}
  G3 -- approved --> DEP["Deploy staging: built-in or your pipeline<br/>GitHub Actions · Jenkins · Azure Pipelines · Argo CD<br/>verify · rollback"]
  DEP --> AUD(["Audit trail · release record · traceability"])
  G3 -- "request changes" --> BUG
  DEP -. "production (off until enabled; own approval)" .-> PROD(["Production"])
```

### Workflow states

The delivery run is one LangGraph graph with Postgres checkpoints, so it resumes after a crash or
restart. Any stage can **escalate**, which stops the run with a recorded reason for a human
([ADR-0002](docs/decisions/0002-postgres-job-queue-and-checkpoints.md)).

```mermaid
stateDiagram-v2
  [*] --> snapshot_inputs
  snapshot_inputs --> clarification_gate
  clarification_gate --> clarification_gate: blocking questions open
  clarification_gate --> plan_backlog: clear
  plan_backlog --> analyze_repository
  analyze_repository --> propose_architecture
  propose_architecture --> architecture_gate
  architecture_gate --> propose_architecture: changes requested
  architecture_gate --> plan_implementation: approved
  architecture_gate --> [*]: rejected
  plan_implementation --> implementation_gate
  implementation_gate --> implement: approved
  implementation_gate --> [*]: rejected
  implement --> qa_tests
  qa_tests --> ba_verification
  ba_verification --> create_defects: defects
  create_defects --> implement: repair (bounded)
  ba_verification --> regression: verified
  regression --> release_readiness
  release_readiness --> release_gate: eligible
  release_gate --> deploy_staging: approved
  release_gate --> [*]: rejected
  deploy_staging --> post_deploy_verification
  post_deploy_verification --> finalize
  finalize --> [*]
```

### Approval gates

Approvals bind to the artifact's version and content hash. Editing the artifact makes a pending
request stale, and agents and authors cannot approve their own work.

```mermaid
sequenceDiagram
  autonumber
  participant W as Worker (graph)
  participant DB as PostgreSQL
  participant API as API
  actor R as Reviewer
  W->>DB: checkpoint · create approval request (artifact v2, sha256)
  W-->>W: interrupt(): run waits, no thread held
  R->>API: GET /approvals
  API-->>R: request + "Approve v2" (or why this person can't decide)
  R->>API: POST decision {approved, comment}
  API->>API: role check · separation of duties · version and hash still current?
  API->>DB: decision + audit event · enqueue delivery.resume
  W->>DB: claim job · per-run advisory lock
  W->>W: Command(resume) → next stage
```

<details>
<summary><b>Traceability model</b></summary>

Every artifact links back to the passage it came from and forward to the evidence that verifies it.

```mermaid
erDiagram
  SOURCE_DOCUMENT ||--|{ DOCUMENT_VERSION : versions
  DOCUMENT_VERSION ||--|{ DOCUMENT_BLOCK : "located blocks"
  DOCUMENT_BLOCK ||--o{ REQUIREMENT : "quoted by"
  REQUIREMENT ||--|{ ACCEPTANCE_CRITERION : has
  REQUIREMENT }o--o{ BACKLOG_ITEM : "planned as"
  ACCEPTANCE_CRITERION }o--o{ BACKLOG_ITEM : "covered by"
  WORKFLOW_RUN ||--o{ CODE_CHANGE : "attempts"
  CODE_CHANGE ||--o{ TEST_RUN : "tested by"
  TEST_RUN ||--o{ VERIFICATION_RESULT : "cited as evidence"
  ACCEPTANCE_CRITERION ||--o{ VERIFICATION_RESULT : "verdict per attempt"
  ACCEPTANCE_CRITERION ||--o{ DEFECT : "failed as"
  DEFECT |o--o| BACKLOG_ITEM : "bug item"
  WORKFLOW_RUN ||--o{ RELEASE : produces
  RELEASE ||--o{ DEPLOYMENT : "deployed as"
  APPROVAL_REQUEST ||--o{ APPROVAL_DECISION : decided
```

</details>

## Agents, skills and tools

| Agent | Skills | Tools it may call | Deliverable |
|---|---|---|---|
| Business Analyst | `brd-analysis`, `transcript-analysis` | `documents.read` | Requirements with source references, open questions, criteria |
| Planner | `backlog-decomposition`, `effort-estimation`, `dependency-analysis` | `requirements.read`, `backlog.read` | Backlog, dependency graph, milestones, estimates |
| Architect | `repository-exploration`, `architecture-design`, `adr-generation`, `implementation-planning` | `repo.read`, `requirements.read`, `backlog.read` | Options, ADR, implementation plan |
| Developer | `code-generation` | `repo.read`, `repo.workspace`, `sandbox.exec`, `fixtures.read` | Reviewed change on `agent/<run>` |
| BA Verification | `acceptance-verification` | `requirements.read`, `evidence.read` | Per-criterion verdicts |
| QA | `regression-testing`, `bug-triage` | `sandbox.exec`, `repo.workspace`, `evidence.read`, `requirements.read` | Test runs, defects |
| Shipping | `release-readiness`, `deployment-validation` | `evidence.read`, `release.read`, `sandbox.exec` | Release record, deployment evidence |

```mermaid
flowchart LR
  A["Agent allow-list"] --> X{"tool ∈ agent ∩ skill?"}
  S["Skill manifest allow-list"] --> X
  X -- no --> D["Denied · recorded"]
  X -- yes --> P{"Same project?"}
  P -- no --> D
  P -- yes --> T["Tool runs · call recorded<br/>(arguments redacted)"]
```

Skills are YAML manifests in [`skills/`](skills), loaded only from the repository, with
schema-validated inputs and outputs, budgets, retries and evaluation criteria. A changed manifest
must bump its version. See the [authoring guide](docs/skills/authoring.md) and
[ADR-0003](docs/decisions/0003-skill-strategies-and-honest-labeling.md).

## Security model

Generated code takes one path, and the platform never executes it:

```mermaid
flowchart LR
  P["Patch<br/>(model or fixture)"] --> R{"Policy review<br/>paths · binaries · symlinks<br/>credentials · plan scope<br/>test weakening"}
  R -- violation --> E["Escalate to a human"]
  R -- ok --> G["Platform-only git workspace<br/>private HOME and config · hooks off"]
  G --> X["Export commit<br/>without .git"]
  X --> S["Sandbox<br/>own minimal root (pivot_root) · no network<br/>non-root · no caps · rlimits · timeout"]
  S --> V["Evidence<br/>JUnit + hash-checked results"]
```

The [threat model](docs/security/threat-model.md) covers 36 threats with their controls and
verification status, plus the residual risks. Highlights:

- Approvals are human-only, role-checked and bound to content hashes; production is disabled by default.
- Uploads are checked against size limits, zip bombs and entity expansion; injected instructions in documents are flagged, never followed.
- The sandbox runs in its own minimal root filesystem: no host file outside `/usr`, the toolchains and the
  one workspace is visible. It refuses to run with an unprotected toolchain. The Docker backend can run
  under gVisor. Repository content cannot configure platform git.
- The audit log is immutable at the database level; logs and tool arguments are redacted.

## Quick start

### Docker Compose

```bash
docker compose up --build
open http://localhost:8080                                         # sign in with a token below
python3 scripts/smoke_slice.py --base-url http://localhost:8080    # optional: all 15 steps over HTTP
```

```mermaid
flowchart LR
  B["Browser :8080"] --> N["web · nginx<br/>static UI · /api proxy"]
  N --> A["api · uvicorn<br/>uid 10001"]
  M["migrate · one-shot<br/>alembic + seed"] --> DB[("db · postgres:16")]
  A --> DB
  W["worker · root + CAP_SYS_ADMIN<br/>for sandbox namespaces"] --> DB
  A --- V[("appdata volume")]
  W --- V
```

### Kubernetes (production)

Install a published release ([releases](docs/operations/releases.md)), or the chart from a checkout:

```bash
kubectl -n agentic-sdlc create secret generic agentic-sdlc-secrets --from-literal=DATABASE_URL=...
helm install asw oci://ghcr.io/joyrana/charts/agentic-sdlc --version <version> -n agentic-sdlc -f my-values.yaml
# or, from this repository:
helm install asw infrastructure/helm/agentic-sdlc -n agentic-sdlc -f my-values.yaml
```

Bring your own PostgreSQL and `ReadWriteMany` storage. The chart runs migrations as a hook,
keeps the API non-root with a read-only root filesystem, gives the worker only the
capabilities the sandbox needs, and can schedule backups. Guide:
[docs/operations/kubernetes.md](docs/operations/kubernetes.md).

### Local development

Requires Python 3.12+, Node 22+ and `git`; PostgreSQL 16 (or Docker, which `setup.sh` uses to start
one). Linux runs generated tests in a namespace sandbox (`unshare`, asks for `sudo` once); macOS uses
the Docker sandbox with the `orqivon-sandbox:1` image, which `setup.sh` builds (`make sandbox-image`).

```bash
./setup.sh           # once (safe to re-run): dependencies, .env, database, sandbox, schema, sign-ins
./dev.sh             # API, worker and web app together; Ctrl-C stops all
```

Open http://localhost:5173 and sign in with a development token (below). `dev.sh` labels each
process's output, writes it to `var/logs/{api,worker,web}.log`, applies new migrations on start and
reloads the API when Python files change.

| Command | What it does |
|---|---|
| `./dev.sh --debug` | DEBUG logs (jobs, workflow stages, sandbox commands, model calls) and Python debuggers: API on port 5678, worker on 5679. In VS Code use **Attach to API**, **Attach to worker** or **Attach to API and worker** (`.vscode/launch.json`). The API does not auto-reload while debugging. |
| `./dev.sh --debug --wait` | start the API and worker only once a debugger is attached (to break on startup code) |
| `./dev.sh --sql` | also log every database query |
| `./dev.sh --no-worker` / `--no-web` | run only part of the stack |
| `./dev.sh --api-port 8001 --web-port 5174` | other ports (a second checkout side by side) |
| `./setup.sh --help`, `./dev.sh --help` | all options |

Logs are human-readable when run this way (`LOG_FORMAT=text`); deployments keep the default JSON.
The individual steps are still available as `make` targets (`make api`, `make worker`, `make web`,
`make test`, `make lint`, `make typecheck`).

<details>
<summary><b>Development sign-in tokens</b> (refused when <code>APP_ENV=production</code>)</summary>

| Token | Person | Role in the demo |
|---|---|---|
| `dev_owner` | Olu Owner | project owner; approves implementation scope |
| `dev_engineer` | Eni Engineer | uploads sources, starts runs |
| `dev_reviewer` | Rae Reviewer | approves architecture |
| `dev_qa` | Quinn QA | reviews test evidence and defects |
| `dev_approver` | Ari Approver | release approver (staging) |
| `dev_auditor` | Aud Auditor | read-only audit access |
| `dev_admin` | Ada Admin | platform admin (reads, cannot approve) |

**Demo:** sign in as the owner, create a project, add people under **Settings**, register the
sample repository `sample-task-service`, upload `samples/documents/task-title-validation-brd.docx`
under **Sources**, and start a run from **Agent activity**. Approvals appear for the right person.

</details>

<details>
<summary><b>Connecting a model</b></summary>

Set `MODEL_ENDPOINT_URL` (and `MODEL_ENDPOINT_API_KEY` if needed) to an OpenAI-compatible endpoint,
for example vLLM serving `Qwen/Qwen2.5-Coder-32B-Instruct`, then run `agentic-sdlc models check`.
Several endpoints (self-hosted and hosted) can be declared side by side; hosted ones are used only
when `MODEL_PRIVACY_POLICY=any`. A code model lets the Developer agent work on any repository and
the QA agent write the independent acceptance suite. Measure a model on the labelled dataset with
`make evals-live MODEL=<model_id>`. Full guide: [docs/operations/models.md](docs/operations/models.md).

</details>

## Quality gates

Every pull request runs the full pipeline:

```mermaid
flowchart LR
  PR(["Pull request"]) --> BE & FE & IMG
  BE["Backend<br/>ruff · mypy · alembic check<br/>pytest as root (sandbox tests must run)<br/>evals vs baselines · OpenAPI drift · pip-audit"]
  FE["Frontend<br/>ESLint · Prettier · tsc<br/>typed-client drift · Vitest · build · npm audit"]
  IMG["Container images<br/>API/worker · web"]
  CMP["Compose smoke<br/>15 steps over HTTP"]
  BE & FE --> E2E["Browser E2E<br/>15 steps, one person per role"]
  PR --> CMP
```

| Layer | Where |
|---|---|
| Unit, integration, contract, workflow, security, end-to-end | `services/api/tests` (real PostgreSQL; no SQLite fallback) |
| Offline evaluations with committed baselines | `evals/`, `python -m agentic_sdlc.evals.run --all` |
| Frontend unit | `apps/web/src/**/*.test.tsx` |
| Browser E2E | `apps/web/e2e` (Playwright) |
| Deployment smoke | `scripts/smoke_slice.py` |

```bash
make check     # ruff, mypy, ESLint, Prettier, tsc, pytest, Vitest
make evals     # evaluation suites against evals/baselines.json
```

Current results are in the [validation report](docs/validation-report.md); the strategy is in
[evaluation-strategy.md](docs/testing/evaluation-strategy.md).

## Architecture decision records

| ADR | Decision | Status |
|---|---|---|
| [0001](docs/decisions/0001-modular-monolith.md) | Modular monolith with a separate worker and sandbox boundary | Accepted |
| [0002](docs/decisions/0002-postgres-job-queue-and-checkpoints.md) | PostgreSQL for the job queue, event log and LangGraph checkpoints | Accepted |
| [0003](docs/decisions/0003-skill-strategies-and-honest-labeling.md) | Skill execution strategies and labeling of non-model output | Accepted |
| [0004](docs/decisions/0004-retrieval-without-pgvector.md) | Defer pgvector; structured locators and Postgres full-text search | Accepted |
| [0005](docs/decisions/0005-namespace-sandbox.md) | Sandbox backends: Linux namespaces (verified) and Docker (deployments) | Accepted |
| [0006](docs/decisions/0006-authentication.md) | Token authentication now, OIDC later; RBAC policy in the backend | Accepted |
| [0007](docs/decisions/0007-knowledge-graph.md) | Knowledge graph on an SDLC ontology, with TrustGraph as an optional addition | Accepted |
| [0008](docs/decisions/0008-domain-packs.md) | Domain packs: sourced industry knowledge for the BA agent | Accepted |
| [0009](docs/decisions/0009-fully-open-source.md) | One open-source edition: no paid tier, licence keys or contributor licence agreement | Accepted |

New decisions go in `docs/decisions/NNNN-title.md` with context, decision, consequences and status.

## Roadmap

What comes next is in [ROADMAP.md](ROADMAP.md). For security and risk reviewers: [compliance pack](docs/compliance/README.md) and [API versioning policy](docs/api-policy.md).

Known gaps, stated plainly ([full table](docs/implementation-plan.md#3a-gaps-against-the-phase-definitions)):

- [x] Release gate "request changes" becomes a defect for the Developer agent; a new candidate returns to the gate
- [x] Model-backed coding and QA test generation on any repository; multiple model endpoints; live model check
- [x] Model-backed requirement extraction measured by the evaluation harness (`make evals-live`)
- [x] Single sign-on with OpenID Connect or SAML, roles from directory groups, SCIM provisioning ([identity](docs/operations/identity.md))
- [x] Remote repositories on GitHub, GitLab, Bitbucket and Azure DevOps: verified changes become pull requests, and release waits for the host's CI ([git hosting](docs/operations/git-hosting.md))
- [x] Tests in Go and Node.js run in the sandbox; Jest, Vitest, Maven, Gradle and .NET reports parsed ([testing](docs/operations/testing.md))
- [x] Self-hosted on Kubernetes: Helm chart, readiness, Prometheus metrics, OTLP traces, shared rate limits, checksummed backup and restore ([Kubernetes](docs/operations/kubernetes.md), [backup and recovery](docs/operations/backup-and-recovery.md))
- [x] Contradiction detection across synonyms, convertible units and min/max ranges (recall 1.0, no false positives on 20 labelled cases)
- [x] Backlog export to Jira and Azure Boards, Confluence and PDF import, Slack and Teams notifications ([integrations](docs/operations/integrations.md))
- [x] Security gate on every change: secrets, risky code, vulnerable dependencies (offline OSV mirror) and any SARIF analyser; introduced findings go back to the Developer agent ([security scanning](docs/operations/security-scanning.md))
- [x] Deploy through your own pipeline: GitHub Actions, Jenkins, Azure Pipelines or Argo CD, followed to completion, verified and rolled back by redeploying the previous release; production stays behind policy and its own approval ([deployment targets](docs/operations/integrations.md#deployment-targets-github-actions-jenkins-azure-pipelines-argo-cd))
- [x] S3-compatible file storage, and file encryption with keys in Vault or AWS KMS ([storage](docs/operations/storage.md))
- [x] Limited API tokens (read or write, one project, always expiring) and multi-factor authentication on the approval gates you choose ([identity](docs/operations/identity.md))
- [x] Monthly model budgets for a project and the workspace ([models](docs/operations/models.md#spending-limits))
- [x] Data retention, project deletion with a grace period, export and erasure of a person's data, and audit export for a SIEM ([data lifecycle](docs/operations/data-lifecycle.md))
- [x] Knowledge graph on an SDLC ontology: trace any artifact to its sources, see everything a change would touch, find coverage gaps; optional TrustGraph sync for GraphRAG answers and SPARQL ([knowledge graph](docs/operations/knowledge-graph.md))
- [x] Domain packs: a cash-equities pack (terminology, analyst checklists, sourced US/EU/UK/India market rules) that guides the BA agent's questions and answers domain questions through TrustGraph ([domain packs](docs/operations/knowledge-graph.md#domain-packs-industry-knowledge-for-the-ba-agent))
- [x] Administration pages, custom roles, and approvals by several people ([identity](docs/operations/identity.md#custom-roles-and-approval-rules))
- [x] Files in S3 with encryption under Vault or AWS KMS ([storage](docs/operations/storage.md)); restore drills, load tests and service levels ([capacity](docs/operations/capacity.md))
- [x] Idempotency keys, signed webhooks and a tamper-evident audit trail ([API policy](docs/api-policy.md))
- [x] Isolated sandbox root (`pivot_root`), run inside gVisor on a real Kubernetes cluster in CI; single sign-on, S3 and Vault tested against real servers ([what is checked](docs/validation-report.md#checked-against-the-real-thing))

## Repository layout

```
apps/web/                 React + Fluent UI workspace (Vite, TanStack Query, typed OpenAPI client)
services/api/             FastAPI app, worker, skills runtime, migrations, tests
skills/                   skill manifests (YAML), loaded only from this directory
samples/                  sample BRD, transcript, fixture repository, scripted patches
evals/                    labelled datasets and baselines for the offline evaluation suites
infrastructure/docker/    API/worker and web images
infrastructure/helm/      Helm chart for self-hosted Kubernetes installs
infrastructure/config/    example configuration (identity, git connections, alert rules)
scripts/                  smoke test, licence policy, Helm chart checks
tools/helm-render/        dependency-free chart renderer used when helm is not installed
docs/                     plan, architecture, threat model, testing, ADRs, validation report
```

## Contributing

ORQIVON is open source, all of it: there is one edition, with no paid tier, licence keys or usage
reporting to anyone ([ADR-0009](docs/decisions/0009-fully-open-source.md)). Bug reports, docs, skills,
domain packs, translations, integrations and features are welcome. Start with
[CONTRIBUTING.md](CONTRIBUTING.md) and the [help wanted list](ROADMAP.md#help-wanted).

- Discuss larger changes in an issue first; significant decisions get an [ADR](docs/decisions).
- One pull request per change, never direct pushes to `main`, [Conventional Commits](https://www.conventionalcommits.org).
- Sign off commits (`git commit -s`, [DCO](CONTRIBUTING.md#developer-certificate-of-origin-dco)).
- `make check` and `make evals` must pass; baselines are raised in a reviewed change, never lowered to pass.
- Everyone follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report vulnerabilities privately
  ([SECURITY.md](SECURITY.md)). Help: [SUPPORT.md](SUPPORT.md). How decisions are made:
  [GOVERNANCE.md](GOVERNANCE.md). Who maintains it: [MAINTAINERS.md](MAINTAINERS.md). Changes: [CHANGELOG.md](CHANGELOG.md).

## License

[Apache License 2.0](LICENSE). Copyright 2026 Joy Rana; see also [NOTICE](NOTICE). Bundled open-source
components keep their own licences and are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md);
CI fails if a dependency's licence is not on the allow-list in `scripts/licenses.py`. Models, datasets
and services you connect keep their own terms. The licence does not cover the ORQIVON name; see
[TRADEMARKS.md](TRADEMARKS.md).
