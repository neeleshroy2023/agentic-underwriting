from __future__ import annotations

from app.graph import build_graph
from app.schemas import ExtractedFields, FieldValue, TriageDecision


SAMPLE_SUBMISSION = {
    "submission_id": "sub-happy-1",
    "insured_name": "Acme Roofing",
    "broker": "BrokerCo",
    "lob": "property",
    "naics": "23816",
    "state": "CA",
    "tiv": 4_500_000,
    "requested_limit": 10_000_000,
    "prior_loss_ratio": 0.25,
    "effective_date": "2026-06-01",
}


def _high_conf_extract(_raw):
    return ExtractedFields(
        insured_name=FieldValue(value="Acme Roofing", confidence=0.95),
        lob=FieldValue(value="property", confidence=0.99),
        naics=FieldValue(value="23816", confidence=0.9),
        state=FieldValue(value="CA", confidence=0.99),
        tiv=FieldValue(value=4_500_000, confidence=0.9),
        requested_limit=FieldValue(value=10_000_000, confidence=0.9),
        prior_loss_ratio=FieldValue(value=0.25, confidence=0.9),
    )


def _fast_route(_decision, _extracted):
    return TriageDecision(queue="fast_track", priority=2, assignee_pool="junior-uw")


def test_graph_happy_path(saver, monkeypatch):
    from app import llm
    monkeypatch.setattr(llm, "extract_fields", _high_conf_extract)
    monkeypatch.setattr(llm, "route_triage", _fast_route)

    graph = build_graph(saver)
    config = {"configurable": {"thread_id": SAMPLE_SUBMISSION["submission_id"]}}
    result = graph.invoke({"submission": SAMPLE_SUBMISSION}, config=config)

    assert result["appetite"].verdict == "IN"
    assert result["triage"].queue == "fast_track"

    state = graph.get_state(config)
    assert not state.next  # graph done
