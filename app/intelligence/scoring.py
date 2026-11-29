"""Transparent, deterministic opportunity-quality score (0-100). No LLM involvement.

This is a measure of how well-evidenced and relevant an opportunity is. It is NOT a prediction
that the website owner will buy anything.

Dimensions and weights:
  problem_severity    30%  0.6 * worst signal + 0.4 * mean signal (low=25, medium=50, high=75, critical=100;
                           possible recommendations count at 60%)
  evidence_confidence 30%  mean(signal confidence * finding factor) * 100
                           (confirmed=1.0, possible recommendation=0.7, observation=0.5)
  service_relevance   25%  rule relevance * 100 * (0.75 + 0.25 * coverage), coverage = distinct signal types / rule target
  scope_of_impact     15%  100 * (0.7 * widest page coverage + 0.3 * min(1, distinct signal types / 4)); site-wide signals = 100% coverage
"""
from __future__ import annotations

from dataclasses import dataclass

SEVERITY_POINTS = {"low": 25, "medium": 50, "high": 75, "critical": 100}
FINDING_FACTOR = {"confirmed_issue": 1.0, "possible_recommendation": 0.7, "observation": 0.5}
RECOMMENDATION_SEVERITY_FACTOR = 0.6
WEIGHTS = {"problem_severity": 0.30, "evidence_confidence": 0.30, "service_relevance": 0.25, "scope_of_impact": 0.15}
TIERS = [(80, "High-priority opportunity"), (60, "Good opportunity"), (40, "Moderate opportunity"), (0, "Low-priority opportunity")]


def tier_for(score: float) -> str:
    for threshold, label in TIERS:
        if score >= threshold:
            return label
    return TIERS[-1][1]


@dataclass
class ScoreResult:
    total: float
    tier: str
    dimensions: dict


def score_opportunity(signals: list, relevance: float, coverage_target: int, pages_scanned: int) -> ScoreResult:
    """`signals` are intelligence.signals.Signal objects (or anything with the same attributes)."""
    if not signals:
        return ScoreResult(0.0, tier_for(0), {})
    sev_vals = []
    for s in signals:
        pts = SEVERITY_POINTS[s.severity]
        if s.finding_type != "confirmed_issue":
            pts *= RECOMMENDATION_SEVERITY_FACTOR
        sev_vals.append(pts)
    severity = 0.6 * max(sev_vals) + 0.4 * (sum(sev_vals) / len(sev_vals))

    confidence = 100 * sum(s.confidence * FINDING_FACTOR.get(s.finding_type, 0.5) for s in signals) / len(signals)

    types = len({s.signal_type for s in signals})
    coverage = min(1.0, types / max(coverage_target, 1))
    relevance_val = relevance * 100 * (0.75 + 0.25 * coverage)

    ratios = [1.0 if s.scope == "site" else min(1.0, s.affected_pages / max(pages_scanned, 1)) for s in signals]
    scope = 100 * (0.7 * max(ratios) + 0.3 * min(1.0, types / 4))

    dims = {
        "problem_severity": _dim(severity, f"Worst signal {max(sev_vals):.0f}/100, mean {sum(sev_vals)/len(sev_vals):.0f}/100 across {len(signals)} signal(s); possible recommendations count at 60%."),
        "evidence_confidence": _dim(confidence, f"Mean detection confidence weighted by evidence type ({_mix(signals)})."),
        "service_relevance": _dim(relevance_val, f"Service fit {relevance:.2f}; {types} of {coverage_target} typical signal types present."),
        "scope_of_impact": _dim(scope, f"Widest coverage {max(ratios)*100:.0f}% of scanned pages (site-wide signals count as 100%); {types} distinct signal type(s)."),
    }
    total = 0.0
    for name, d in dims.items():
        d["weight"] = WEIGHTS[name]
        d["weighted"] = round(d["value"] * WEIGHTS[name], 2)
        total += d["value"] * WEIGHTS[name]
    total = round(min(100.0, max(0.0, total)), 1)
    return ScoreResult(total, tier_for(total), dims)


def _dim(value: float, explanation: str) -> dict:
    return {"value": round(min(100.0, max(0.0, value)), 1), "explanation": explanation}


def _mix(signals) -> str:
    counts: dict[str, int] = {}
    for s in signals:
        counts[s.finding_type] = counts.get(s.finding_type, 0) + 1
    return ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in counts.items())


def overall_score(opportunity_scores: list[float]) -> float:
    """Website-level summary: 60% best opportunity + 40% mean of the top three."""
    if not opportunity_scores:
        return 0.0
    top = sorted(opportunity_scores, reverse=True)
    return round(0.6 * top[0] + 0.4 * (sum(top[:3]) / len(top[:3])), 1)
