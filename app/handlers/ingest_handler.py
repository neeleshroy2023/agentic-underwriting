"""API Gateway POST /submissions handler."""
from __future__ import annotations

import json
import logging
import uuid

from pydantic import ValidationError

from app.runtime import get_graph, get_saver
from app.schemas import Submission

log = logging.getLogger()
log.setLevel(logging.INFO)


def _response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def handler(event: dict, _context) -> dict:
    try:
        payload = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _response(400, {"error": "invalid json"})

    payload.setdefault("submission_id", str(uuid.uuid4()))

    try:
        Submission.model_validate(payload)
    except ValidationError as e:
        return _response(400, {"error": "schema", "detail": e.errors()})

    submission_id = payload["submission_id"]
    config = {"configurable": {"thread_id": submission_id}}
    saver = get_saver()
    graph = get_graph()

    saver.write_status(submission_id, "PENDING")

    try:
        result = graph.invoke({"submission": payload}, config=config)
    except Exception as e:  # GraphInterrupt + others
        # LangGraph 0.2+ raises GraphInterrupt internally but completes the run,
        # surfacing the interrupt in state via get_state(). Catch any unexpected
        # runtime failure here.
        log.exception("graph invoke failed")
        saver.write_status(submission_id, "ERROR", {"error": str(e)})
        return _response(500, {"submission_id": submission_id, "error": str(e)})

    state = graph.get_state(config)
    if state.next:  # graph paused at an interrupt
        interrupt_data = None
        if state.tasks:
            for t in state.tasks:
                if t.interrupts:
                    interrupt_data = t.interrupts[0].value
                    break
        saver.write_status(submission_id, "AWAITING_HUMAN", interrupt_data)
        return _response(
            202,
            {
                "submission_id": submission_id,
                "status": "AWAITING_HUMAN",
                "interrupt": interrupt_data,
            },
        )

    saver.write_status(submission_id, "DONE", {"triage": result.get("triage") and result["triage"].model_dump()})
    return _response(
        200,
        {
            "submission_id": submission_id,
            "status": "DONE",
            "appetite": result["appetite"].model_dump() if result.get("appetite") else None,
            "triage": result["triage"].model_dump() if result.get("triage") else None,
        },
    )
