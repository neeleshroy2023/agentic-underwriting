from __future__ import annotations

from typing import Optional, TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt

from app import llm, rules
from app.schemas import (
    AppetiteDecision,
    ExtractedFields,
    Submission,
    TriageDecision,
)

CONFIDENCE_THRESHOLD = 0.7


class GraphState(TypedDict, total=False):
    submission: dict          # raw input
    parsed: Submission
    extracted: ExtractedFields
    appetite: AppetiteDecision
    triage: TriageDecision
    hitl_reason: Optional[str]
    human_input: Optional[dict]
    status: str


# ---------- nodes ----------

def ingest_node(state: GraphState) -> dict:
    parsed = Submission.model_validate(state["submission"])
    return {"parsed": parsed, "status": "INGESTED"}


def extract_node(state: GraphState) -> dict:
    extracted = llm.extract_fields(state["submission"])
    return {"extracted": extracted, "status": "EXTRACTED"}


def validate_node(state: GraphState) -> dict:
    extracted = state["extracted"]
    if extracted.min_confidence() < CONFIDENCE_THRESHOLD:
        human = interrupt(
            {
                "gate": "low_confidence",
                "min_confidence": extracted.min_confidence(),
                "extracted": extracted.model_dump(),
            }
        )
        # Resume payload may correct fields.
        corrected = (human or {}).get("corrected_fields")
        if corrected:
            extracted = ExtractedFields.model_validate(
                {**extracted.model_dump(), **corrected}
            )
        return {"extracted": extracted, "human_input": human, "status": "VALIDATED"}
    return {"status": "VALIDATED"}


def appetite_node(state: GraphState) -> dict:
    decision = rules.evaluate(state["extracted"])
    if decision.verdict == "BORDERLINE":
        human = interrupt(
            {
                "gate": "borderline_appetite",
                "decision": decision.model_dump(),
            }
        )
        override = (human or {}).get("override_verdict")
        if override in ("IN", "OUT"):
            decision = AppetiteDecision(
                verdict=override,
                reasons=decision.reasons + [f"human override: {override}"],
                matched_rule=decision.matched_rule,
            )
        return {"appetite": decision, "human_input": human, "status": "APPETITE_RESOLVED"}
    return {"appetite": decision, "status": "APPETITE_RESOLVED"}


def triage_node(state: GraphState) -> dict:
    triage = llm.route_triage(state["appetite"], state["extracted"])
    return {"triage": triage, "status": "TRIAGED"}


# ---------- graph ----------

def build_graph(checkpointer):
    g = StateGraph(GraphState)
    g.add_node("ingest", ingest_node)
    g.add_node("extract", extract_node)
    g.add_node("validate", validate_node)
    g.add_node("appetite", appetite_node)
    g.add_node("triage", triage_node)

    g.add_edge(START, "ingest")
    g.add_edge("ingest", "extract")
    g.add_edge("extract", "validate")
    g.add_edge("validate", "appetite")
    g.add_edge("appetite", "triage")
    g.add_edge("triage", END)

    return g.compile(checkpointer=checkpointer)
