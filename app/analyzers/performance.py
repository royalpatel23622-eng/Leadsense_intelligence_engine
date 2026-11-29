"""Performance intelligence.

Honesty rules:
* HTTP timings are approximate, measured from the scanner's network.
* Browser timings come from headless Chromium Navigation Timing and are labelled `browser_measurement`.
* Only a real Lighthouse run (optional) is reported as Lighthouse. Core Web Vitals are never estimated.
"""
from __future__ import annotations

from app.analyzers.context import SiteContext
from app.intelligence.signals import SignalCollector


def analyze(ctx: SiteContext, col: SignalCollector) -> None:
    for p in ctx.html_pages:
        u = p.final_url
        if p.load_ms and p.load_ms > 3000:
            col.add("slow_response", u, f"Fetched in {p.load_ms} ms over HTTP (first byte {p.ttfb_ms} ms); approximate, measured from scanner location",
                    severity="high" if p.load_ms > 6000 else None, measurement="http_fetch_approximate")
        if p.head_blocking_scripts >= 3:
            col.add("render_blocking_scripts", u, f"{p.head_blocking_scripts} scripts in <head> without async/defer")
        no_dims = [i for i in p.images if i.get("src") and not (i.get("width") and i.get("height"))]
        if len(no_dims) >= 3:
            col.add("images_missing_dimensions", u, f"{len(no_dims)} of {len(p.images)} images have no width/height attributes")
        raster = [e for e in p.image_exts if e in ("jpg", "jpeg", "png")]
        if len(raster) >= 5 and not any(e in ("webp", "avif") for e in p.image_exts):
            col.add("legacy_image_formats", u, f"{len(raster)} of {len(p.image_exts)} images are JPEG/PNG and none are WebP/AVIF")
        eager = [i for i in p.images if i.get("loading") != "lazy" and i.get("src")]
        if len(eager) > 8:
            col.add("images_not_lazy_loaded", u, f"{len(eager)} images have no loading=\"lazy\" (first few may legitimately be eager)")
    home = ctx.homepage
    if home and home.ok and home.size_bytes > 5000 and not home.content_encoding and not home.truncated:
        col.add("no_compression", home.final_url, f"HTML ({home.size_bytes/1024:.0f} KB) returned with no Content-Encoding header")
    for url, br in ctx.browser.items():
        if br.error:
            continue
        load = br.nav.get("loadEventEnd")
        if load and load > 4000:
            col.add("slow_browser_load", url, f"Load event at {load:.0f} ms in headless Chromium (no throttling); browser measurement, not Lighthouse",
                    severity="high" if load > 8000 else None, measurement="browser_measurement", load_event_ms=load, fcp_ms=br.fcp_ms)
        if br.request_count > 100:
            col.add("many_requests", url, f"{br.request_count} network requests during page load")
        if br.js_bytes > 1_500_000:
            col.add("heavy_javascript", url, f"{br.js_bytes/1_048_576:.1f} MB of JavaScript transferred", sizes_partial=br.sizes_partial)
        if br.total_transfer_bytes > 4_000_000:
            col.add("heavy_page_weight", url, f"{br.total_transfer_bytes/1_048_576:.1f} MB total transferred", sizes_partial=br.sizes_partial)
    lh = ctx.lighthouse
    if lh and lh.get("performance_score") is not None and lh["performance_score"] < 50:
        col.add("poor_lighthouse_score", ctx.final_url, f"Lighthouse {lh.get('version','')} performance score {lh['performance_score']}/100", measurement="lighthouse")


def summarize(ctx: SiteContext) -> dict:
    """Measurements for the report, each labelled with how it was obtained."""
    pages = [p for p in ctx.html_pages if p.load_ms]
    out: dict = {
        "http_fetch": {
            "source": "http_fetch_approximate",
            "note": "Approximate timings measured from the scanner's network, not user-experienced load times.",
            "pages": [{"url": p.final_url, "fetch_ms": p.load_ms, "first_byte_ms": p.ttfb_ms, "html_kb": round(p.size_bytes / 1024, 1)} for p in pages],
            "average_fetch_ms": round(sum(p.load_ms for p in pages) / len(pages)) if pages else None,
        },
        "browser": [],
        "lighthouse": ctx.lighthouse,
        "lighthouse_note": None if ctx.lighthouse else "Lighthouse was not run (optional; enable ENABLE_LIGHTHOUSE and install the lighthouse CLI).",
        "browser_note": ctx.browser_note,
        "core_web_vitals": "Not measured. Core Web Vitals require Lighthouse or real-user data, and are never estimated.",
    }
    for url, br in ctx.browser.items():
        if br.error:
            out["browser"].append({"url": url, "error": br.error})
            continue
        out["browser"].append({
            "url": url, "source": br.measurement_type, "dom_content_loaded_ms": br.nav.get("domContentLoadedEventEnd"),
            "load_event_ms": br.nav.get("loadEventEnd"), "first_contentful_paint_ms": br.fcp_ms, "requests": br.request_count,
            "transfer_mb": round(br.total_transfer_bytes / 1_048_576, 2), "js_mb": round(br.js_bytes / 1_048_576, 2),
            "css_kb": round(br.css_bytes / 1024), "image_mb": round(br.image_bytes / 1_048_576, 2), "sizes_partial": br.sizes_partial,
            "mobile_horizontal_overflow": br.mobile_overflow, "largest_resources": br.largest_resources[:3],
        })
    return out
