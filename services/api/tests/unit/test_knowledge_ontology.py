"""The ontology file, its parse, the projection's use of it, and the RDF model."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from agentic_sdlc.knowledge import projection
from agentic_sdlc.knowledge.ontology import (
    NS,
    ONTOLOGY_PATH,
    TYPES,
    node_iri,
    ontology_turtle,
    parse_node_iri,
    vocabulary,
)
from agentic_sdlc.knowledge.rdf import Graph, Term, Triple


def test_vocabulary_parses_the_declarations() -> None:
    v = vocabulary()
    assert re.fullmatch(r"\d+\.\d+\.\d+", v.version)
    assert {
        "Requirement",
        "AcceptanceCriterion",
        "BacklogItem",
        "Story",
        "CodeChange",
        "Release",
    } <= v.classes
    assert {"derivedFrom", "implements", "covers", "dependsOn", "verifies", "deploys"} <= v.object_properties
    assert {"key", "title", "statement", "status", "sourceLocator"} <= v.datatype_properties
    assert not (v.classes & v.object_properties) and not (v.object_properties & v.datatype_properties)
    # every orq: declaration in the file is picked up (no silently skipped term)
    declared = set(re.findall(r"^orq:([A-Za-z0-9]+)\s+a\s", ontology_turtle(), re.MULTILINE))
    assert declared == v.classes | v.object_properties | v.datatype_properties


def test_every_artifact_type_maps_to_a_declared_class() -> None:
    assert set(TYPES.values()) <= vocabulary().classes
    assert set(projection.BACKLOG_CLASSES.values()) <= vocabulary().classes


def test_projection_uses_only_declared_terms() -> None:
    source = Path(projection.__file__).read_text()
    links = set(re.findall(r'\.link\([^,]+,\s*"([A-Za-z]+)"', source))
    data = set(re.findall(r'\.data\([^,]+,\s*"([A-Za-z]+)"', source))
    assert links and data
    assert links <= vocabulary().object_properties, links - vocabulary().object_properties
    assert data <= vocabulary().datatype_properties, data - vocabulary().datatype_properties


def test_ontology_is_well_formed_turtle_when_rdflib_is_available() -> None:
    rdflib = pytest.importorskip("rdflib")
    g = rdflib.Graph().parse(ONTOLOGY_PATH, format="turtle")
    owl_class = rdflib.URIRef("http://www.w3.org/2002/07/owl#Class")
    classes = {str(s).removeprefix(NS) for s in g.subjects(rdflib.RDF.type, owl_class)}
    assert classes == set(vocabulary().classes)


def test_vocabulary_term_rejects_unknown_names() -> None:
    assert vocabulary().term("Requirement") == NS + "Requirement"
    with pytest.raises(KeyError):
        vocabulary().term("Spaceship")


def test_node_iris_round_trip_and_reject_garbage() -> None:
    rid = uuid.uuid4()
    iri = node_iri("requirement", rid)
    assert parse_node_iri(iri) == ("requirement", rid)
    assert parse_node_iri("urn:orqivon:id:planet:" + str(rid)) is None
    assert parse_node_iri("https://example.com/x") is None
    with pytest.raises(KeyError):
        node_iri("planet", rid)


def test_literals_are_escaped_and_typed() -> None:
    t = Term.literal('say "hi"\nthen \\ leave')
    assert t.n3() == '"say \\"hi\\"\\nthen \\\\ leave"'
    assert Term.literal(3).n3().endswith("#integer>")
    assert Term.literal(True).value == "true"
    assert Term.literal("x").wire() == {"t": "l", "v": "x"}
    assert Term.iri("urn:a:b").wire() == {"t": "i", "i": "urn:a:b"}
    with pytest.raises(ValueError):
        Term.iri("has space")
    with pytest.raises(ValueError):
        Term.iri("bad<iri>")


def test_graph_hash_is_order_independent_and_content_sensitive() -> None:
    a = Triple(Term.iri("urn:x:1"), Term.iri("urn:p:1"), Term.literal("one"))
    b = Triple(Term.iri("urn:x:2"), Term.iri("urn:p:1"), Term.literal("two"))
    assert Graph([a, b]).content_hash() == Graph([b, a, a]).content_hash()
    assert Graph([a]).content_hash() != Graph([a, b]).content_hash()
    assert Graph([a, b]).ntriples().count("\n") == 2
