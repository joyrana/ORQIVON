"""The ORQIVON SDLC ontology: its vocabulary, version, and IRI helpers.

The Turtle file is the single definition. This module reads the declarations it needs (classes,
object and datatype properties, version) with a deliberately narrow parser: the file is ours and
written in one style, and tests check the parse against the file so drift is caught.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ONTOLOGY_PATH = Path(__file__).parent / "ontology" / "orqivon-sdlc.ttl"
NS = "urn:orqivon:sdlc:"
ID_NS = "urn:orqivon:id:"

_DECL = re.compile(r"^orq:([A-Za-z][A-Za-z0-9]*)\s+a\s+([^;.]+)", re.MULTILINE)
_VERSION = re.compile(r'owl:versionInfo\s+"([^"]+)"')


@dataclass(frozen=True)
class Vocabulary:
    version: str
    classes: frozenset[str]
    object_properties: frozenset[str]
    datatype_properties: frozenset[str]

    def term(self, local: str) -> str:
        if local not in self.classes | self.object_properties | self.datatype_properties:
            raise KeyError(f"orq:{local} is not declared in the ontology")
        return NS + local


@lru_cache
def vocabulary() -> Vocabulary:
    text = ONTOLOGY_PATH.read_text(encoding="utf-8")
    classes: set[str] = set()
    objects: set[str] = set()
    datatypes: set[str] = set()
    for name, types in _DECL.findall(text):
        kinds = {t.strip() for t in types.split(",")}
        if "owl:Class" in kinds:
            classes.add(name)
        if "owl:ObjectProperty" in kinds:
            objects.add(name)
        if "owl:DatatypeProperty" in kinds:
            datatypes.add(name)
    m = _VERSION.search(text)
    if m is None:
        raise RuntimeError("ontology has no owl:versionInfo")
    return Vocabulary(m.group(1), frozenset(classes), frozenset(objects), frozenset(datatypes))


def ontology_turtle() -> str:
    return ONTOLOGY_PATH.read_text(encoding="utf-8")


# Artifact type slugs used in instance IRIs and tool results, mapped to ontology classes.
TYPES: dict[str, str] = {
    "project": "Project",
    "document": "SourceDocument",
    "document_version": "DocumentVersion",
    "requirement": "Requirement",
    "criterion": "AcceptanceCriterion",
    "rule": "BusinessRule",
    "question": "OpenQuestion",
    "backlog_item": "BacklogItem",
    "proposal": "ArchitectureProposal",
    "adr": "ArchitectureDecision",
    "plan": "ImplementationPlan",
    "run": "WorkflowRun",
    "code_change": "CodeChange",
    "test_run": "TestRun",
    "verification": "VerificationResult",
    "defect": "Defect",
    "security_scan": "SecurityScan",
    "release": "Release",
    "deployment": "Deployment",
}
_IRI = re.compile(r"^urn:orqivon:id:([a-z_]+):([0-9a-f-]{36})$")


def node_iri(type_: str, id_: uuid.UUID | str) -> str:
    if type_ not in TYPES:
        raise KeyError(type_)
    return f"{ID_NS}{type_}:{uuid.UUID(str(id_))}"


def parse_node_iri(iri: str) -> tuple[str, uuid.UUID] | None:
    m = _IRI.match(iri)
    if m is None or m.group(1) not in TYPES:
        return None
    return m.group(1), uuid.UUID(m.group(2))
