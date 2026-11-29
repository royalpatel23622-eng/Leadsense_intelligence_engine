from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.schemas.scans import ScanCreate, scan_to_dict
from app.database.models import Page, Scan, ScanLog, Signal
from app.database.session import get_db
from app.security import UnsafeURLError
from app.services.pdf_export import report_to_pdf, reportlab_available
from app.services.scan_service import ConflictError
from app.services.visuals import remove_shots, shots_path

router = APIRouter(prefix="/api/scans", tags=["scans"])


def _scan_or_404(db: Session, scan_id: str) -> Scan:
    scan = db.scalar(select(Scan).options(joinedload(Scan.website)).where(Scan.id == scan_id))
    if scan is None:
        raise HTTPException(404, "Scan not found")
    return scan


@router.post("", status_code=202)
async def create_scan(body: ScanCreate, request: Request):
    svc = request.app.state.scans
    try:
        scan = await svc.create_scan(body.url, body.max_pages)
    except UnsafeURLError as exc:
        raise HTTPException(400, f"This URL cannot be scanned: {exc}")
    except ConflictError as exc:
        raise HTTPException(409, str(exc))
    svc.start(scan.id, body.max_pages)
    return {"id": scan.id, "status": "queued", "url": scan.url}


@router.get("")
def list_scans(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    rows = db.scalars(select(Scan).options(joinedload(Scan.website)).order_by(Scan.created_at.desc()).limit(limit).offset(offset)).all()
    return {"items": [scan_to_dict(s) for s in rows]}


@router.get("/{scan_id}")
def get_scan(scan_id: str, db: Session = Depends(get_db)):
    return scan_to_dict(_scan_or_404(db, scan_id))


@router.get("/{scan_id}/report")
def get_report(scan_id: str, db: Session = Depends(get_db)):
    scan = _scan_or_404(db, scan_id)
    if not scan.report:
        raise HTTPException(409, f"No report available (scan status: {scan.status})")
    return {"scan": scan_to_dict(scan), "report": scan.report}


@router.get("/{scan_id}/report.json")
def download_json(scan_id: str, db: Session = Depends(get_db)):
    scan = _scan_or_404(db, scan_id)
    if not scan.report:
        raise HTTPException(409, "No report available")
    name = f"websignal-{scan.website.domain}-{scan.id[:8]}.json"
    return Response(json.dumps({"scan": scan_to_dict(scan), "report": scan.report}, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/{scan_id}/report.pdf")
def download_pdf(scan_id: str, db: Session = Depends(get_db)):
    scan = _scan_or_404(db, scan_id)
    if not scan.report:
        raise HTTPException(409, "No report available")
    if not reportlab_available():
        raise HTTPException(501, "PDF export needs the optional 'reportlab' package (pip install reportlab)")
    name = f"websignal-{scan.website.domain}-{scan.id[:8]}.pdf"
    return Response(report_to_pdf(scan.report), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/{scan_id}/logs")
def get_logs(scan_id: str, after: int = 0, db: Session = Depends(get_db)):
    _scan_or_404(db, scan_id)
    rows = db.scalars(select(ScanLog).where(ScanLog.scan_id == scan_id, ScanLog.id > after).order_by(ScanLog.id).limit(500)).all()
    return {"items": [{"id": r.id, "ts": r.ts.isoformat(), "level": r.level, "message": r.message} for r in rows]}


@router.get("/{scan_id}/pages")
def get_pages(scan_id: str, db: Session = Depends(get_db)):
    _scan_or_404(db, scan_id)
    rows = db.scalars(select(Page).where(Page.scan_id == scan_id).order_by(Page.id)).all()
    return {"items": [{"url": p.final_url, "status": p.status_code, "type": p.page_type, "title": p.title, "load_ms": p.load_ms,
                       "words": p.word_count, "error": p.error} for p in rows]}


@router.post("/{scan_id}/ai")
async def rerun_ai(scan_id: str, request: Request, db: Session = Depends(get_db)):
    scan = _scan_or_404(db, scan_id)
    if not scan.report:
        raise HTTPException(409, "No report available to analyse")
    ai = await request.app.state.scans.rerun_ai(scan_id)
    return {"status": ai.status, "error": ai.error, "warnings": ai.warnings}


@router.delete("/{scan_id}", status_code=204)
def delete_scan(scan_id: str, request: Request, db: Session = Depends(get_db)):
    scan = _scan_or_404(db, scan_id)
    if scan.status in ("queued", "running"):
        raise HTTPException(409, "Cannot delete a scan that is still running")
    db.delete(scan)
    remove_shots(request.app.state.settings.screenshots_dir, scan_id)
    return Response(status_code=204)


@router.post("/{scan_id}/cancel")
def cancel_scan(scan_id: str, request: Request, db: Session = Depends(get_db)):
    scan = _scan_or_404(db, scan_id)
    if scan.status not in ("queued", "running"):
        raise HTTPException(409, f"Scan is already {scan.status}")
    if not request.app.state.scans.cancel(scan_id):
        raise HTTPException(409, "Scan is not running in this server process")
    return {"status": "cancelling"}


@router.get("/{scan_id}/shots/{name}")
def get_screenshot(scan_id: str, name: str, request: Request, db: Session = Depends(get_db)):
    _scan_or_404(db, scan_id)
    if not re.fullmatch(r"p\d{1,2}-(desktop|mobile)\.jpg", name):
        raise HTTPException(404, "Screenshot not found")
    path = Path(shots_path(request.app.state.settings.screenshots_dir, scan_id)) / name
    if not path.is_file():
        raise HTTPException(404, "Screenshot not found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{scan_id}/compare")
def compare_with_previous(scan_id: str, db: Session = Depends(get_db)):
    """What changed since the previous completed scan of the same website."""
    scan = _scan_or_404(db, scan_id)
    prev = db.scalar(select(Scan).where(Scan.website_id == scan.website_id, Scan.status == "completed", Scan.created_at < scan.created_at)
                     .order_by(Scan.created_at.desc()).limit(1))
    if prev is None or scan.status != "completed":
        return {"previous": None}
    def load(sid):
        rows = db.scalars(select(Signal).where(Signal.scan_id == sid, Signal.finding_type != "observation")).all()
        return {r.signal_type: r for r in rows}
    cur, old = load(scan.id), load(prev.id)
    rank = {"low": 0, "medium": 1, "high": 2, "critical": 3}
    item = lambda r: {"signal_type": r.signal_type, "title": r.title, "severity": r.severity, "category": r.category, "affected_pages": r.affected_pages}
    return {
        "previous": {"id": prev.id, "created_at": prev.created_at.isoformat(), "overall_score": prev.overall_score, "health_score": prev.health_score, "pages_scanned": prev.pages_scanned},
        "new": [item(r) for t, r in cur.items() if t not in old],
        "resolved": [item(r) for t, r in old.items() if t not in cur],
        "worse": [{**item(r), "was": old[t].severity} for t, r in cur.items() if t in old and rank[r.severity] > rank[old[t].severity]],
        "better": [{**item(r), "was": old[t].severity} for t, r in cur.items() if t in old and rank[r.severity] < rank[old[t].severity]],
        "unchanged": sum(1 for t, r in cur.items() if t in old and r.severity == old[t].severity),
        "score_change": None if scan.overall_score is None or prev.overall_score is None else round(scan.overall_score - prev.overall_score, 1),
        "health_change": None if scan.health_score is None or prev.health_score is None else scan.health_score - prev.health_score,
    }
