from __future__ import annotations

import json
import os
from functools import lru_cache

import boto3
from anthropic import Anthropic

from app.schemas import ExtractedFields, TriageDecision, AppetiteDecision

MODEL = os.environ.get("LLM_MODEL", "claude-haiku-4-5-20251001")


@lru_cache(maxsize=1)
def _api_key() -> str:
    """Return ANTHROPIC_API_KEY. If unset, fetch from Secrets Manager."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    arn = os.environ.get("ANTHROPIC_SECRET_ARN")
    if not arn:
        raise RuntimeError("neither ANTHROPIC_API_KEY nor ANTHROPIC_SECRET_ARN is set")
    sm = boto3.client("secretsmanager")
    resp = sm.get_secret_value(SecretId=arn)
    payload = json.loads(resp["SecretString"])
    return payload["api_key"]

EXTRACT_SYSTEM = """You are an insurance underwriting data extractor.
Given a raw submission JSON, return a STRICT JSON object matching the ExtractedFields schema.
Each field has shape {"value": <typed>, "confidence": <0.0-1.0>}.
Use 0.0-1.0 confidence honestly. If a field is missing or ambiguous, set value=null and confidence below 0.5.
Fields required: insured_name, lob, naics, state, tiv, requested_limit, prior_loss_ratio.
- lob ∈ {property, gl, auto, wc, cyber, umbrella}
- state is 2-letter US code uppercase
- numeric fields as numbers, not strings
Return ONLY the JSON object, no prose."""

TRIAGE_SYSTEM = """You are an insurance triage router.
Given an appetite decision and extracted submission fields, return strict JSON:
{"queue": "fast_track"|"standard"|"specialty"|"decline", "priority": 1-5, "assignee_pool": str}
Rules of thumb:
- OUT verdict → decline, priority 5, pool "auto-decline"
- IN + tiv < 5M + clean loss ratio → fast_track, priority 2, pool "junior-uw"
- IN + larger account → standard, priority 3, pool "standard-uw"
- BORDERLINE or cyber/umbrella → specialty, priority 4, pool "specialty-uw"
Return ONLY the JSON object."""


@lru_cache(maxsize=1)
def _client() -> Anthropic:
    return Anthropic(api_key=_api_key())


def _cached_system(text: str) -> list[dict]:
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def _call(system: str, user: str, max_tokens: int = 1024) -> str:
    resp = _client().messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        system=_cached_system(system),
        messages=[{"role": "user", "content": user}],
    )
    text = "".join(block.text for block in resp.content if block.type == "text").strip()
    # Haiku sometimes wraps JSON in markdown fences. Strip them.
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[: -3].rstrip()
    return text


def extract_fields(raw_submission: dict) -> ExtractedFields:
    user = "Submission JSON:\n" + json.dumps(raw_submission, default=str)
    text = _call(EXTRACT_SYSTEM, user, max_tokens=2048)
    return ExtractedFields.model_validate_json(text)


def route_triage(decision: AppetiteDecision, extracted: ExtractedFields) -> TriageDecision:
    payload = {
        "appetite": decision.model_dump(),
        "fields": extracted.model_dump(),
    }
    text = _call(TRIAGE_SYSTEM, json.dumps(payload), max_tokens=256)
    return TriageDecision.model_validate_json(text)
