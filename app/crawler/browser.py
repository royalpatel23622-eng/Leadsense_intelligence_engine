"""Optional Playwright-based analysis (rendered HTML, navigation timing, mobile overflow) + optional Lighthouse.

All browser traffic (navigations, redirects and sub-resources) is routed through the SSRF guard.
Everything here degrades gracefully: if Playwright or Chromium is missing, `available` is False and
the rest of the scan continues using plain HTTP analysis.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.config import Settings
from app.security import UnsafeURLError, assert_public_url

try:  # pragma: no cover - import guard
    from playwright.async_api import async_playwright
    PLAYWRIGHT_IMPORTED = True
except Exception:  # pragma: no cover
    PLAYWRIGHT_IMPORTED = False

PERF_JS = """() => {
  const nav = performance.getEntriesByType('navigation')[0];
  const res = performance.getEntriesByType('resource').map(r => ({
    name: r.name, type: r.initiatorType, transfer: r.transferSize || 0,
    encoded: r.encodedBodySize || 0, decoded: r.decodedBodySize || 0, duration: r.duration }));
  const paint = performance.getEntriesByType('paint').map(p => ({name: p.name, start: p.startTime}));
  return {nav: nav ? nav.toJSON() : null, res, paint};
}"""


@dataclass
class BrowserResult:
    url: str
    available: bool = True
    error: str | None = None
    final_url: str | None = None
    rendered_html: str = ""
    nav: dict = field(default_factory=dict)  # real browser Navigation Timing values (ms)
    fcp_ms: float | None = None
    request_count: int = 0
    total_transfer_bytes: int = 0
    js_bytes: int = 0
    css_bytes: int = 0
    image_bytes: int = 0
    largest_resources: list = field(default_factory=list)
    sizes_partial: bool = False
    mobile_overflow: bool | None = None
    mobile_scroll_width: int | None = None
    mobile_viewport_width: int = 390
    console_errors: int = 0
    blocked_requests: list = field(default_factory=list)
    measurement_type: str = "browser_measurement"  # clearly NOT lighthouse


def browser_support() -> tuple[bool, str]:
    if not PLAYWRIGHT_IMPORTED:
        return False, "playwright package not installed (pip install playwright && playwright install chromium)"
    return True, "ok"


class BrowserSession:
    def __init__(self, settings: Settings, log=None):
        self.s = settings
        self.log = log or (lambda level, msg: None)
        self._pw = None
        self._browser = None
        self.unavailable_reason: str | None = None
        self._host_ok: dict[str, bool] = {}

    async def __aenter__(self):
        ok, reason = browser_support()
        if not ok:
            self.unavailable_reason = reason
            return self
        try:
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        except Exception as exc:  # browser binary missing, etc.
            self.unavailable_reason = f"Chromium could not start: {str(exc).splitlines()[0][:160]} (run: playwright install chromium)"
            await self._cleanup()
        return self

    async def __aexit__(self, *exc):
        await self._cleanup()

    async def _cleanup(self):
        try:
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
        except Exception:
            pass
        self._browser = self._pw = None

    @property
    def available(self) -> bool:
        return self._browser is not None

    async def _guard(self, route, blocked: list):
        url = route.request.url
        scheme = urlsplit(url).scheme.lower()
        if scheme in ("data", "blob", "about"):
            return await route.continue_()
        if scheme not in ("http", "https"):
            blocked.append(url[:120])
            return await route.abort()
        host = (urlsplit(url).hostname or "").lower()
        ok = self._host_ok.get(host)
        if ok is None:
            try:
                await assert_public_url(url, self.s.allow_private_networks)
                ok = True
            except UnsafeURLError:
                ok = False
            self._host_ok[host] = ok
        if not ok:
            blocked.append(url[:120])
            return await route.abort()
        return await route.continue_()

    async def _new_context(self, blocked: list, mobile: bool = False):
        kw = dict(user_agent=self.s.user_agent, service_workers="block", ignore_https_errors=True)
        if mobile:
            kw.update(viewport={"width": 390, "height": 844}, is_mobile=True, device_scale_factor=2, has_touch=True)
        else:
            kw.update(viewport={"width": 1366, "height": 768})
        ctx = await self._browser.new_context(**kw)
        await ctx.route("**/*", lambda route: self._guard(route, blocked))
        return ctx

    async def analyze(self, url: str, mobile_check: bool = True) -> BrowserResult:
        res = BrowserResult(url=url)
        if not self.available:
            res.available, res.error = False, self.unavailable_reason or "browser unavailable"
            return res
        timeout_ms = int(self.s.browser_timeout_seconds * 1000)
        ctx = None
        try:
            await assert_public_url(url, self.s.allow_private_networks)
            ctx = await self._new_context(res.blocked_requests)
            page = await ctx.new_page()
            page.on("console", lambda m: setattr(res, "console_errors", res.console_errors + (1 if m.type == "error" else 0)))
            await page.goto(url, wait_until="load", timeout=timeout_ms)
            await page.wait_for_timeout(700)
            res.final_url = page.url
            res.rendered_html = await page.content()
            perf = await page.evaluate(PERF_JS)
            self._fill_perf(res, perf)
        except Exception as exc:
            res.error = f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
        finally:
            if ctx:
                await ctx.close()
        if mobile_check and res.error is None:
            mctx = None
            try:
                mctx = await self._new_context([], mobile=True)
                mpage = await mctx.new_page()
                await mpage.goto(res.final_url or url, wait_until="load", timeout=timeout_ms)
                await mpage.wait_for_timeout(400)
                dims = await mpage.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
                res.mobile_scroll_width = int(dims["sw"])
                res.mobile_overflow = dims["sw"] > dims["iw"] + 2
            except Exception as exc:
                self.log("warning", f"Mobile check failed for {url}: {str(exc).splitlines()[0][:120]}")
            finally:
                if mctx:
                    await mctx.close()
        return res

    @staticmethod
    def _fill_perf(res: BrowserResult, perf: dict) -> None:
        nav = perf.get("nav") or {}
        res.nav = {k: round(float(nav[k]), 1) for k in ("domContentLoadedEventEnd", "loadEventEnd", "responseStart", "domInteractive", "duration") if isinstance(nav.get(k), (int, float))}
        for p in perf.get("paint", []):
            if p.get("name") == "first-contentful-paint":
                res.fcp_ms = round(p["start"], 1)
        resources = perf.get("res", [])
        res.request_count = len(resources) + 1
        zeros = 0
        sized = []
        for r in resources:
            size = r["transfer"] or r["encoded"]
            if not size:
                zeros += 1
            sized.append((size, r))
            res.total_transfer_bytes += size
            path = urlsplit(r["name"]).path.lower()
            if r["type"] == "script" or path.endswith(".js"):
                res.js_bytes += size
            elif r["type"] in ("css", "link") and path.endswith(".css"):
                res.css_bytes += size
            elif r["type"] == "img" or path.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif")):
                res.image_bytes += size
        res.sizes_partial = zeros > max(3, len(resources) * 0.3)
        sized.sort(key=lambda x: -x[0])
        res.largest_resources = [{"url": r["name"][:200], "type": r["type"], "bytes": s} for s, r in sized[:5] if s]


async def run_lighthouse(url: str, timeout: int = 150) -> dict | None:
    """Optional: run Lighthouse CLI if installed. Returns real Lighthouse numbers, or None."""
    exe = shutil.which("lighthouse")
    if not exe:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, url, "--output=json", "--quiet", "--only-categories=performance",
            "--chrome-flags=--headless --no-sandbox", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        data = json.loads(out.decode("utf-8", errors="ignore"))
        audits = data.get("audits", {})
        def val(k):
            a = audits.get(k, {})
            return a.get("numericValue")
        score = (data.get("categories", {}).get("performance", {}) or {}).get("score")
        return {
            "source": "lighthouse", "version": data.get("lighthouseVersion"),
            "performance_score": None if score is None else round(score * 100),
            "fcp_ms": val("first-contentful-paint"), "lcp_ms": val("largest-contentful-paint"),
            "tbt_ms": val("total-blocking-time"), "cls": val("cumulative-layout-shift"), "speed_index_ms": val("speed-index"),
        }
    except Exception:
        return None
