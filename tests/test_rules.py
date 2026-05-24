from app.rules import evaluate
from app.schemas import ExtractedFields, FieldValue


def _ef(**over) -> ExtractedFields:
    base = {
        "insured_name": FieldValue(value="Acme", confidence=0.9),
        "lob": FieldValue(value="property", confidence=0.95),
        "naics": FieldValue(value="23711", confidence=0.9),
        "state": FieldValue(value="CA", confidence=0.95),
        "tiv": FieldValue(value=5_000_000, confidence=0.9),
        "requested_limit": FieldValue(value=10_000_000, confidence=0.9),
        "prior_loss_ratio": FieldValue(value=0.3, confidence=0.9),
    }
    base.update(over)
    return ExtractedFields(**base)


def test_in_appetite():
    d = evaluate(_ef())
    assert d.verdict == "IN"
    assert d.matched_rule == "property-standard"


def test_out_state():
    d = evaluate(_ef(state=FieldValue(value="WY", confidence=0.9)))
    assert d.verdict == "OUT"
    assert any("state WY" in r for r in d.reasons)


def test_borderline_loss_ratio():
    d = evaluate(_ef(prior_loss_ratio=FieldValue(value=0.60, confidence=0.9)))
    assert d.verdict == "BORDERLINE"
    assert d.matched_rule == "property-standard"


def test_out_no_rule_for_lob():
    d = evaluate(_ef(lob=FieldValue(value="auto", confidence=0.9)))
    assert d.verdict == "OUT"


def test_out_tiv_too_large():
    d = evaluate(_ef(tiv=FieldValue(value=999_000_000, confidence=0.9)))
    assert d.verdict == "OUT"
