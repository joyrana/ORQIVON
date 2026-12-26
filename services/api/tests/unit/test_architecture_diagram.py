"""A design is not turned away for its picture."""

from __future__ import annotations

from agentic_sdlc.skills_impl.architecture import _component_diagram


def test_a_diagram_is_drawn_from_the_components() -> None:
    drawn = _component_diagram([{"name": 'Task"Service[x]'}, {"file": "a.py"}, "junk", {"name": "Store"}])
    assert drawn.splitlines() == [
        "flowchart LR",
        "  caller[Caller]",
        "  caller --> c0[\"Task'Service'x'\"]",
        '  caller --> c1["Store"]',
    ]
    assert _component_diagram(None).startswith("flowchart LR")
