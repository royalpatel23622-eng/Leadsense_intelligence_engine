"""Assemble the 15-section intelligence report (pure, deterministic; AI text is added separately)."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.analyzers import performance as perf_analyzer
from app.analyzers.context import SiteContext
from app.intelligence.opportunities import Opportunity
from app.intelligence.recommendations import recommended_services
from app.intelligence.scoring import overall_score
from app.intelligence.signals import Signal

PENALTY = {"low": 3, "medium": 8, "high": 15, "critical": 25}
HEALTH_WEIGHTS = {"technical": 0.30, "seo": 0.25, "performance": 0.20, "ux": 0.15, "conversion": 0.10}


def compute_health(signals: list[Signal], pages_scanned: int) -> dict:
    cats = {}
    for cat in HEALTH_WEIGHTS:
        penalty, counts = 0.0, {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for s in signals:
            if s.category != cat or s.finding_type == "observation":
                continue
            ratio = 1.0 if s.scope == "site" else min(1.0, s.affected_pages / max(pages_scanned, 1))
            factor = 1.0 if s.finding_type == "confirmed_issue" else 0.35
            penalty += PENALTY[s.severity] * factor * (0.5 + 0.5 * ratio)
            counts[s.severity] += 1
        cats[cat] = {"score": round(max(0.0, 100 - penalty)), "issues_by_severity": counts}
    overall = round(sum(cats[c]["score"] * w for c, w in HEALTH_WEIGHTS.items()))
    return {"overall": overall, "categories": cats,
            "method": "100 minus severity penalties (critical 25, high 15, medium 8, low 3), scaled by page coverage; possible recommendations count at 35%. A heuristic summary, not an industry-standard score."}


def build_limitations(ctx: SiteContext, pages_scanned: int, ai_status: str) -> list[str]:
    lim = [
        f"Only {pages_scanned} page(s) were scanned (limit applied); issues on unscanned pages are not reflected.",
        "Findings come from publicly visible HTML, headers and scripts. Backend systems, private analytics and logged-in areas are not visible.",
        "Absence of a feature (chat, booking, analytics, CRM) means it was not detected, not that it does not exist.",
        "Opportunity scores rate evidence quality and service fit. They are not predictions that the business will buy anything, and no buying intent was verified.",
        "No search rankings, traffic or conversion rates are known; none were claimed.",
        "Core Web Vitals were not measured. HTTP timings are approximate and taken from the scanner's network.",
    ]
    if ctx.browser_note:
        lim.append(ctx.browser_note + ". Mobile and rendering checks were skipped.")
    if not ctx.lighthouse:
        lim.append("Lighthouse was not run; performance findings use approximate HTTP/browser measurements.")
    if ctx.blocked_by_robots:
        lim.append("robots.txt disallowed crawling, so the site was not scanned beyond reading robots.txt.")
    if ctx.skipped_by_robots:
        lim.append(f"{len(ctx.skipped_by_robots)} URL(s) were skipped because robots.txt disallows them.")
    if ctx.discovered_not_crawled:
        lim.append(f"{ctx.discovered_not_crawled} additional internal URL(s) were discovered but not crawled (page limit).")
    if any(p.rendered_with_browser for p in ctx.pages):
        lim.append("Some pages needed JavaScript rendering; their content was analysed from the rendered DOM.")
    if ctx.business is not None:
        lim.append("The business type is a keyword-based guess shown with its evidence. Feature suggestions are ideas for a conversation, not detected needs; a feature marked 'not detected' may exist elsewhere.")
    if any(br.screenshot and br.doc_height > br.shot_h for br in ctx.browser.values()):
        lim.append("Screenshots cover only the top of long pages (desktop 4500px, mobile 3600px). Issues lower on the page are still listed, but without a marker.")
    if ai_status != "ok":
        lim.append("AI interpretation was not available for this scan; all findings, opportunities and scores are deterministic.")
    return lim


def build_report(*, scan: dict, ctx: SiteContext, signals: list[Signal], opps: list[Opportunity], ai: dict | None, ai_status: str, ai_error: str | None, extras: dict | None = None) -> dict:
    pages = ctx.pages
    html_pages = ctx.html_pages
    n = len(html_pages) or len(pages)
    health = compute_health(signals, n)
    by_cat = {c: [s.to_dict() for s in signals if s.category == c and s.finding_type != "observation"] for c in ("technical", "seo", "performance", "ux", "conversion")}
    confirmed = lambda c: [s for s in by_cat[c] if s["finding_type"] == "confirmed_issue"]
    possible = lambda c: [s for s in by_cat[c] if s["finding_type"] == "possible_recommendation"]
    host = ctx.host or urlsplit(scan["url"]).hostname or ""
    tech_by_cat: dict[str, list] = {}
    for t in ctx.technologies:
        tech_by_cat.setdefault(t["category"], []).append(t)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overview": {
            "domain": host, "input_url": scan["url"], "final_url": ctx.final_url, "https": ctx.https_in_use,
            "homepage_title": ctx.homepage.title if ctx.homepage else None, "scan_id": scan["id"],
            "overall_opportunity_score": overall_score([o.score for o in opps]),
            "overall_score_method": "60% best opportunity + 40% mean of top three opportunities. Opportunity quality, not purchase likelihood.",
            "robots_txt": {"found": bool(ctx.robots and ctx.robots.exists), "issues": ctx.robots.issues if ctx.robots else []},
            "sitemap": {"found": bool(ctx.sitemap and ctx.sitemap.exists), "urls_listed": len(ctx.sitemap.urls) if ctx.sitemap else 0},
            "status_note": "Crawling was blocked by robots.txt." if ctx.blocked_by_robots else ("Website could not be reached." if ctx.unreachable else None),
        },
        "pages_scanned": [{"url": p.final_url, "status": p.status_code, "type": p.page_type, "title": p.title, "load_ms": p.load_ms,
                           "words": p.word_count, "depth": p.depth, "error": p.error} for p in pages],
        "technical_health": health,
        "findings": {c: {"confirmed_issues": confirmed(c), "possible_recommendations": possible(c)} for c in by_cat},
        "performance_measurements": perf_analyzer.summarize(ctx),
        "technology": {"detected": ctx.technologies, "by_category": tech_by_cat},
        "signals": [s.to_dict() for s in signals],
        "opportunities": [o.to_dict() for o in opps],
        "recommended_services": recommended_services(opps),
        "outreach": [{"opportunity": o.title, "service": o.service, "angle": o.outreach_angle} for o in opps],
        "ai_analysis": {"status": ai_status, "error": ai_error, "analysis": ai},
        "limitations": build_limitations(ctx, len(pages), ai_status),
        "claim_levels": {
            "confirmed_technical_problem": "Directly observed by the scanner, with evidence.",
            "inferred_business_implication": "A hedged interpretation of what the problem may mean.",
            "potential_commercial_opportunity": "A service that could address it.",
            "unverified_purchasing_intent": "Always unverified. Never assumed.",
        },
    }
    report.update(extras or {})
    return report
