"""Turn browser layout facts into 'issues on the site': stored screenshots + numbered markers linked to signals."""
from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import urldefrag

from app.analyzers.context import SiteContext
from app.intelligence.signals import SEVERITY_RANK, Signal


def _norm(u: str | None) -> str:
    return urldefrag(u or "")[0].rstrip("/")


def signal_urls(s: Signal) -> set[str]:
    urls = {_norm(s.evidence.get("url"))} | {_norm(u) for u in s.evidence.get("urls", [])}
    urls |= {_norm(e.get("url")) for e in s.evidence.get("examples", [])}
    return {u for u in urls if u}


def shots_path(base: str, scan_id: str) -> Path:
    return Path(base) / scan_id


def remove_shots(base: str, scan_id: str) -> None:
    shutil.rmtree(shots_path(base, scan_id), ignore_errors=True)


def build_visuals(scan_id: str, ctx: SiteContext, signals: list[Signal], shots_dir: str) -> list[dict]:
    """Write screenshots to disk, attach element-level evidence to signals, return report entries."""
    by_type = {s.signal_type: s for s in signals}
    out_dir = shots_path(shots_dir, scan_id)
    visuals: list[dict] = []
    elements: dict[str, list[dict]] = {}
    for i, (url, br) in enumerate(ctx.browser.items()):
        if br.error:
            continue
        for device, data, w, h, raw_markers in (("desktop", br.screenshot, br.shot_w, br.shot_h, br.markers),
                                                ("mobile", br.mobile_screenshot, br.mobile_shot_w, br.mobile_shot_h, br.mobile_markers)):
            if not data:
                continue
            out_dir.mkdir(parents=True, exist_ok=True)
            vid = f"p{i}-{device}"
            (out_dir / f"{vid}.jpg").write_bytes(data)
            markers = []
            for m in sorted(raw_markers, key=lambda m: (m["y"], m["x"])):
                sig = by_type.get(m["type"])
                if sig is None or m["x"] >= w or m["y"] >= h:
                    continue
                markers.append({"n": len(markers) + 1, "signal_id": sig.signal_id, "signal_type": sig.signal_type, "severity": sig.severity,
                                "title": sig.title, "label": m["label"], "snippet": m["snippet"],
                                "x": m["x"], "y": m["y"], "w": min(m["w"], w - m["x"]), "h": min(m["h"], h - m["y"])})
                elements.setdefault(sig.signal_id, []).append({"page": url, "device": device, "label": m["label"], "snippet": m["snippet"]})
            marked = {m["signal_id"] for m in markers}
            page_issues = [{"signal_id": s.signal_id, "title": s.title, "severity": s.severity, "observation": s.evidence.get("observation", "")}
                           for s in signals if s.finding_type != "observation" and s.signal_id not in marked
                           and (s.scope == "site" and device == "desktop" and i == 0 or _norm(url) in signal_urls(s))]
            page_issues.sort(key=lambda s: -SEVERITY_RANK[s["severity"]])
            visuals.append({"id": vid, "url": url, "device": device, "image": f"/api/scans/{scan_id}/shots/{vid}.jpg", "width": w, "height": h,
                            "truncated": (br.doc_height > h) if device == "desktop" else False, "markers": markers, "page_issues": page_issues[:12]})
    for s in signals:  # element-level evidence on the signals themselves
        if s.signal_id in elements:
            s.evidence["elements"] = elements[s.signal_id][:4]
    return visuals


def content_brief(ctx: SiteContext) -> dict:
    home = ctx.homepage
    if not home:
        return {}
    nav = []
    for l in home.links:
        t = (l["text"] or "").strip()
        if l["internal"] and 1 < len(t) <= 40 and t not in nav:
            nav.append(t)
    return {"meta_description": home.meta_description, "h1": home.h1s[:3], "h2": [h["text"] for p in ctx.html_pages[:5] for h in p.headings if h["level"] == 2][:14],
            "navigation": nav[:16]}
