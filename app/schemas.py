from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, ConfigDict

LineOfBusiness = Literal["property", "gl", "auto", "wc", "cyber", "umbrella"]
AppetiteVerdict = Literal["IN", "OUT", "BORDERLINE"]
TriageQueue = Literal["fast_track", "standard", "specialty", "decline"]


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submission_id: str
    insured_name: str
    broker: str
    lob: LineOfBusiness
    naics: str
    state: str = Field(min_length=2, max_length=2)
    tiv: float = Field(ge=0)
    requested_limit: float = Field(ge=0)
    prior_loss_ratio: float = Field(ge=0)
    effective_date: str
    raw: dict = Field(default_factory=dict)


class FieldValue(BaseModel):
    value: str | float | int | None
    confidence: float = Field(ge=0, le=1)


class ExtractedFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    insured_name: FieldValue
    lob: FieldValue
    naics: FieldValue
    state: FieldValue
    tiv: FieldValue
    requested_limit: FieldValue
    prior_loss_ratio: FieldValue

    def min_confidence(self) -> float:
        return min(f.confidence for f in self.__dict__.values())


class AppetiteRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    lob: LineOfBusiness
    naics_prefixes: list[str]
    state_allowlist: list[str]
    tiv_max: float
    loss_ratio_max: float
    borderline_loss_ratio: float = 0.0


class AppetiteDecision(BaseModel):
    verdict: AppetiteVerdict
    reasons: list[str]
    matched_rule: Optional[str] = None


class TriageDecision(BaseModel):
    queue: TriageQueue
    priority: int = Field(ge=1, le=5)
    assignee_pool: str


class HumanResolution(BaseModel):
    """Posted by underwriter to /resolve endpoint."""

    model_config = ConfigDict(extra="forbid")

    submission_id: str
    gate: Literal["low_confidence", "borderline_appetite"]
    corrected_fields: Optional[dict] = None
    override_verdict: Optional[AppetiteVerdict] = None
    notes: Optional[str] = None
