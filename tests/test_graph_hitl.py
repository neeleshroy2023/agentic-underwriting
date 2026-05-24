from __future__ import annotations

from langgraph.types import Command

from app.graph import build_graph
from app.schemas import ExtractedFields, FieldValue, TriageDecision


SAMPLE = {
    "submission_id": "sub-hitl-1",
    "insured_name": "Murky Logistics",
    "broker": "BrokerCo",
    "lob": "property",
    "naics": "23816",
    "state": "CA",
    "tiv": 4_500_000,
    "requested_limit": 10_000_000,
    "prior_loss_ratio": 0.25,
    "effective_date": "2026-06-01",
}


def _low_conf_extract(_raw):
    return ExtractedFields(
        insured_name=FieldValue(value="Murky Logistics", confidence=0.5),  # low
        lob=FieldValue(value="property", confidence=0.95),
        naics=FieldValue(value="23816", confidence=0.95),
        state=FieldValue(value="CA", confidence=0.95),
        tiv=FieldValue(value=4_500_000, confidence=0.95),
        requested_limit=FieldValue(value=10_000_000, confidence=0.95),
        prior_loss_ratio=FieldValue(value=0.25, confidence=0.95),
    )


def _fast_route(_decision, _extracted):
    return TriageDecision(queue="fast_track", priority=2, assignee_pool="junior-uw")


def test_low_confidence_pauses_and_resumes(saver, monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "extract_fields", _low_conf_extract)
    monkeypatch.setattr(llm, "route_triage", _fast_route)

    graph = build_graph(saver)
    config = {"configurable": {"thread_id": SAMPLE["submission_id"]}}

    graph.invoke({"submission": SAMPLE}, config=config)
    state = graph.get_state(config)
    assert state.next, "graph should be paused on low-confidence interrupt"
    interrupts = [t.interrupts for t in state.tasks if t.interrupts]
    assert interrupts and interrupts[0][0].value["gate"] == "low_confidence"

    # Resume with corrected high-confidence value.
    resume_payload = {
        "gate": "low_confidence",
        "corrected_fields": {
            "insured_name": {"value": "Murky Logistics Inc", "confidence": 0.99}
        },
    }
    result = graph.invoke(Command(resume=resume_payload), config=config)

    final_state = graph.get_state(config)
    assert not final_state.next
    assert result["triage"].queue == "fast_track"
    assert result["appetite"].verdict == "IN"
