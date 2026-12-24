# Data retention, deletion and export

What ORQIVON keeps, for how long, and how to delete or export it.

## What is kept and for how long

| Data | Default | Setting |
|---|---|---|
| Documents, requirements, designs, decisions, releases, token and cost records | Until the project is deleted | none |
| Workflow checkpoints of finished runs | 30 days | `RETENTION_CHECKPOINTS_DAYS` |
| Finished background jobs | 30 days | `RETENTION_JOBS_DAYS` |
| Expired and revoked tokens | 90 days | `RETENTION_TOKENS_DAYS` |
| Agent inputs, outputs and tool calls | Until the project is deleted | `RETENTION_AGENT_TRACES_DAYS` |
| Activity feed events of finished runs | Until the project is deleted | `RETENTION_EVENTS_DAYS` |
| Audit events | Always | none; the database refuses to change or delete them |

`0` means "keep until the project is deleted". A worker applies these once a day. To apply them now, run
`agentic-sdlc maintenance`. Clearing agent traces keeps the row that says which skill and model ran, and
its tokens and cost. Runs that are still open are never touched.

## Deleting a project

A project owner or an administrator deletes a project under **Settings > Delete project**, or with
`POST /api/v1/projects/{id}/deletion` and the project's key in `confirm_key`. Active runs must be
cancelled first.

The project is read-only for `PROJECT_DELETION_GRACE_DAYS` (default 7), and the request can be cancelled
until then. A worker then permanently deletes everything recorded in the project, its workflow
checkpoints, local copies of its repositories, its staging files and its TrustGraph collection. If
TrustGraph cannot be reached, the deletion is retried rather than left half done.

Uploaded files and release artifacts are stored by content hash and can be shared between projects. The
daily job removes them once no project refers to them, so they are gone within about two days.

Not deleted:
- **Audit events.** They keep the project's id and record who did what.
- **Other systems.** Branches, pull requests, Jira or Azure Boards items, Confluence pages, chat messages
  and deployed releases stay where they are.
- **Backups.** They expire on their own schedule (`backup.retentionDays`).
- **Traces and logs** already sent to your own collectors.

## Requests from a person

```bash
agentic-sdlc export-user ana@example.com          # everything held about her, as JSON
agentic-sdlc erase-user ana@example.com --yes     # cannot be undone
```

Both take an email address or a user id and run where the API or a worker runs.

Erasure removes the name, email address, directory identity, group and project memberships and tokens,
and replaces the address where the platform wrote it into a record ("edited by ..."). The user becomes
"Erased user", so approvals and authorship still point at one consistent, anonymous person.

It does not search text that people wrote: documents, comments and answers can name anyone. Audit events
cannot be edited; the command reports how many quote the address (only manual rollbacks before this
version did). If your identity provider still provisions the person over SCIM, remove them there first, or
they will be created again.

**After restoring a backup**, repeat the deletions and erasures made since that backup was taken. Keep a
list of them outside ORQIVON.

## Exporting the audit trail

Administrators can read the whole workspace's trail as JSON Lines, for a SIEM or an auditor:

```bash
curl -H "Authorization: Bearer $TOKEN" -D - \
  "https://orqivon.example.com/api/v1/audit/export?after=0&limit=5000"
```

Pass the `X-Next-After` response header as `after` in the next call to continue from there; an empty body
means you are up to date. `project_id`, `since` and `until` narrow the export. An event appears only when
no earlier one can still turn up, so following `after` misses nothing; while a long transaction is open,
new events may arrive late. `agentic-sdlc audit-export --after 0` prints the same without a token.

## Checking that the audit trail is intact

The database refuses to change or delete audit events, but someone with superuser rights on it could lift
that. So a worker seals new events every hour with a hash that also covers the previous seal.
`agentic-sdlc audit-verify` recomputes all of them, lists what was changed, removed or inserted, and exits
with 1 if anything was.

A superuser could also recompute the seals. To rule that out, ship the worker's logs (`audit seal <id>: ...
digest <digest>`) to a system database administrators cannot change, and compare now and then:

```bash
agentic-sdlc audit-verify --expect 4182=9f2c...
```

Events of the last hour may not be sealed yet; the command seals them before it checks.
