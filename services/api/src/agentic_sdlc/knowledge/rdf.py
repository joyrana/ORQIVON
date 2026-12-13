"""A small RDF model: enough to build, hash, serialize and send a graph, with no dependencies."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

XSD = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"


@dataclass(frozen=True, order=True)
class Term:
    kind: Literal["iri", "literal"]
    value: str
    datatype: str = ""

    @staticmethod
    def iri(value: str) -> Term:
        if not value or any(c in value for c in ' <>"{}|^`\\\n\r\t'):
            raise ValueError(f"invalid IRI: {value!r}")
        return Term("iri", value)

    @staticmethod
    def literal(value: Any, datatype: str = "") -> Term:
        if isinstance(value, bool):
            return Term("literal", "true" if value else "false", XSD + "boolean")
        if isinstance(value, int):
            return Term("literal", str(value), XSD + "integer")
        if isinstance(value, float):
            return Term("literal", repr(value), XSD + "decimal")
        return Term("literal", str(value), datatype)

    def n3(self) -> str:
        if self.kind == "iri":
            return f"<{self.value}>"
        escaped = (
            self.value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
        )
        return f'"{escaped}"' + (f"^^<{self.datatype}>" if self.datatype else "")

    def wire(self) -> dict[str, str]:
        """TrustGraph 3.x term encoding (trustgraph-base messaging/translators/primitives.py)."""
        if self.kind == "iri":
            return {"t": "i", "i": self.value}
        out = {"t": "l", "v": self.value}
        if self.datatype:
            out["dt"] = self.datatype
        return out


@dataclass(frozen=True, order=True)
class Triple:
    s: Term
    p: Term
    o: Term

    def nt(self) -> str:
        return f"{self.s.n3()} {self.p.n3()} {self.o.n3()} ."

    def wire(self) -> dict[str, Any]:
        return {"s": self.s.wire(), "p": self.p.wire(), "o": self.o.wire()}


class Graph:
    """A set of triples with deterministic order and a content hash."""

    def __init__(self, triples: Iterable[Triple] = ()) -> None:
        self._triples: set[Triple] = set(triples)

    def add(self, t: Triple) -> None:
        self._triples.add(t)

    def __len__(self) -> int:
        return len(self._triples)

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(sorted(self._triples))

    def triples(self) -> list[Triple]:
        return sorted(self._triples)

    def ntriples(self) -> str:
        return "".join(t.nt() + "\n" for t in self.triples())

    def content_hash(self) -> str:
        h = hashlib.sha256()
        for t in self.triples():
            h.update(t.nt().encode())
            h.update(b"\n")
        return h.hexdigest()
