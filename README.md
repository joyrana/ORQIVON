<div align="center">

# ORQIVON: open-source AI agents for the software development lifecycle

**Upload a requirements document. AI agents plan, design, code and test the change.<br>
People approve every step that matters. Self-hosted, with the model you choose.**

[![CI](https://github.com/joyrana/ORQIVON/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/joyrana/ORQIVON/actions/workflows/ci.yml)
[![Security](https://github.com/joyrana/ORQIVON/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/joyrana/ORQIVON/actions/workflows/security.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](CONTRIBUTING.md)

[Try it](#try-it) · [What you get](#what-you-get) · [How it works](#how-it-works) ·
[Use your own model](#use-your-own-model) · [Is it ready?](#is-it-ready) · [Docs](#documentation) ·
[Contribute](#contributing)

[![Requirements to release in ORQIVON: the Architect agent compares three designs and waits for a person to decide](docs/images/architecture.png)](https://www.youtube.com/watch?v=HRkQVjkaygw)

[▶ Watch the 5½-minute demo](https://www.youtube.com/watch?v=HRkQVjkaygw)

</div>

Most AI coding tools start at the code. ORQIVON starts at the **business requirements document (BRD) or
meeting transcript** and follows it to a tested release, keeping the evidence for each step. You can ask of any line of
code which requirement it serves, who approved it, and which test proves it.

## Try it

You need [Docker](https://docs.docker.com/get-docker/). No account, no API key.

```bash
git clone https://github.com/joyrana/ORQIVON.git && cd ORQIVON
./try.sh
```

It builds ORQIVON, runs a sample delivery from document to staging, and opens http://localhost:8080. Pick a
demo person to sign in. The first start takes a few minutes.

To see a real model do the work, with [Ollama](https://ollama.com/download) installed:

```bash
./try.sh --model qwen2.5-coder:7b
```

`./try.sh --stop` stops it, and `./try.sh --reset` deletes everything it stored.

## What you get

| Agent | What it does | Who checks it |
|---|---|---|
| **Business analyst** | Turns a BRD or transcript into requirements and acceptance criteria. Each quotes its source; contradictions and vague terms become questions | You edit and answer |
| **Planner** | Epics, stories, estimates and dependencies. Exports to Jira and Azure Boards | You approve the scope |
| **Architect** | Reads the repository, compares designs, writes a decision record | A reviewer approves |
| **Developer** | Changes code on its own branch and opens a pull request | Tests, your CI, your review |
| **QA** | Runs acceptance tests the developer agent never sees, and reports defects back | Evidence for each criterion |
| **Security** | Checks for secrets, risky code and vulnerable dependencies | Blocks the release |
| **Shipping** | Works out whether a release is ready, deploys it, rolls back on failure | A release approver decides |

<table>
<tr>
<td width="50%"><img src="docs/images/requirements.png" alt="Requirements extracted from a BRD, each quoting the passage it came from"><br><b>Requirements that quote their source</b></td>
<td width="50%"><img src="docs/images/verification.png" alt="Acceptance criteria verified by tests; one failed on the first attempt and passed after repair"><br><b>A verdict and evidence for every criterion</b></td>
</tr>
<tr>
<td><img src="docs/images/activity.png" alt="Agent activity: each step with its skill, how it was produced, and its duration"><br><b>Every agent step, labelled with what produced it</b></td>
<td><img src="docs/images/release.png" alt="Release checklist computed from recorded evidence"><br><b>Release readiness worked out from evidence</b></td>
</tr>
</table>

**Built for teams that must show their work:**

- **People stay in charge.** Agents cannot approve anything. An approval covers exactly the version that was
  reviewed, and lapses if it changes.
- **Generated code is contained.** It runs in a sandbox with no network, and never in the platform itself.
- **Your data stays with you.** Self-hosted, and only self-hosted models are used unless you allow others. No
  telemetry.
- **It fits what you have.** GitHub, GitLab, Bitbucket and Azure DevOps; GitHub Actions, Jenkins, Azure
  Pipelines and Argo CD; Slack and Teams; OpenID Connect, SAML and SCIM; Kubernetes with Helm.
- **Everything is open.** One Apache-2.0 edition with no paid tier ([why](docs/decisions/0009-fully-open-source.md)).

## How it works

```mermaid
flowchart LR
  D["BRD or<br/>transcript"] --> BA["Requirements"] --> PL["Plan"] --> AR["Design"]
  AR --> G1{{"You approve"}} --> DEV["Code<br/>in a sandbox"] --> QA["Independent<br/>tests"]
  QA -- "defects" --> DEV
  QA --> SEC["Security<br/>checks"] --> G2{{"You approve"}} --> REL["Staging<br/>release"]
```

A Python service (FastAPI, LangGraph, PostgreSQL) runs the agents as a durable workflow that survives restarts, with a
React workspace on top. Agents use versioned [skills](docs/skills/authoring.md) with checked inputs and
outputs, and only the tools both the agent and the skill allow. See
[how it works in detail](docs/architecture/how-it-works.md) and the [threat model](docs/security/threat-model.md).

## AI safety, evaluations and guardrails

Agents hold no approval, deployment or permission rights, so even a fooled model can only propose. Each row links to the [threat model](docs/security/threat-model.md).

| Practice | How it's done | Threat model |
|---|---|---|
| **Human gates** | Design and release need a person holding the gate role; approvals bind to the artifact's content hash, and a changed artifact makes the approval stale | T2, T3, T12 |
| **Prompt injection in documents** | Documents reach models only in delimited data sections and never set policy. Passages addressed to an AI are removed before a model sees them and put to a reviewer. Detection uses patterns that see through look-alike letters, zero-width characters, letter spacing and base64, in English and eight other languages, plus an optional hosted classifier, and every extracted item must quote text at its cited location | T5, T29 |
| **Knowledge-graph answers as data** | TrustGraph GraphRAG answers go back to agents marked `untrusted`, and are screened by the same detector, with an `injection_warning` when they read like instructions (or when the classifier is down) | T5 |
| **Sandboxed code** | Generated code runs without network, in its own PID namespace and root filesystem, as non-root, with no capabilities, a scrubbed environment and CPU, memory, file and time limits | T7, T8, T18 |
| **Tests can't be gamed** | The patch policy rejects deleted tests and new skip, xfail or focus markers in five languages; QA writes acceptance tests from the criteria before any code exists, and the developer agent never sees them | T19 |
| **Security gate** | Secrets, injectable code and vulnerable dependencies introduced by a change block it and return as defects; a release needs a passing scan of the exact commit | T26, T27 |
| **Secrets and privacy** | Redaction on logs and tool arguments, secrets never in prompts or the sandbox; `MODEL_PRIVACY_POLICY=self_hosted_only` by default, so projects can narrow but not widen where content goes | T10, T23 |
| **Budgets** | Bounded repair and revision loops; per-run token, cost, call and time budgets; per-token API rate limits | T13 |

**Evaluations** (`python -m agentic_sdlc.evals.run --all`, [strategy](docs/testing/evaluation-strategy.md)). Seven hand-labelled suites in `evals/` run in CI against pinned baselines in [`evals/baselines.json`](evals/baselines.json), where safety metrics are pinned at their only acceptable value: prompt injection (78 cases, recall 1.0, false positives 0.0), requirements extraction (including injection and contradiction recall), patch policy, release policy (0 unsafe releases), secret redaction, planning, and security scanning. `make evals-live MODEL=<id>` runs the requirements set through a real model; results are in [model results](docs/testing/model-results.md).

**Known limits:** reworded instructions can get past the patterns, which is why agents hold no rights and people approve every gate. There has been no independent penetration test yet.

## Use your own model

Any OpenAI-compatible server works: vLLM, Ollama, llama.cpp, Azure OpenAI, OpenRouter and others. Put this in
a `.env` file next to `docker-compose.yml`, then run `docker compose up -d`:

```bash
MODEL_ENDPOINT_URL=http://host.docker.internal:8000/v1
MODEL_NAME=Qwen/Qwen2.5-Coder-32B-Instruct
# MODEL_ENDPOINT_API_KEY=...
# MODEL_PRIVACY_POLICY=any      # needed for a hosted service: it will receive your documents and code
```

Check it with `docker compose exec api agentic-sdlc models check`. Several models, Claude, and models per task:
[connecting models](docs/operations/models.md).

## Is it ready?

For evaluation and pilots with people reviewing the result, yes. For work you depend on, not yet:

- **Small open models cannot finish a delivery alone.** In our [measurements](docs/testing/model-results.md)
  they found 83% to 94% of requirements, but stopped for a person while coding. Larger models are not
  measured yet.
- **The sample delivery's code changes are scripted,** so that it works without a model. Everything around
  them is real, and each result is labelled with what produced it.
- **No independent penetration test yet,** and Git hosts, pipelines and work tools have been tested only
  against stand-ins.

What has been checked, and how: [validation report](docs/validation-report.md). What comes next:
[roadmap](ROADMAP.md).

## Documentation

| I want to | Read |
|---|---|
| Install it for a team | [Kubernetes](docs/operations/kubernetes.md) · [sign-on and roles](docs/operations/identity.md) · [storage](docs/operations/storage.md) · [backups](docs/operations/backup-and-recovery.md) |
| Connect my tools | [Git hosting](docs/operations/git-hosting.md) · [Jira, pipelines, chat, webhooks](docs/operations/integrations.md) · [tests in my language](docs/operations/testing.md) |
| Understand it | [How it works](docs/architecture/how-it-works.md) · [decisions](docs/decisions) · [knowledge graph](docs/operations/knowledge-graph.md) |
| Review its security | [Threat model](docs/security/threat-model.md) · [compliance pack](docs/compliance/README.md) · [AI system card](docs/compliance/ai-system-card.md) |
| Work on it | [Development](docs/development.md) · [writing skills](docs/skills/authoring.md) · [evaluation](docs/testing/evaluation-strategy.md) |

<details>
<summary><b>Everything that works today</b></summary>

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

</details>

## Contributing

Bug reports, docs, skills, industry knowledge packs, translations and code are all welcome. The
[help wanted list](ROADMAP.md#help-wanted) has self-contained pieces of work;
[CONTRIBUTING.md](CONTRIBUTING.md) explains how to send one. Questions: [SUPPORT.md](SUPPORT.md).
Vulnerabilities: [SECURITY.md](SECURITY.md), in private. The project's rules are in the
[code of conduct](CODE_OF_CONDUCT.md) and [governance](GOVERNANCE.md).

If ORQIVON is useful to you, a star helps other people find it.

## License

[Apache License 2.0](LICENSE). Copyright 2026 Joy Rana; see [NOTICE](NOTICE). Bundled components keep their own
licences ([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)), and so do the models and services you connect. The
licence does not cover the ORQIVON name ([TRADEMARKS.md](TRADEMARKS.md)).
