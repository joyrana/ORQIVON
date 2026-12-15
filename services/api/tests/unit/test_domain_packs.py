"""Domain packs: the built-in equities pack, pack validation, matching, reference text and RDF."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from agentic_sdlc.core.errors import NotFound
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.knowledge import domains
from agentic_sdlc.knowledge.ontology import NS, vocabulary
from agentic_sdlc.requirements import llm_extraction as lx


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    domains.reload()
    yield
    domains.reload()


def test_equities_pack_is_valid_and_sourced() -> None:
    pack = domains.get("equities")
    assert pack.summary()["builtin"] is True
    assert len(pack.concepts) >= 60 and len(pack.facts) >= 10
    for f in pack.facts.values():
        assert f.source.startswith("https://")
        assert f.jurisdiction
    assert {"settlement-cycle", "time-in-force", "short-selling", "best-execution"} <= set(pack.concepts)
    with pytest.raises(NotFound):
        domains.get("crypto")


def test_pack_graph_uses_skos_and_declared_ontology_terms() -> None:
    pack = domains.get("equities")
    g = domains.graph(pack)
    nt = g.ntriples()
    assert "http://www.w3.org/2004/02/skos/core#definition" in nt
    used = {t.p.value.removeprefix(NS) for t in g if t.p.value.startswith(NS)}
    used |= {t.o.value.removeprefix(NS) for t in g if t.o.kind == "iri" and t.o.value.startswith(NS)}
    v = vocabulary()
    assert used <= v.classes | v.object_properties | v.datatype_properties
    assert g.content_hash() == domains.graph(pack).content_hash()
    rdflib = pytest.importorskip("rdflib")
    parsed = rdflib.Graph().parse(data=nt, format="nt")
    assert len(parsed) == len(g)


def test_matching_handles_plurals_abbreviations_and_overlaps() -> None:
    pack = domains.get("equities")
    text = (
        "The OMS accepts limit orders and market orders with time in force DAY or IOC, routes via the "
        "SOR, and settles T+1. Short sales need a locate. Every day the desk reviews allocations."
    )
    found = {c.id: n for c, n in domains.match(pack, text)}
    assert {
        "limit-order",
        "market-order",
        "time-in-force",
        "smart-order-routing",
        "settlement-cycle",
        "short-selling",
        "allocation",
    } <= set(found)
    assert "order" not in found  # "limit orders" is a limit order, not also a bare order
    assert found["time-in-force"] == 3
    # lower-case "day"/"sor" are ordinary words, not abbreviations
    assert domains.match(pack, "every day, at sor o'clock") == []


def test_lookup_and_reference() -> None:
    pack = domains.get("equities")
    assert [c.id for c in domains.lookup(pack, "TIF")] == ["time-in-force"]
    assert domains.lookup(pack, "") == []
    ref = domains.reference([pack], "Trades settle T+1 and short sales need a locate.", max_chars=4000)
    assert "Settlement cycle" in ref and "Questions to settle" in ref
    assert "[US, from 2024-05-28]" in ref and "Regulation SHO" in ref
    assert len(domains.reference([pack], "settlement cycle T+1 short sales", max_chars=300)) <= 300
    assert domains.reference([pack], "nothing relevant here") == ""


def _write(tmp: Path, name: str, body: str) -> Path:
    (tmp / name).write_text(body)
    return tmp


GOOD = """id: payments
version: 1.0.0
title: Payments
description: Card and account payments.
as_of: "2026-12-01"
concepts:
  - id: chargeback
    label: Chargeback
    definition: A reversal of a card payment initiated by the issuer.
    related: [refund]
  - id: refund
    label: Refund
    definition: Money returned to the payer by the merchant.
"""


def test_extra_pack_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write(tmp_path, "payments.yaml", GOOD)
    monkeypatch.setattr(get_settings(), "knowledge_domain_packs_dir", str(tmp_path))
    domains.reload()
    assert {"equities", "payments"} <= set(domains.available())
    assert domains.get("payments").summary()["builtin"] is False


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (GOOD.replace("related: [refund]", "related: [ghost]"), "unknown concept ghost"),
        (GOOD.replace("id: refund", "id: chargeback"), "duplicate concept id"),
        (GOOD.replace("id: payments", "id: cards"), "file name must be cards.yaml"),
        (GOOD.replace('as_of: "2026-12-01"\n', ""), "'as_of' is a required property"),
        (
            GOOD + "facts:\n  - {id: f1, statement: A rule about refunds., jurisdiction: EU, "
            "concepts: [refund], source: 'http://insecure.example'}\n",
            "does not match",
        ),
        ("{not: [valid", "unreadable"),
    ],
)
def test_invalid_packs_are_rejected_with_a_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str, error: str
) -> None:
    _write(tmp_path, "payments.yaml", body)
    monkeypatch.setattr(get_settings(), "knowledge_domain_packs_dir", str(tmp_path))
    domains.reload()
    with pytest.raises(domains.PackInvalid, match=error):
        domains.available()


def test_a_pack_cannot_shadow_a_builtin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write(tmp_path, "equities.yaml", GOOD.replace("id: payments", "id: equities"))
    monkeypatch.setattr(get_settings(), "knowledge_domain_packs_dir", str(tmp_path))
    domains.reload()
    with pytest.raises(domains.PackInvalid, match="already defined"):
        domains.available()


# ---------------------------------------------------------------- extraction prompt


BLOCKS = [{"block_id": "b1", "kind": "paragraph", "ordinal": 1, "section_path": [], "text": "x"}]


def _capture(reference: str | None) -> tuple[str, str]:
    seen: list[tuple[str, str]] = []

    def generate(system: str, user: str, attempt: int, max_output_tokens: int) -> dict:  # type: ignore[type-arg]
        seen.append((system, user))
        return {"requirements": [], "business_rules": [], "questions": []}

    lx.extract(
        BLOCKS,
        document_kind="brd",
        title="t",
        schema={"type": "object"},
        generate=generate,
        max_attempts=1,
        warnings=[],
        reference=(lambda s: reference) if reference is not None else None,
    )
    return seen[0]


def test_reference_is_added_to_the_prompt_only_when_present() -> None:
    system, user = _capture("- Settlement cycle: days between trade and settlement.")
    assert "<domain_reference>\n- Settlement cycle" in user and user.index("</document>") < user.index(
        "<domain_reference>"
    )
    assert lx.DOMAIN_REFERENCE_RULE in system and "never quote or cite it" in " ".join(system.split())
    for ref in (None, ""):
        system, user = _capture(ref)
        assert system == lx.SYSTEM_PROMPT and "domain_reference" not in user
