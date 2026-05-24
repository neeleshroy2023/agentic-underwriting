"""API Gateway POST /submissions/{id}/resolve handler.

Publishes resume payload to SQS. The resume Lambda picks it up.
"""
from __future__ import annotations

import json
import logging
import os

import boto3
from pydantic import ValidationError

from app.schemas import HumanResolution

log = logging.getLogger()
log.setLevel(logging.INFO)

RESUME_QUEUE_URL = os.environ.get("RESUME_QUEUE_URL", "")

_sqs = boto3.client("sqs")


def _response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }


def handler(event: dict, _context) -> dict:
    submission_id = (event.get("pathParameters") or {}).get("id")
    if not submission_id:
        return _response(400, {"error": "missing submission id"})

    try:
        payload = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _response(400, {"error": "invalid json"})

    payload["submission_id"] = submission_id
    try:
        HumanResolution.model_validate(payload)
    except ValidationError as e:
        return _response(400, {"error": "schema", "detail": e.errors()})

    _sqs.send_message(
        QueueUrl=RESUME_QUEUE_URL,
        MessageBody=json.dumps(payload),
        MessageGroupId=submission_id,
        MessageDeduplicationId=f"{submission_id}-{payload.get('gate')}",
    )
    return _response(202, {"submission_id": submission_id, "status": "queued"})
