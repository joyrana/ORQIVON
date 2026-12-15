"""Knowledge graph: the project's records projected onto the ORQIVON SDLC ontology (ADR-0007).

- ontology    the vocabulary (ontology/orqivon-sdlc.ttl) and IRI helpers
- rdf         a minimal, dependency-free RDF term/triple model with N-Triples output
- projection  Postgres -> triples for one project, deterministic and content-hashed
- traceability  local trace / impact / gaps queries over the projection (no external service)
- trustgraph  resilient client for TrustGraph's REST gateway
- service     debounced sync jobs, sync state, and the knowledge.ask path with its privacy guard
"""
