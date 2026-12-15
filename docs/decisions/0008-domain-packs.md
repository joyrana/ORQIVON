# ADR-0008: Domain packs for industry knowledge, starting with cash equities

- Status: Accepted
- Date: 2026-12-15

## Context

The Business Analyst agent reads BRDs and meeting transcripts without knowing the customer's
industry. In capital markets that means it misses what a domain analyst would catch: a BRD that
says "orders" but never says which time-in-force values apply, a settlement process written for T+2
in a market that is now T+1, short sales with no locate step. Customers also want to ask questions
about the domain itself, and the knowledge graph (ADR-0007) can hold it.

Constraints: the knowledge must be accurate and checkable (rules change), installs are self-hosted
and some are air-gapped, extraction must stay anti-fabrication (every item cites the document), and
the content must come from public sources, never a firm's internal material.

## Decision

1. **Domain packs** are versioned YAML files (`knowledge/domains/<id>.yaml`): concepts (label,
   alternative labels, definition, broader/related concepts, an analyst checklist) and facts
   (dated, jurisdiction-specific rules, each with an https source). Packs are validated on load
   (schema, unique ids, references). Installs can add their own in `KNOWLEDGE_DOMAIN_PACKS_DIR`;
   a pack cannot replace a built-in one.
2. **The first pack is cash equities**: orders and time in force, execution and algorithms,
   market structure, reference data, post-trade, corporate actions, short selling, reporting and
   surveillance, plus US, EU/UK and India rules (settlement cycles, Reg NMS, Reg SHO, market access,
   circuit breakers, MiFIR transaction reporting), each with its source and an `as_of` date.
3. **Projects opt in** with `domains` (for example `["equities"]`), validated against installed
   packs.
4. **The BA agent gets domain context per document section.** `brd-analysis` and
   `transcript-analysis` (1.2.0) call the `domain.lookup` tool for each section; it returns the
   definitions, checklists and rules for the terms the section mentions. That text goes into the
   prompt in a `<domain_reference>` block after the document, with a rule that it is background
   only: it may prompt `missing_detail` or `ambiguity` questions cited to the document, and must
   never be extracted, quoted or cited. The existing quote and grounding checks still reject any
   item that does not come from the document. Projects with no domains get exactly the old prompt.
   `KNOWLEDGE_DOMAIN_REFERENCE_CHARS` caps the block (0 turns it off).
5. **Matching is local and deterministic**: whole-word, plural-aware, longest-term-first; short
   all-caps abbreviations (DAY, IOC, SOR) match case-sensitively so ordinary words don't trigger
   them.
6. **TrustGraph holds each pack once**, as a SKOS concept scheme in a shared, versioned collection
   (`<prefix>-domain-<id>-<hash>`), synced with the same switch-over and cleanup rules as project
   graphs, and only when a project using it syncs. `domain.ask` and
   `POST /projects/{id}/knowledge/domain-ask` answer from it with GraphRAG, under the same model
   privacy rules as `knowledge.ask`, audited.

## Consequences

- The BA agent raises domain-specific open questions without inventing requirements.
- Accuracy depends on keeping packs current. Facts carry `as_of` and sources; the reference block
  tells the model rules must be checked; pack versions are recorded with each sync.
- Matching by terms is simple and explainable but literal: synonyms not listed as alternative
  labels are missed. Adding alternative labels is the fix; embedding-based matching can come later.
- Custom packs need the file on the API and worker containers (image or mounted volume).
