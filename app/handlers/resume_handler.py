"""SQS-triggered Lambda. Resumes paused LangGraph runs with human input."""
from __future__ import annotations

import json
import logging

from langgraph.types import Command

from app.runtime import get_graph, get_saver

log = logging.getLogger()
log.setLevel(logging.INFO)


def handler(event: dict, _context) -> dict:
    saver = get_saver()
    graph = get_graph()
    failures = []

    for record in event.get("Records", []):
        try:
            payload = json.loads(record["body"])
            submission_id = payload["submission_id"]
            config = {"configurable": {"thread_id": submission_id}}

            result = graph.invoke(Command(resume=payload), config=config)
            state = graph.get_state(config)

            if state.next:
                interrupt_data = None
                for t in state.tasks:
                    if t.interrupts:
                        interrupt_data = t.interrupts[0].value
                        break
                saver.write_status(submission_id, "AWAITING_HUMAN", interrupt_data)
            else:
                triage = result.get("triage")
                saver.write_status(
                    submission_id,
                    "DONE",
                    {"triage": triage.model_dump() if triage else None},
                )
        except Exception as e:
            log.exception("resume failed for %s", record.get("messageId"))
            failures.append({"itemIdentifier": record.get("messageId")})

    return {"batchItemFailures": failures}
