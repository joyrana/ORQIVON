# Data flows and processing

ORQIVON is software you run yourself. The project operates no service, receives none of your data, and
collects no usage telemetry. In data-protection terms you are the controller, and the ORQIVON project is not
a processor or subprocessor.

```mermaid
flowchart LR
  people[People: browser] -->|HTTPS| api[API]
  scripts[Scripts: API token] -->|HTTPS| api
  idp[Your identity provider] -->|OIDC, SCIM| api
  api --> db[(PostgreSQL)]
  api --> files[(Data volume)]
  worker[Worker] --> db
  worker --> files
  worker --> sandbox[Sandbox: no network]
  worker -.->|prompts| model[Model endpoint]
  worker -.->|clone, push, PR| git[Git host]
  worker -.->|titles, links| chat[Slack, Teams]
  worker -.->|backlog| tracker[Jira, Azure Boards]
  worker -.->|commit, artifact hash| cicd[Your pipeline]
  worker -.->|project graph| tg[TrustGraph]
```

Dotted lines leave ORQIVON. Each is off until you configure it, and goes only to the host you name.

## Data ORQIVON holds

| Data | Personal data? | Where |
|---|---|---|
| Names, email addresses, directory groups, sign-in subject | Yes | PostgreSQL |
| Who approved, edited or started what, and when | Yes | PostgreSQL, including the audit trail |
| Uploaded documents and transcripts | Whatever they contain | Data volume; extracted text in PostgreSQL |
| Requirements, designs, code changes, test results | Usually not | PostgreSQL and data volume |
| Copies of connected repositories | Commit authors | Data volume |
| Model use: tokens, cost, model name | No | PostgreSQL |

Passwords are never held: people sign in at your identity provider. API tokens are stored as hashes.

## Data sent elsewhere

| Destination | What is sent | Control |
|---|---|---|
| Model endpoint | Document sections, requirements, designs and code relevant to the task | `MODEL_PRIVACY_POLICY=self_hosted_only` by default; a project can narrow it, never widen it |
| Git host | Branches and pull requests on connected repositories | Per-connection `operations` |
| Slack, Teams | Titles and links | Per project |
| Jira, Azure Boards | Backlog items | A person starts each export |
| Confluence | Requests for the pages you import | Per import |
| Deployment pipeline | Commit and artifact hash | Only after approval |
| TrustGraph | The project's knowledge graph; questions people ask | `KNOWLEDGE_BACKEND`, off by default |
| OpenTelemetry collector | Timings and identifiers | Off by default |

If you connect a hosted model, its provider becomes your subprocessor. Check its retention and training
terms before you set `MODEL_PRIVACY_POLICY=any`.

## Protection

- **In transit:** HTTPS is required for the public URLs in production. TLS to PostgreSQL is set in
  `DATABASE_URL` (`sslmode=verify-full`).
- **At rest:** ORQIVON can encrypt uploads and release artifacts with keys in your KMS
  ([storage](../operations/storage.md)); it is off by default. It does not encrypt database columns or
  repository copies: use encrypted volumes and database storage.
- **Access:** every request is checked against project membership. Administrators can read all projects.
- **Location:** wherever you deploy it.

Retention, erasure and export: [data lifecycle](../operations/data-lifecycle.md).
