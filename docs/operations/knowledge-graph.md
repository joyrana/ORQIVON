# Knowledge graph and TrustGraph

Every project has a knowledge graph: its documents, requirements, criteria, rules, questions,
backlog, architecture, code changes, tests, verifications, defects, releases and deployments,
linked on the ORQIVON SDLC ontology. Design and trade-offs: ADR-0007.

## Works out of the box (no TrustGraph)

| What | REST (`/api/v1/projects/{id}/knowledge/...`) | Skill tool |
|---|---|---|
| Provenance of an artifact | `GET trace?ref=STORY-3` | `knowledge.trace` |
| Everything a change would touch | `GET impact?ref=REQ-12` | `knowledge.impact` |
| Coverage gaps | `GET gaps` | `knowledge.gaps` |
| The graph as N-Triples | `GET graph.nt` | |
| Sync status | `GET status` | |
| The ontology (Turtle) | `GET /api/v1/knowledge/ontology` | |

`ref` is a key (`REQ-12`, `REQ-12-AC1`, `STORY-3`, `ADR-0002`, a release label), a record id or a
node IRI (`urn:orqivon:id:<type>:<uuid>`). Reads need `project.read`.

The `change-impact` skill (planner agent) wraps `impact` and `gaps` for workflows.

## Adding TrustGraph (GraphRAG and SPARQL)

1. Run TrustGraph 3.2; ORQIVON is tested weekly against 3.2.1 (`scripts/trustgraph-test.sh`). Its makers
   still mark 3.2 as a development version, and their latest stable one, 2.11, is not tested here. Its configuration builder (`npx @trustgraph/config`) generates a Docker
   Compose file or Kubernetes manifests. Give it an LLM and an embeddings model. For data to stay
   in-house, use self-hosted models (for example Ollama or vLLM).
2. Point ORQIVON at its API gateway:

   ```bash
   KNOWLEDGE_BACKEND=trustgraph
   KNOWLEDGE_TRUSTGRAPH_URL=http://localhost:8088      # https required in production, except
   KNOWLEDGE_TRUSTGRAPH_HTTP_HOSTS='["trustgraph"]'    # for in-cluster hosts listed here
   KNOWLEDGE_TRUSTGRAPH_FLOW=default                   # a running GraphRAG flow
   KNOWLEDGE_TRUSTGRAPH_MODEL_PRIVACY=self_hosted      # or external, see Privacy
   TRUSTGRAPH_TOKEN=...                                # if the gateway requires one (a secret)
   ```

   With Helm, set `knowledge.backend: trustgraph` and `knowledge.trustgraph.*`; put
   `TRUSTGRAPH_TOKEN` in `workerSecret` (sync) and `existingSecret` (questions).
3. Check and seed:

   ```bash
   agentic-sdlc knowledge check          # gateway reachable with these settings
   agentic-sdlc knowledge sync           # push every project now (later syncs are automatic)
   ```

4. Optional: load the ontology into TrustGraph's ontology editor (`agentic-sdlc knowledge
   ontology > orqivon-sdlc.ttl`) and select it in an ontology-driven extraction flow. TrustGraph
   then extracts knowledge from customer documents on the same vocabulary.

After that, every change that affects the graph queues a sync, coalesced per project per
`KNOWLEDGE_SYNC_DEBOUNCE_S` (30 s). Owners can force one with `POST .../knowledge/sync`.
Questions: `POST .../knowledge/ask {"question": "..."}` (audited).

### How a sync behaves

- The whole project graph is rebuilt and hashed; unchanged graphs are skipped.
- A changed graph goes to a new collection `orqivon-<project>-<hash>`, in messages of
  `KNOWLEDGE_BATCH_TRIPLES`. TrustGraph does not acknowledge imports, so ORQIVON counts what has arrived.
  Questions keep using the previous collection until all of it is there (at most
  `KNOWLEDGE_IMPORT_TIMEOUT_S`), then switch; the previous collection is removed.
- On failure the previous graph stays active, `status` shows `error` with the reason, and the job
  retries with backoff (6 attempts). A circuit breaker stops calls for
  `KNOWLEDGE_BREAKER_COOLDOWN_S` after `KNOWLEDGE_BREAKER_THRESHOLD` consecutive failures.
- TrustGraph being down never blocks delivery runs. Traceability endpoints and tools don't use it.

### Privacy

The graph holds requirement and criterion statements and titles (truncated to
`KNOWLEDGE_MAX_LITERAL_CHARS`), never document bodies, diffs, test logs, prompts or findings detail.
`knowledge.ask` sends the question and relevant graph content to the model TrustGraph answers
with. If that model is hosted, set `KNOWLEDGE_TRUSTGRAPH_MODEL_PRIVACY=external`. Questions are
then refused unless `MODEL_PRIVACY_POLICY=any` and the project has not set
`limits.model_privacy: self_hosted_only`.

### Monitoring

| Metric | Meaning |
|---|---|
| `asw_knowledge_projects{status}` | projects by sync status (`synced`, `error`, `pending`, `disabled`) |
| `asw_knowledge_triples` | triples in active collections |
| `asw_knowledge_sync_error_age_seconds` | how long the oldest failing project has been stale |

Alert when `asw_knowledge_sync_error_age_seconds` stays above an hour.

### Troubleshooting

| Symptom | Check |
|---|---|
| `status: error`, "unreachable" | `agentic-sdlc knowledge check`; URL, network policy, TrustGraph up |
| "HTTP 401/403" | `TRUSTGRAPH_TOKEN` in the worker's and API's environment |
| "no such flow" | `KNOWLEDGE_TRUSTGRAPH_FLOW` names a running GraphRAG flow |
| Answers are empty | entity embeddings need TrustGraph's embeddings service in that flow |
| "graph truncated" | raise `KNOWLEDGE_MAX_TRIPLES` |

## Domain packs (industry knowledge for the BA agent)

A domain pack is industry knowledge a project can opt into: terminology with definitions,
analyst checklists, and dated market rules with public sources (ADR-0008). ORQIVON ships
**`equities`** (cash equities: orders, execution, market structure, reference data, post-trade,
corporate actions, short selling, reporting; US, EU/UK and India rules).

Turn it on for a project:

```bash
curl -X PATCH .../api/v1/projects/{id} -d '{"expected_version": 3, "domains": ["equities"]}'
```

What changes:

- **BA agent.** When `brd-analysis` or `transcript-analysis` runs, each document section gets the
  definitions, checklists and rules for the terms it mentions. The agent uses them to raise open
  questions, such as "Which time-in-force values must be supported?" or "Which settlement cycle
  applies in each market?". It never extracts requirements from the pack, and every item still has
  to quote the document. Set `KNOWLEDGE_DOMAIN_REFERENCE_CHARS=0` to turn this off.
- **Tools and API.** `domain.lookup` (local) and `domain.ask` (TrustGraph GraphRAG) for agents;
  `GET /api/v1/knowledge/domains`, `.../domains/{id}`, `.../domains/{id}/lookup?term=IOC`,
  `.../domains/{id}/graph.nt`, and `POST /api/v1/projects/{id}/knowledge/domain-ask` (audited).
- **TrustGraph.** The pack is pushed once to a shared collection `orqivon-domain-<id>-<hash>`
  when a project using it syncs (or `agentic-sdlc knowledge sync-domain equities`).

A pack that nobody has checked for `KNOWLEDGE_DOMAIN_STALE_DAYS` (183) is marked as due for review in the
project settings, the API and `agentic-sdlc knowledge domains`. CI checks weekly that the built-in packs are
recent and their sources still exist.

Packs are reference material, not legal or regulatory advice. Each fact has a jurisdiction, a
source and an `as_of` date; check it before relying on it.

### Adding your own pack

Write `<id>.yaml` in the same format as `knowledge/domains/equities.yaml`, put it in a directory
mounted into the API and worker containers, and set `KNOWLEDGE_DOMAIN_PACKS_DIR` to that directory.
`agentic-sdlc knowledge domains` validates and lists the installed packs. A pack cannot reuse a
built-in id. Only put material you are allowed to share with every user of the install.
