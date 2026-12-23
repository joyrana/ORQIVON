"""Domain packs: industry knowledge (terminology, analyst checklists, dated market rules) that
projects opt into, for business analysts and agents (ADR-0008).

A pack is a YAML file: built-in packs live next to this module, and installs can add their own in
KNOWLEDGE_DOMAIN_PACKS_DIR. Each pack becomes an RDF graph on SKOS plus the ORQIVON ontology, which
is pushed to TrustGraph as a shared collection for GraphRAG. Matching and lookup are local, so the
BA agent gets domain context whether or not TrustGraph is configured.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from agentic_sdlc.core.db import utcnow
from agentic_sdlc.core.errors import NotFound
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.knowledge.ontology import vocabulary
from agentic_sdlc.knowledge.rdf import RDF_TYPE, RDFS_LABEL, XSD, Graph, Term, Triple

BUILTIN_DIR = Path(__file__).parent / "domains"
SKOS = "http://www.w3.org/2004/02/skos/core#"
OWL_VERSION = "http://www.w3.org/2002/07/owl#versionInfo"
DCT_DESCRIPTION = "http://purl.org/dc/terms/description"
DOMAIN_NS = "urn:orqivon:domain:"

_ID = r"^[a-z][a-z0-9-]{1,62}$"
PACK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "version", "title", "description", "as_of", "concepts"],
    "properties": {
        "id": {"type": "string", "pattern": _ID},
        "version": {"type": "string", "pattern": r"^\d+\.\d+\.\d+$"},
        "title": {"type": "string", "minLength": 1, "maxLength": 120},
        "description": {"type": "string", "minLength": 1},
        "as_of": {"type": "string", "format": "date", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "concepts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "label", "definition"],
                "properties": {
                    "id": {"type": "string", "pattern": _ID},
                    "label": {"type": "string", "minLength": 1, "maxLength": 120},
                    "alt": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 80}},
                    "definition": {"type": "string", "minLength": 10, "maxLength": 2000},
                    "broader": {"type": "array", "items": {"type": "string", "pattern": _ID}},
                    "related": {"type": "array", "items": {"type": "string", "pattern": _ID}},
                    "checklist": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 5, "maxLength": 300},
                    },
                },
            },
        },
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "statement", "jurisdiction", "concepts", "source"],
                "properties": {
                    "id": {"type": "string", "pattern": _ID},
                    "statement": {"type": "string", "minLength": 10, "maxLength": 2000},
                    "jurisdiction": {"type": "string", "minLength": 2, "maxLength": 40},
                    "effective_from": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                    "concepts": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": _ID}},
                    "source": {"type": "string", "pattern": r"^https://\S+$"},
                },
            },
        },
    },
}


class PackInvalid(ValueError):
    pass


@dataclass(frozen=True)
class Concept:
    id: str
    label: str
    definition: str
    alt: tuple[str, ...] = ()
    broader: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    checklist: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "alt": list(self.alt),
            "definition": self.definition,
            "broader": list(self.broader),
            "related": list(self.related),
            "checklist": list(self.checklist),
        }


@dataclass(frozen=True)
class Fact:
    id: str
    statement: str
    jurisdiction: str
    concepts: tuple[str, ...]
    source: str
    effective_from: str | None = None

    def to_dict(self, as_of: str) -> dict[str, Any]:
        return {
            "id": self.id,
            "statement": self.statement,
            "jurisdiction": self.jurisdiction,
            "effective_from": self.effective_from,
            "concepts": list(self.concepts),
            "source": self.source,
            "as_of": as_of,
        }


@dataclass
class Pack:
    id: str
    version: str
    title: str
    description: str
    as_of: str
    concepts: dict[str, Concept]
    facts: dict[str, Fact]
    path: Path
    _matchers: list[tuple[re.Pattern[str], str]] = field(default_factory=list, repr=False)

    def stale(self, today: date | None = None) -> bool:
        """Rules and market practice change; past this age someone should check the pack again."""
        limit = timedelta(days=get_settings().knowledge_domain_stale_days)
        return (today or utcnow().date()) - date.fromisoformat(self.as_of) > limit

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "title": self.title,
            "description": self.description,
            "as_of": self.as_of,
            "stale": self.stale(),
            "concepts": len(self.concepts),
            "facts": len(self.facts),
            "builtin": self.path.parent == BUILTIN_DIR,
        }

    def facts_for(self, concept_ids: set[str]) -> list[Fact]:
        return [f for f in self.facts.values() if concept_ids & set(f.concepts)]


def _parse(path: Path) -> Pack:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PackInvalid(f"{path.name}: unreadable: {exc}") from exc
    errors = sorted(Draft202012Validator(PACK_SCHEMA).iter_errors(data), key=lambda e: list(e.absolute_path))
    if errors:
        where = "/".join(str(p) for p in errors[0].absolute_path) or "<root>"
        raise PackInvalid(f"{path.name}: {where}: {errors[0].message}")
    concepts: dict[str, Concept] = {}
    for c in data["concepts"]:
        if c["id"] in concepts:
            raise PackInvalid(f"{path.name}: duplicate concept id {c['id']}")
        concepts[c["id"]] = Concept(
            id=c["id"],
            label=c["label"].strip(),
            definition=" ".join(c["definition"].split()),
            alt=tuple(a.strip() for a in c.get("alt", [])),
            broader=tuple(c.get("broader", [])),
            related=tuple(c.get("related", [])),
            checklist=tuple(" ".join(q.split()) for q in c.get("checklist", [])),
        )
    facts: dict[str, Fact] = {}
    for f in data.get("facts", []):
        if f["id"] in facts or f["id"] in concepts:
            raise PackInvalid(f"{path.name}: duplicate id {f['id']}")
        facts[f["id"]] = Fact(
            id=f["id"],
            statement=" ".join(f["statement"].split()),
            jurisdiction=f["jurisdiction"],
            concepts=tuple(f["concepts"]),
            source=f["source"],
            effective_from=f.get("effective_from"),
        )
    for c in concepts.values():
        for ref in (*c.broader, *c.related):
            if ref not in concepts:
                raise PackInvalid(f"{path.name}: concept {c.id} refers to unknown concept {ref}")
    for f in facts.values():
        for ref in f.concepts:
            if ref not in concepts:
                raise PackInvalid(f"{path.name}: fact {f.id} refers to unknown concept {ref}")
    if path.stem != data["id"]:
        raise PackInvalid(f"{path.name}: file name must be {data['id']}.yaml")
    pack = Pack(
        id=data["id"],
        version=data["version"],
        title=data["title"],
        description=" ".join(data["description"].split()),
        as_of=str(data["as_of"]),
        concepts=concepts,
        facts=facts,
        path=path,
    )
    pack._matchers = _matchers(pack)
    return pack


def _matchers(pack: Pack) -> list[tuple[re.Pattern[str], str]]:
    """Term patterns, longest first. Short all-caps abbreviations (DAY, IOC, SOR) match case-sensitively
    so ordinary words ("day", "sor") don't trigger them; everything else matches case-insensitively."""
    terms: list[tuple[str, str]] = []
    for c in pack.concepts.values():
        for t in (c.label, *c.alt):
            terms.append((t, c.id))
    out: list[tuple[re.Pattern[str], str]] = []
    for term, cid in sorted(terms, key=lambda x: -len(x[0])):
        abbreviation = term.isupper() and len(term) <= 5
        body = r"\s+".join(re.escape(w) for w in term.split())
        plural = "" if abbreviation or not term[-1].isalpha() else "(?:s|es)?"
        flags = 0 if abbreviation else re.IGNORECASE
        out.append((re.compile(rf"(?<![\w-]){body}{plural}(?![\w-])", flags), cid))
    return out


@lru_cache
def _load_all() -> dict[str, Pack]:
    packs: dict[str, Pack] = {}
    dirs = [BUILTIN_DIR]
    extra = get_settings().knowledge_domain_packs_dir
    if extra:
        dirs.append(Path(extra))
    for d in dirs:
        if not d.is_dir():
            raise PackInvalid(f"domain pack directory {d} does not exist")
        for path in sorted(d.glob("*.yaml")):
            pack = _parse(path)
            if pack.id in packs:
                raise PackInvalid(f"{path}: pack id {pack.id} is already defined by {packs[pack.id].path}")
            packs[pack.id] = pack
    return packs


def reload() -> None:
    _load_all.cache_clear()


def available() -> dict[str, Pack]:
    return _load_all()


def get(pack_id: str) -> Pack:
    pack = _load_all().get(pack_id)
    if pack is None:
        raise NotFound(f"no domain pack '{pack_id}'")
    return pack


# ---------------------------------------------------------------- matching and lookup


def match(pack: Pack, text: str, *, limit: int = 12) -> list[tuple[Concept, int]]:
    """Concepts whose label or alternative labels occur in `text`, most mentioned first."""
    counts: dict[str, int] = {}
    taken: list[tuple[int, int]] = []
    for pattern, cid in pack._matchers:
        for m in pattern.finditer(text):
            span = m.span()
            if any(s < span[1] and span[0] < e for s, e in taken):
                continue  # a longer term already covers this text ("limit up limit down" vs "limit")
            taken.append(span)
            counts[cid] = counts.get(cid, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [(pack.concepts[cid], n) for cid, n in ranked]


def lookup(pack: Pack, term: str, *, limit: int = 5) -> list[Concept]:
    """Concepts for a term: exact id or label first, then labels and definitions containing it."""
    t = term.strip().lower()
    if not t:
        return []
    exact = [
        c for c in pack.concepts.values() if t in (c.id, c.label.lower()) or t in (a.lower() for a in c.alt)
    ]
    if exact:
        return exact[:limit]
    partial = [
        c
        for c in pack.concepts.values()
        if t in c.label.lower() or any(t in a.lower() for a in c.alt) or t in c.definition.lower()
    ]
    return sorted(partial, key=lambda c: (t not in c.label.lower(), c.id))[:limit]


def reference(packs: list[Pack], text: str, *, max_chars: int = 2400, max_concepts: int = 10) -> str:
    """Compact background for a model: definitions, analyst checklists and dated rules for the
    concepts this text mentions. Empty when nothing matches."""
    lines: list[str] = []
    used = 0
    for pack in packs:
        matched = match(pack, text, limit=max_concepts)
        if not matched:
            continue
        ids = {c.id for c, _ in matched}
        lines.append(f"Domain: {pack.title} (pack {pack.id} {pack.version}, as of {pack.as_of})")
        for c, _ in matched:
            entry = f"- {c.label}: {c.definition}"
            if c.checklist:
                entry += " Questions to settle: " + " ".join(c.checklist)
            lines.append(entry)
        facts = pack.facts_for(ids)
        if facts:
            lines.append("Market rules (check they apply to this system's markets; they change):")
            for f in facts:
                when = f", from {f.effective_from}" if f.effective_from else ""
                lines.append(f"- [{f.jurisdiction}{when}] {f.statement}")
    text_out = ""
    for line in lines:
        if used + len(line) + 1 > max_chars:
            break
        text_out += line + "\n"
        used += len(line) + 1
    return text_out.rstrip()


# ---------------------------------------------------------------- RDF


def scheme_iri(pack: Pack) -> str:
    return f"{DOMAIN_NS}{pack.id}"


def concept_iri(pack: Pack, cid: str) -> str:
    return f"{DOMAIN_NS}{pack.id}:concept:{cid}"


def fact_iri(pack: Pack, fid: str) -> str:
    return f"{DOMAIN_NS}{pack.id}:fact:{fid}"


def graph(pack: Pack) -> Graph:
    v = vocabulary()
    g = Graph()

    def add(s: str, p: str, o: Term) -> None:
        g.add(Triple(Term.iri(s), Term.iri(p), o))

    scheme = scheme_iri(pack)
    add(scheme, RDF_TYPE, Term.iri(SKOS + "ConceptScheme"))
    add(scheme, SKOS + "prefLabel", Term.literal(pack.title))
    add(scheme, DCT_DESCRIPTION, Term.literal(pack.description))
    add(scheme, OWL_VERSION, Term.literal(pack.version))
    add(scheme, v.term("asOf"), Term.literal(pack.as_of, XSD + "date"))
    for c in pack.concepts.values():
        iri = concept_iri(pack, c.id)
        add(iri, RDF_TYPE, Term.iri(SKOS + "Concept"))
        add(iri, RDF_TYPE, Term.iri(v.term("DomainConcept")))
        add(iri, SKOS + "inScheme", Term.iri(scheme))
        add(iri, SKOS + "prefLabel", Term.literal(c.label))
        add(iri, RDFS_LABEL, Term.literal(c.label))
        add(iri, SKOS + "definition", Term.literal(c.definition))
        for a in c.alt:
            add(iri, SKOS + "altLabel", Term.literal(a))
        for b in c.broader:
            add(iri, SKOS + "broader", Term.iri(concept_iri(pack, b)))
        for r in c.related:
            add(iri, SKOS + "related", Term.iri(concept_iri(pack, r)))
        for q in c.checklist:
            add(iri, v.term("checklistQuestion"), Term.literal(q))
    for f in pack.facts.values():
        iri = fact_iri(pack, f.id)
        add(iri, RDF_TYPE, Term.iri(v.term("DomainFact")))
        add(iri, RDFS_LABEL, Term.literal(f.id))
        add(iri, v.term("statement"), Term.literal(f.statement))
        add(iri, v.term("jurisdiction"), Term.literal(f.jurisdiction))
        add(iri, v.term("source"), Term.literal(f.source, XSD + "anyURI"))
        add(iri, v.term("asOf"), Term.literal(pack.as_of, XSD + "date"))
        add(iri, SKOS + "inScheme", Term.iri(scheme))
        if f.effective_from:
            add(iri, v.term("effectiveFrom"), Term.literal(f.effective_from, XSD + "date"))
        for cid in f.concepts:
            add(iri, v.term("about"), Term.iri(concept_iri(pack, cid)))
    return g


def embedding_entities(pack: Pack) -> list[tuple[str, str, str]]:
    """(iri, text to embed, rdf type) for GraphRAG entity lookup."""
    v = vocabulary()
    out = [
        (concept_iri(pack, c.id), " ".join([c.label, *c.alt]), v.term("DomainConcept"))
        for c in pack.concepts.values()
    ]
    out += [(fact_iri(pack, f.id), f.statement[:300], v.term("DomainFact")) for f in pack.facts.values()]
    return out


__all__ = [
    "Concept",
    "Fact",
    "Pack",
    "PackInvalid",
    "available",
    "get",
    "graph",
    "lookup",
    "match",
    "reference",
    "reload",
]
