from __future__ import annotations

from app.schemas import AppetiteDecision, AppetiteRule, ExtractedFields

RULES: list[AppetiteRule] = [
    AppetiteRule(
        name="property-standard",
        lob="property",
        naics_prefixes=["23", "31", "32", "33", "44", "45", "52", "53"],
        state_allowlist=["CA", "TX", "NY", "FL", "IL", "PA", "OH", "GA", "NC", "MI"],
        tiv_max=50_000_000,
        loss_ratio_max=0.65,
        borderline_loss_ratio=0.55,
    ),
    AppetiteRule(
        name="gl-standard",
        lob="gl",
        naics_prefixes=["54", "56", "62", "72", "81"],
        state_allowlist=["CA", "TX", "NY", "FL", "IL", "PA", "OH", "GA", "NC", "MI", "WA", "AZ"],
        tiv_max=10_000_000,
        loss_ratio_max=0.70,
        borderline_loss_ratio=0.60,
    ),
    AppetiteRule(
        name="cyber-standard",
        lob="cyber",
        naics_prefixes=["51", "54", "62"],
        state_allowlist=["CA", "TX", "NY", "FL", "IL", "WA", "MA", "VA"],
        tiv_max=25_000_000,
        loss_ratio_max=0.50,
        borderline_loss_ratio=0.40,
    ),
]


def _value(extracted: ExtractedFields, attr: str):
    return getattr(extracted, attr).value


def evaluate(extracted: ExtractedFields) -> AppetiteDecision:
    """Walk RULES. Return first matching verdict or OUT."""
    lob = _value(extracted, "lob")
    naics = str(_value(extracted, "naics") or "")
    state = str(_value(extracted, "state") or "").upper()
    tiv = float(_value(extracted, "tiv") or 0)
    lr = float(_value(extracted, "prior_loss_ratio") or 0)

    reasons: list[str] = []
    for rule in RULES:
        if rule.lob != lob:
            continue
        rule_reasons: list[str] = []
        borderline = False

        if not any(naics.startswith(p) for p in rule.naics_prefixes):
            rule_reasons.append(f"naics {naics} not in {rule.name} prefixes")
        if state not in rule.state_allowlist:
            rule_reasons.append(f"state {state} not in {rule.name} allowlist")
        if tiv > rule.tiv_max:
            rule_reasons.append(f"tiv {tiv} exceeds {rule.tiv_max}")
        if lr > rule.loss_ratio_max:
            rule_reasons.append(f"loss_ratio {lr} exceeds {rule.loss_ratio_max}")
        elif lr > rule.borderline_loss_ratio:
            borderline = True
            rule_reasons.append(
                f"loss_ratio {lr} above borderline {rule.borderline_loss_ratio}"
            )

        if not rule_reasons:
            return AppetiteDecision(verdict="IN", reasons=["clean fit"], matched_rule=rule.name)
        if borderline and len(rule_reasons) == 1:
            return AppetiteDecision(
                verdict="BORDERLINE", reasons=rule_reasons, matched_rule=rule.name
            )
        reasons.extend(rule_reasons)

    if not reasons:
        reasons = [f"no rule for lob={lob}"]
    return AppetiteDecision(verdict="OUT", reasons=reasons)
