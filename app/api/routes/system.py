from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.ai.service import get_provider
from app.api.schemas.scans import scan_to_dict
from app.crawler.browser import browser_support
from app.database.models import Scan, Website
from app.database.session import get_db
from app.services.pdf_export import reportlab_available

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
def health(request: Request):
    s = request.app.state.settings
    ok, reason = browser_support()
    return {"status": "ok", "browser_analysis": ok and s.use_browser, "browser_note": None if ok else reason,
            "pdf_export": reportlab_available(), "limits": {"max_pages": s.max_pages, "max_depth": s.max_depth, "respect_robots": s.respect_robots}}


@router.get("/ai/status")
async def ai_status(request: Request):
    s = request.app.state.settings
    provider = request.app.state.scans.ai_provider or get_provider(s)
    if provider is None:
        return {"provider": s.ai_provider, "ready": False, "configured": False, "message": "AI is disabled (AI_PROVIDER=none). Deterministic reports still work.", "setup_instructions": []}
    return (await provider.status()).to_dict()


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    """Totals use the latest completed scan per website so repeated scans do not inflate numbers."""
    latest = (select(Scan.website_id, func.max(Scan.created_at).label("m")).where(Scan.status == "completed").group_by(Scan.website_id).subquery())
    rows = db.scalars(select(Scan).join(latest, (Scan.website_id == latest.c.website_id) & (Scan.created_at == latest.c.m)).where(Scan.status == "completed")).all()
    recent = db.scalars(select(Scan).options(joinedload(Scan.website)).order_by(Scan.created_at.desc()).limit(6)).all()
    return {
        "websites_scanned": len(rows),
        "total_scans": db.scalar(select(func.count()).select_from(Scan)) or 0,
        "total_signals": sum(r.total_signals for r in rows),
        "total_opportunities": sum(r.total_opportunities for r in rows),
        "high_priority_opportunities": sum(r.high_priority_opportunities for r in rows),
        "recent_scans": [scan_to_dict(r) for r in recent],
        "basis": "Totals count each website's most recent completed scan.",
    }
