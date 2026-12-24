# ADR-0007: Knowledge graph on an SDLC ontology, with TrustGraph as an optional backend

- Status: Accepted
- Date: 2026-12-13

## Context

ORQIVON already records the full chain from source document to release with foreign keys and link
tables (ADR-0004). Reviewers, the planner and the release gate keep asking graph questions of it:
*what does changing REQ-12 touch?*, *why is this code in the release?*, *which criteria were never
verified?* Answering them ad hoc in each service repeats join logic and gives inconsistent answers.

Customers also want natural-language questions over the project ("which open defects block the
login epic?") and a standard representation they can query with their own tools. TrustGraph
(Apache-2.0) offers GraphRAG, ontology-guided extraction and SPARQL over RDF, self-hosted.

Constraints: installs are self-hosted and often air-gapped; a failing optional service must never
stall delivery; Postgres is the system of record; project content may only reach models the privacy
policy allows.

## Decision

1. **A hand-written core ontology**, `knowledge/ontology/orqivon-sdlc.ttl` (OWL, `orq:` namespace
   `urn:orqivon:sdlc:`), aligned with PROV-O. It is versioned with the code. Tests fail if the
   projection uses a term the ontology does not declare. We do not auto-generate the core ontology:
   SDLC concepts are few and stable, and a generated schema drifts between documents.
2. **A deterministic projection** (`knowledge/projection.py`) turns one project's records into
   triples. Same records, same triples, same content hash. It carries identifiers, keys, titles,
   statements, statuses and links, never document bodies, diffs, logs, prompts or findings detail.
3. **Traceability is computed locally** from the projection (`knowledge/traceability.py`):
   `trace` (provenance), `impact` (downstream), `gaps` (coverage). Exact, current, bounded in
   depth and size, and independent of TrustGraph. Exposed as REST endpoints and as skill tools
   (`knowledge.trace|impact|gaps`), and used by the new deterministic `change-impact` skill.
4. **TrustGraph is optional** (`KNOWLEDGE_BACKEND=trustgraph`, off by default) and is fed one way.
   Graph-relevant events queue a `knowledge.sync` job in the same transaction (so a rolled-back
   change never syncs), coalesced per project per debounce window. The job rebuilds the graph,
   skips it if the hash is unchanged, and otherwise writes it to a **new versioned collection**
   (`<prefix>-<project>-<hash>`) through the flow's bulk import, with entity embeddings from TrustGraph's
   own embeddings service. Only when every triple has arrived does the state row flip to the new collection;
   the previous one is then removed. Readers always use the active collection, so they never see
   a half-written graph. A slower, older build cannot replace a newer one (`source_seq` guard).
5. **Resilience**: timeouts on every call; retries with backoff and jitter for transport errors,
   429 and 5xx only; a per-endpoint circuit breaker; job-level retries with backoff; failure
   leaves the last good graph active and the state `error` with the reason. Metrics expose sync
   status, triple counts and error age.
6. **Privacy**: `knowledge.ask` sends project content to whatever model TrustGraph answers with.
   That model is declared with `KNOWLEDGE_TRUSTGRAPH_MODEL_PRIVACY`; an `external` model is
   refused unless `MODEL_PRIVACY_POLICY=any` and the project has not narrowed it.

## Consequences

- Traceability questions have one implementation and work on every install.
- TrustGraph adds GraphRAG and SPARQL without becoming a dependency of delivery.
- Each sync rewrites the whole project graph. That is simple and self-healing, and fine for the
  sizes we see (thousands to tens of thousands of triples); `KNOWLEDGE_MAX_TRIPLES` caps it, and
  incremental sync can replace it later without changing readers.
- Local queries rebuild the projection per request. If that becomes slow for very large projects,
  cache it keyed on the latest event `seq`.
- The TrustGraph client is tested weekly against a real TrustGraph 3.2 (`scripts/trustgraph-test.sh`). The
  first such run, in December 2026, showed that knowledge cores, which this decision first used to write
  graphs, cannot be written in any 3.x release up to 3.2.2; graphs now go through the bulk import.
- Loading the ontology into TrustGraph (for ontology-guided extraction from customer documents)
  is a manual step through TrustGraph's ontology editor for now; ORQIVON serves the file at
  `GET /api/v1/knowledge/ontology` and `agentic-sdlc knowledge ontology`.
