# Developing ORQIVON

How to run it from source, debug it and check a change. To just try it, use `./try.sh`
([README](../README.md#try-it)). To contribute, also read [CONTRIBUTING.md](../CONTRIBUTING.md).

## Run from source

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

Current results are in the [validation report](validation-report.md); the strategy is in
[evaluation-strategy.md](testing/evaluation-strategy.md).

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

## Screenshots

`docs/images` is made from the running product. After a visible change, start `./try.sh` and run
`node screenshots.mjs` in `apps/web`.
