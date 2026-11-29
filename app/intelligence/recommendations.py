"""Deterministic recommendations and outreach angles (used with or without AI)."""
from __future__ import annotations

from app.intelligence.opportunities import Opportunity


def outreach_angle(op: Opportunity, host: str) -> str:
    lead = next((e for e in op.evidence if e["finding_type"] == "confirmed_issue"), op.evidence[0] if op.evidence else None)
    if lead is None:
        return ""
    obs = (lead.get("observation") or lead["title"]).rstrip(".")
    where = f" on {lead['url']}" if lead.get("url") else ""
    if lead["finding_type"] == "confirmed_issue":
        opener = f"Open with one verifiable observation: \"{obs}\"{where}."
    else:
        opener = f"Frame it as a question, not a defect: \"{obs}\"{where} (heuristic, may have a reason)."
    return (f"{opener} Then offer a short, no-obligation review of {op.service.lower()} for {host}. "
            "Ask whether it is a priority for them; do not assume they intend to buy.")


def recommended_services(opps: list[Opportunity]) -> list[dict]:
    seen, out = set(), []
    for o in opps:
        if o.service in seen:
            continue
        seen.add(o.service)
        out.append({"service": o.service, "opportunity": o.title, "score": o.score, "tier": o.tier, "rank": o.rank, "what": o.potential_opportunity})
    return out


def next_steps(op: Opportunity) -> list[str]:
    steps = [f"Re-check the evidence manually: {e['url'] or 'site'} ({e['title']})" for e in op.evidence[:2]]
    steps.append(f"Scope a small proposal: {op.potential_opportunity}")
    return steps


def deterministic_summary(host: str, signals: list, opps: list, pages_scanned: int, health: dict) -> str:
    """Plain-language summary built only from computed facts. Shown when AI is unavailable."""
    real = [s for s in signals if s.finding_type != "observation"]
    confirmed = [s for s in real if s.finding_type == "confirmed_issue"]
    sev = {k: sum(1 for s in confirmed if s.severity == k) for k in ("critical", "high", "medium", "low")}
    text = (f"{pages_scanned} page(s) of {host} were scanned. {len(confirmed)} confirmed issue(s) were found "
            f"({sev['critical']} critical, {sev['high']} high, {sev['medium']} medium, {sev['low']} low) and "
            f"{len(real) - len(confirmed)} possible recommendation(s). Overall technical health scores {health['overall']}/100 on a heuristic scale.")
    if opps:
        top = ", ".join(f"{o.title} ({o.score:.0f})" for o in opps[:3])
        text += f" Highest-scoring potential opportunities: {top}. These describe evidence-backed service fit, not confirmed buying intent."
    else:
        text += " No commercial opportunities were identified from the detected signals."
    return text
