# How it works

The whole system in diagrams: its parts, the path of a delivery, what each agent may do, and how generated
code is contained. For design detail see the [system overview](system-overview.md) and
[agent workflows](agent-workflows.md).

## Architecture

A modular monolith: one Python package serves the API and runs workflows in a separate worker.
Generated code never runs in either process ([ADR-0001](../decisions/0001-modular-monolith.md)).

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
([ADR-0002](../decisions/0002-postgres-job-queue-and-checkpoints.md)).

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

Skills are YAML manifests in [`skills/`](../../skills), loaded only from the repository, with
schema-validated inputs and outputs, budgets, retries and evaluation criteria. A changed manifest
must bump its version. See the [authoring guide](../skills/authoring.md) and
[ADR-0003](../decisions/0003-skill-strategies-and-honest-labeling.md).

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

The [threat model](../security/threat-model.md) covers 36 threats with their controls and
verification status, plus the residual risks. Highlights:

- Approvals are human-only, role-checked and bound to content hashes; production is disabled by default.
- Uploads are checked against size limits, zip bombs and entity expansion; injected instructions in documents are flagged, never followed.
- The sandbox runs in its own minimal root filesystem: no host file outside `/usr`, the toolchains and the
  one workspace is visible. It refuses to run with an unprotected toolchain. The Docker backend can run
  under gVisor. Repository content cannot configure platform git.
- The audit log is immutable at the database level; logs and tool arguments are redacted.

## Architecture decision records

| ADR | Decision | Status |
|---|---|---|
| [0001](../decisions/0001-modular-monolith.md) | Modular monolith with a separate worker and sandbox boundary | Accepted |
| [0002](../decisions/0002-postgres-job-queue-and-checkpoints.md) | PostgreSQL for the job queue, event log and LangGraph checkpoints | Accepted |
| [0003](../decisions/0003-skill-strategies-and-honest-labeling.md) | Skill execution strategies and labeling of non-model output | Accepted |
| [0004](../decisions/0004-retrieval-without-pgvector.md) | Defer pgvector; structured locators and Postgres full-text search | Accepted |
| [0005](../decisions/0005-namespace-sandbox.md) | Sandbox backends: Linux namespaces (verified) and Docker (deployments) | Accepted |
| [0006](../decisions/0006-authentication.md) | Token authentication now, OIDC later; RBAC policy in the backend | Accepted |
| [0007](../decisions/0007-knowledge-graph.md) | Knowledge graph on an SDLC ontology, with TrustGraph as an optional addition | Accepted |
| [0008](../decisions/0008-domain-packs.md) | Domain packs: sourced industry knowledge for the BA agent | Accepted |
| [0009](../decisions/0009-fully-open-source.md) | One open-source edition: no paid tier, licence keys or contributor licence agreement | Accepted |

New decisions go in `docs/decisions/NNNN-title.md` with context, decision, consequences and status.
