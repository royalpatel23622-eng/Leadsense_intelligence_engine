from __future__ import annotations

from pydantic import BaseModel, Field


class ScanCreate(BaseModel):
    url: str = Field(..., min_length=3, max_length=2048, description="Public website URL, e.g. https://example.com")
    max_pages: int | None = Field(None, ge=1, le=30, description="Optional page limit for this scan (1-30)")


def scan_to_dict(scan, domain: str | None = None) -> dict:
    iso = lambda d: d.isoformat() if d else None
    return {
        "id": scan.id, "url": scan.url, "domain": domain or (scan.website.domain if scan.website else None),
        "status": scan.status, "stage": scan.stage, "progress": scan.progress, "status_message": scan.status_message,
        "error": scan.error, "created_at": iso(scan.created_at), "started_at": iso(scan.started_at), "finished_at": iso(scan.finished_at),
        "pages_scanned": scan.pages_scanned, "total_signals": scan.total_signals, "total_opportunities": scan.total_opportunities,
        "high_priority_opportunities": scan.high_priority_opportunities, "overall_score": scan.overall_score,
        "health_score": scan.health_score, "ai_status": scan.ai_status,
    }
