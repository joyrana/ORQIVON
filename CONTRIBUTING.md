# Contributing to ORQIVON

Thank you for helping. ORQIVON is open source under the [Apache License 2.0](LICENSE), and
contributions of every size are welcome: bug reports, docs, skills, domain packs, integrations and
core features.

## Where to start

The [help wanted list](ROADMAP.md#help-wanted) has self-contained pieces of work, each with the files to look
at and how to tell it is done. Comment on or open an issue so that two people don't do the same one.

## Before you start

- **Small fixes** (typos, docs, an obvious bug): open a pull request directly.
- **Anything larger** (a new feature, a new skill or agent, a schema or API change): open an issue
  or a discussion first, so we can agree the approach before you invest time. Significant design
  choices are recorded as [architecture decision records](docs/decisions).
- **Security issues**: never in a public issue. See [SECURITY.md](SECURITY.md).

## Development setup

You need Python 3.12+, Node.js 22, PostgreSQL 16 and Linux or macOS.

```bash
./setup.sh        # dependencies, configuration, database, sandbox, schema and demo accounts
./dev.sh          # API, worker and web together on http://localhost:5173
```

Or run everything in containers with `docker compose up --build` (see the README's quick start).

## Making a change

1. Fork the repository and create a branch from `main` (`feat/...`, `fix/...`, `docs/...`).
2. Keep each pull request to one coherent change. Never push to `main` directly.
3. Write [Conventional Commits](https://www.conventionalcommits.org): `feat:`, `fix:`, `docs:`,
   `test:`, `refactor:`, `ci:`, `chore:`.
4. Sign off every commit (see below).
5. Run the checks CI runs:

   ```bash
   make check        # lint, types and tests for the API and the web app
   make evals        # offline evaluation suites; baselines may only go up
   make openapi      # if you changed the API: regenerate openapi.json and the web client
   make licences     # if you added a dependency
   ```

6. Open a pull request using the template, explain what changed and why, and link the issue.

### Standards

- **Tests come with the change.** Bug fixes include a test that fails without the fix.
- **Evaluation baselines are never lowered** to make a change pass; raise them in a reviewed change.
- **Every requirement, rule and criterion must stay traceable** to its source. Model output is
  validated against schemas and grounded in the source document; keep it that way.
- **Dependencies** must use a licence on the allow-list in `scripts/licenses.py`.
- **New skills** follow the [skill authoring guide](docs/skills/authoring.md). **New domain packs**
  follow the format in `services/api/src/agentic_sdlc/knowledge/domains/` and cite a public source
  for every fact. Never contribute material you are not free to share, such as an employer's
  internal documents.
- **Work you did while employed** may belong to your employer. Check your contract, or get written permission,
  before you sign off.

## Developer Certificate of Origin (DCO)

We use the [Developer Certificate of Origin 1.1](https://developercertificate.org) instead of a
contributor licence agreement. By signing off a commit, you certify that you wrote the change or
otherwise have the right to submit it under the project's licence.

Sign off by adding `-s` to `git commit`, which appends a line with your name and email:

```
Signed-off-by: Your Name <you@example.com>
```

Use your real name. A CI check rejects pull requests with commits that are not signed off. To fix
earlier commits on your branch: `git rebase --signoff main` and force-push the branch.

## Reviews and merging

A maintainer reviews every pull request. All CI checks must pass. We merge with a squash or merge
commit and credit you in the release notes. See [GOVERNANCE.md](GOVERNANCE.md) for how decisions
are made.

## Community

Be kind and constructive. Everyone taking part is expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md).
