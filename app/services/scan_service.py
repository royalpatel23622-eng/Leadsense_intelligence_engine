"""Scan lifecycle: create -> crawl -> analyse -> opportunities -> AI -> saved report."""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import traceback
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import select

from app.ai.service import AIResult, run_ai_analysis, run_ai_features
from app.config import Settings
from app.crawler.engine import CrawlEngine
from app.database.models import AIAnalysis, Opportunity, Page, Scan, ScanLog, Signal, Website
from app.database.session import session_scope
from app.intelligence.business import detect_business, feature_inventory, suggest_features
from app.intelligence.pipeline import run_opportunity_engine, run_signal_detection
from app.intelligence.recommendations import deterministic_summary
from app.intelligence.report import build_limitations, build_report, compute_health
from app.security import UnsafeURLError, assert_public_url
from app.services.visuals import build_visuals, content_brief, remove_shots

logger = logging.getLogger("websignal")
ACTIVE = ("queued", "running")


class ConflictError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc)


def domain_key(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


class ScanService:
    def __init__(self, settings: Settings, ai_provider=None):
        self.s = settings
        self.ai_provider = ai_provider  # injectable for tests
        self._sem = asyncio.Semaphore(settings.max_concurrent_scans)
        self._tasks: set[asyncio.Task] = set()
        self._by_scan: dict[str, asyncio.Task] = {}

    # ---------- creation ----------
    async def create_scan(self, raw_url: str, max_pages: int | None = None) -> Scan:
        target = await assert_public_url(raw_url, self.s.allow_private_networks)  # raises UnsafeURLError
        key = domain_key(target.url) if not self.s.allow_private_networks else (urlsplit(target.url).netloc.lower())
        with session_scope() as db:
            site = db.scalar(select(Website).where(Website.domain == key))
            if site is None:
                site = Website(domain=key, base_url=target.url)
                db.add(site)
                db.flush()
            busy = db.scalar(select(Scan).where(Scan.website_id == site.id, Scan.status.in_(ACTIVE)))
            if busy:
                raise ConflictError(f"A scan for {key} is already in progress")
            site.scan_count += 1
            site.last_scanned_at = _now()
            site.base_url = target.url
            scan = Scan(website_id=site.id, url=target.url)
            db.add(scan)
            db.flush()
            db.add(ScanLog(scan_id=scan.id, level="info", message=f"Scan queued for {target.url}"))
            return scan

    def start(self, scan_id: str, max_pages: int | None = None) -> asyncio.Task:
        task = asyncio.create_task(self.run(scan_id, max_pages))
        self._tasks.add(task)
        self._by_scan[scan_id] = task
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda _t, sid=scan_id: self._by_scan.pop(sid, None))
        return task

    def cancel(self, scan_id: str) -> bool:
        task = self._by_scan.get(scan_id)
        if task and not task.done():
            task.cancel()
            return True
        return False

    async def wait_all(self):
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---------- helpers ----------
    def _log(self, scan_id: str):
        def log(level: str, message: str):
            with session_scope() as db:
                db.add(ScanLog(scan_id=scan_id, level=level, message=message[:1000]))
        return log

    def _update(self, scan_id: str, **fields):
        with session_scope() as db:
            scan = db.get(Scan, scan_id)
            if scan:
                for k, v in fields.items():
                    setattr(scan, k, v)

    def _progress(self, scan_id: str):
        async def cb(stage: str, pct: int, msg: str | None = None):
            self._update(scan_id, stage=stage, progress=pct, status_message=msg)
        return cb

    # ---------- main pipeline ----------
    async def run(self, scan_id: str, max_pages: int | None = None) -> None:
        async with self._sem:
            log = self._log(scan_id)
            self._update(scan_id, status="running", stage="starting", progress=2, started_at=_now(), status_message="Starting scan")
            try:
                with session_scope() as db:
                    url = db.get(Scan, scan_id).url
                cfg = dataclasses.replace(self.s, max_pages=max(1, min(int(max_pages), 30))) if max_pages else self.s
                engine = CrawlEngine(cfg, log, self._progress(scan_id))
                ctx = await engine.run(url)
                if ctx.unreachable:
                    log("error", f"Website unreachable: {ctx.fetch_error}")
                    self._update(scan_id, status="failed", stage="failed", progress=100, finished_at=_now(),
                                 error=f"The website could not be reached ({ctx.fetch_error}).", status_message="Website unreachable")
                    return
                await self._progress(scan_id)("analysis", 80, "Detecting signals")
                signals = run_signal_detection(ctx)
                log("info", f"{len(signals)} signal(s) detected")
                await self._progress(scan_id)("opportunities", 88, "Building opportunities")
                opps = run_opportunity_engine(ctx, signals)
                log("info", f"{len(opps)} opportunity(ies) identified")
                scan_meta = {"id": scan_id, "url": url}
                ctx.business = detect_business(ctx)
                ctx.feature_inventory = feature_inventory(ctx)
                visuals = build_visuals(scan_id, ctx, signals, self.s.screenshots_dir)
                log("info", f"Business profile: {ctx.business['label']} (confidence {ctx.business['confidence']}); {len(visuals)} annotated screenshot(s)")
                extras = {"business_profile": ctx.business, "feature_inventory": ctx.feature_inventory, "visual": visuals, "content_brief": content_brief(ctx),
                          "feature_suggestions": {"rule_based": suggest_features(ctx.business, ctx.feature_inventory, signals), "ai": None}}
                report = build_report(scan=scan_meta, ctx=ctx, signals=signals, opps=opps, ai=None, ai_status="pending", ai_error=None, extras=extras)
                report["overview"]["summary"] = deterministic_summary(ctx.host, signals, opps, len(ctx.pages), report["technical_health"])
                await self._progress(scan_id)("ai", 92, "Running AI interpretation")
                ai = await run_ai_analysis(self.s, report, self.ai_provider)
                log("info" if ai.status == "ok" else "warning", f"AI analysis: {ai.status}" + (f" ({ai.error})" if ai.error else ""))
                await self._progress(scan_id)("ai", 96, "Generating feature ideas")
                feats = await run_ai_features(self.s, report, self.ai_provider)
                log("info" if feats["status"] == "ok" else "warning", f"AI feature ideas: {feats['status']} ({len(feats['ideas'])} idea(s))" + (f" - {feats['error']}" if feats["error"] else ""))
                report["feature_suggestions"]["ai"] = feats
                self._apply_ai(report, ai, ctx, len(ctx.pages))
                self._persist(scan_id, ctx, signals, opps, report, ai)
                final = "blocked" if ctx.blocked_by_robots else "completed"
                self._update(scan_id, status=final, stage="done", progress=100, finished_at=_now(), status_message="Scan complete" if final == "completed" else "Blocked by robots.txt",
                             error=None if final == "completed" else "robots.txt disallows crawling this site; no pages were scanned.")
                log("info", f"Scan {final}")
            except asyncio.CancelledError:
                log("warning", "Scan cancelled by user")
                remove_shots(self.s.screenshots_dir, scan_id)
                self._update(scan_id, status="cancelled", stage="cancelled", progress=100, finished_at=_now(), error="Scan cancelled.", status_message="Cancelled")
            except UnsafeURLError as exc:
                log("error", f"URL rejected: {exc}")
                self._update(scan_id, status="failed", stage="failed", progress=100, finished_at=_now(), error=f"URL rejected: {exc}")
            except Exception as exc:  # noqa: BLE001 - report any pipeline failure to the user, keep server alive
                logger.error("Scan %s crashed: %s", scan_id, traceback.format_exc())
                log("error", f"Unexpected error: {type(exc).__name__}: {exc}")
                self._update(scan_id, status="failed", stage="failed", progress=100, finished_at=_now(), error=f"Unexpected error: {type(exc).__name__}: {str(exc)[:300]}")

    def _apply_ai(self, report: dict, ai: AIResult, ctx, pages: int) -> None:
        report["ai_analysis"] = {"status": ai.status, "error": ai.error, "provider": ai.provider, "model": ai.model,
                                 "analysis": ai.analysis, "warnings": ai.warnings, "duration_ms": ai.duration_ms}
        insights = {i["opportunity_id"]: i for i in (ai.analysis or {}).get("opportunity_insights", [])}
        for o in report["opportunities"]:
            o["ai_notes"] = insights.get(o["rule_id"])
        report["limitations"] = build_limitations(ctx, pages, ai.status)

    def _persist(self, scan_id: str, ctx, signals, opps, report: dict, ai: AIResult) -> None:
        with session_scope() as db:
            scan = db.get(Scan, scan_id)
            seen = set()
            for p in ctx.pages:
                if p.url in seen:
                    continue
                seen.add(p.url)
                db.add(Page(scan_id=scan_id, url=p.url[:2048], final_url=p.final_url[:2048], status_code=p.status_code, page_type=p.page_type,
                            depth=p.depth, title=(p.title or None) and p.title[:500], word_count=p.word_count, load_ms=p.load_ms,
                            size_bytes=p.size_bytes, error=p.error, data=p.to_storable()))
            for s in signals:
                db.add(Signal(scan_id=scan_id, signal_code=s.signal_id, category=s.category, signal_type=s.signal_type, title=s.title,
                              description=s.description, evidence=s.evidence, severity=s.severity, confidence=s.confidence,
                              affected_pages=s.affected_pages, finding_type=s.finding_type, scope=s.scope,
                              detected_at=datetime.fromisoformat(s.detected_at)))
            for o in opps:
                db.add(Opportunity(scan_id=scan_id, rule_id=o.rule_id, title=o.title, service=o.service, rank=o.rank, score=o.score, tier=o.tier,
                                   score_dimensions=o.dimensions, signal_codes=o.signal_ids,
                                   details={"confirmed_problem": o.confirmed_problem, "inferred_implication": o.inferred_implication,
                                            "potential_opportunity": o.potential_opportunity, "purchase_intent": o.purchase_intent,
                                            "why_service": o.why_service, "outreach_angle": o.outreach_angle}))
            db.add(AIAnalysis(scan_id=scan_id, provider=ai.provider, model=ai.model, status=ai.status, analysis=ai.analysis,
                              warnings=ai.warnings, error=ai.error, duration_ms=ai.duration_ms))
            scan.pages_scanned = len(ctx.pages)
            scan.total_signals = len(signals)
            scan.total_opportunities = len(opps)
            scan.high_priority_opportunities = sum(1 for o in opps if o.score >= 80)
            scan.overall_score = report["overview"]["overall_opportunity_score"]
            scan.health_score = report["technical_health"]["overall"]
            scan.ai_status = ai.status
            scan.technology = ctx.technologies
            scan.report = report

    # ---------- re-run AI on a saved scan ----------
    async def rerun_ai(self, scan_id: str) -> AIResult:
        with session_scope() as db:
            scan = db.get(Scan, scan_id)
            if scan is None or not scan.report:
                raise LookupError("Scan or report not found")
            report = dict(scan.report)
        ai = await run_ai_analysis(self.s, report, self.ai_provider)
        feats = await run_ai_features(self.s, report, self.ai_provider)
        report["ai_analysis"] = {"status": ai.status, "error": ai.error, "provider": ai.provider, "model": ai.model,
                                 "analysis": ai.analysis, "warnings": ai.warnings, "duration_ms": ai.duration_ms}
        fs = dict(report.get("feature_suggestions") or {"rule_based": [], "ai": None})
        fs["ai"] = feats
        report["feature_suggestions"] = fs
        insights = {i["opportunity_id"]: i for i in (ai.analysis or {}).get("opportunity_insights", [])}
        for o in report["opportunities"]:
            o["ai_notes"] = insights.get(o["rule_id"])
        lim = [l for l in report["limitations"] if not l.startswith("AI interpretation was not available")]
        if ai.status != "ok":
            lim.append("AI interpretation was not available for this scan; all findings, opportunities and scores are deterministic.")
        report["limitations"] = lim
        with session_scope() as db:
            scan = db.get(Scan, scan_id)
            scan.report = report
            scan.ai_status = ai.status
            db.add(AIAnalysis(scan_id=scan_id, provider=ai.provider, model=ai.model, status=ai.status, analysis=ai.analysis,
                              warnings=ai.warnings, error=ai.error, duration_ms=ai.duration_ms))
        return ai

    def mark_interrupted(self) -> int:
        """On startup: scans left 'running' by a previous process can never finish."""
        with session_scope() as db:
            rows = db.scalars(select(Scan).where(Scan.status.in_(ACTIVE))).all()
            for r in rows:
                r.status, r.stage, r.error, r.finished_at = "failed", "failed", "Scan was interrupted by a server restart.", _now()
            return len(rows)
