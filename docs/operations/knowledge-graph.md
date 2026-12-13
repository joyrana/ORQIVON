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

1. Run TrustGraph 3.x. Its configuration builder (`npx @trustgraph/config`) generates a Docker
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
- A changed graph goes to a new collection `orqivon-<project>-<hash>`, in cores of
  `KNOWLEDGE_CORE_BATCH_TRIPLES`. Questions keep using the previous collection until every core
  has loaded, then switch; the previous collection is removed.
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
