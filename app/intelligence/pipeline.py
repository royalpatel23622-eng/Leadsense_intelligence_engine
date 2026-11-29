"""Deterministic analysis pipeline: SiteContext -> signals -> opportunities."""
from __future__ import annotations

from app.analyzers import performance, seo, technical, technology, ux
from app.analyzers.context import SiteContext
from app.intelligence.opportunities import Opportunity, build_opportunities
from app.intelligence.recommendations import outreach_angle
from app.intelligence.signals import Signal, SignalCollector


def run_signal_detection(ctx: SiteContext) -> list[Signal]:
    col = SignalCollector()
    technology.analyze(ctx, col)  # first: sets ctx.technologies used by UX/conversion
    technical.analyze(ctx, col)
    seo.analyze(ctx, col)
    performance.analyze(ctx, col)
    ux.analyze(ctx, col)
    return col.build()


def run_opportunity_engine(ctx: SiteContext, signals: list[Signal]) -> list[Opportunity]:
    pages = len(ctx.html_pages) or len(ctx.pages) or 1
    opps = build_opportunities(signals, pages)
    for o in opps:
        o.outreach_angle = outreach_angle(o, ctx.host)
    return opps
