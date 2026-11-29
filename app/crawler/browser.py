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

MAX_SHOT_HEIGHT = 4500
MAX_MOBILE_SHOT_HEIGHT = 3600

PERF_JS = """() => {
  const nav = performance.getEntriesByType('navigation')[0];
  const res = performance.getEntriesByType('resource').map(r => ({
    name: r.name, type: r.initiatorType, transfer: r.transferSize || 0,
    encoded: r.encodedBodySize || 0, decoded: r.decodedBodySize || 0, duration: r.duration }));
  const paint = performance.getEntriesByType('paint').map(p => ({name: p.name, start: p.startTime}));
  return {nav: nav ? nav.toJSON() : null, res, paint};
}"""

MARKERS_JS = """(args) => {
  const broken = new Set(args.broken || []);
  const https = location.protocol === 'https:';
  const sx = window.scrollX, sy = window.scrollY, out = [];
  const rect = el => { const r = el.getBoundingClientRect(); return {x: Math.round(r.left + sx), y: Math.round(r.top + sy), w: Math.round(r.width), h: Math.round(r.height)}; };
  const visible = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width >= 6 && r.height >= 6 && cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0'; };
  const snip = el => (el.outerHTML || '').replace(/\\s+/g, ' ').slice(0, 150);
  const count = t => out.filter(o => o.type === t).length;
  const add = (type, el, label) => { if (count(type) >= 8 || out.length >= 40 || !visible(el)) return; out.push(Object.assign({type, label, snippet: snip(el)}, rect(el))); };
  const name = el => (el.innerText || el.textContent || '').trim() || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.getAttribute('title')
    || (el.querySelector('img[alt]:not([alt=""])') ? 'img' : '') || (el.querySelector('svg title') ? 'svg' : '') || el.getAttribute('value') || '';
  document.querySelectorAll('img:not([alt])').forEach(el => { if (el.getAttribute('role') !== 'presentation' && el.getAttribute('aria-hidden') !== 'true') add('images_missing_alt', el, 'Image has no alt attribute'); });
  document.querySelectorAll('img').forEach(el => { if ((!el.getAttribute('width') || !el.getAttribute('height')) && el.getBoundingClientRect().width >= 40) add('images_missing_dimensions', el, 'Image has no width/height attributes'); });
  document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=image]):not([type=reset]):not([type=search]), textarea, select').forEach(el => {
    const labelled = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')) || el.closest('label');
    if (!labelled) add('form_missing_labels', el, 'Form field has no label'); });
  document.querySelectorAll('form').forEach(f => {
    const fields = f.querySelectorAll('input:not([type=hidden]), textarea, select').length;
    if (fields && !f.querySelector('button:not([type=button]):not([type=reset]), input[type=submit], input[type=image]')) add('form_without_submit', f, 'Form has no submit button');
    if (https && (f.getAttribute('action') || '').toLowerCase().startsWith('http://')) add('insecure_form_action', f, 'Form posts to an insecure http:// address'); });
  const h1s = document.querySelectorAll('h1'); if (h1s.length > 1) h1s.forEach(h => add('multiple_h1', h, 'One of ' + h1s.length + ' H1 headings'));
  let prev = 0; let skipped = false;
  document.querySelectorAll('h1,h2,h3,h4,h5,h6').forEach(h => { const l = +h.tagName[1]; if (!skipped && prev && l - prev > 1) { add('heading_hierarchy_skips', h, 'Heading jumps from H' + prev + ' to H' + l); skipped = true; } prev = l; });
  document.querySelectorAll('a[href], button').forEach(el => { if (!name(el)) add('empty_link_text', el, 'Link or button has no accessible name'); });
  const generic = new Set(['click here', 'here', 'submit', 'read more', 'learn more', 'more', 'go', 'send', 'continue']);
  document.querySelectorAll('a, button').forEach(el => { const t = (el.innerText || '').trim().toLowerCase();
    if (generic.has(t) && (el.tagName === 'BUTTON' || /btn|button|cta/i.test(el.className))) add('weak_cta_wording', el, 'Generic call-to-action wording: ' + t); });
  if (broken.size) document.querySelectorAll('a[href]').forEach(a => { try { const u = new URL(a.href); u.hash = ''; if (broken.has(u.href) || broken.has(u.href.replace(/\\/$/, ''))) add('broken_internal_link', a, 'Link points to a broken page'); } catch (e) {} });
  if (https) document.querySelectorAll('[src^="http://"]').forEach(el => add('mixed_content', el, 'Insecure http:// resource on an https page'));
  const ctaRe = /\\b(contact|book|get started|quote|call|enquir|inquir|buy|shop|order|sign up|schedule|request|demo|apply|register|appointment)\\b/i;
  const ctas = [];
  document.querySelectorAll('a, button').forEach(el => { const t = (el.innerText || '').trim(); if (t && t.length <= 40 && ctaRe.test(t) && visible(el)) ctas.push({text: t, top: Math.round(el.getBoundingClientRect().top + sy)}); });
  return {markers: out, docHeight: document.documentElement.scrollHeight, ctas: ctas.slice(0, 25)};
}"""

MOBILE_JS = """() => {
  const iw = window.innerWidth, sx = window.scrollX, sy = window.scrollY;
  const rect = el => { const r = el.getBoundingClientRect(); return {x: Math.round(r.left + sx), y: Math.round(r.top + sy), w: Math.round(r.width), h: Math.round(r.height)}; };
  const snip = el => (el.outerHTML || '').replace(/\\s+/g, ' ').slice(0, 150);
  const over = [], small = [];
  document.querySelectorAll('body *').forEach(el => {
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return;
    const cs = getComputedStyle(el); if (cs.display === 'none' || cs.visibility === 'hidden' || cs.position === 'fixed') return;
    if (r.right > iw + 2) { const p = el.parentElement; const pr = p ? p.getBoundingClientRect() : null;
      if (!pr || pr.right <= iw + 2) over.push({amount: Math.round(r.right - iw), el}); }
    if (el.matches('a[href], button, select, input[type=submit], input[type=button], input[type=checkbox], input[type=radio]')) {
      if (r.width < 24 || r.height < 24) { const inline = cs.display === 'inline' && el.parentElement && (el.parentElement.innerText || '').length > (el.innerText || '').length + 20;
        if (!inline) small.push(el); } } });
  over.sort((a, b) => b.amount - a.amount);
  const markers = over.slice(0, 5).map(o => Object.assign({type: 'mobile_horizontal_overflow', label: 'Extends ' + o.amount + 'px past the screen edge', snippet: snip(o.el)}, rect(o.el)));
  small.slice(0, 8).forEach(el => markers.push(Object.assign({type: 'small_tap_targets', label: 'Tap target is ' + Math.round(el.getBoundingClientRect().width) + 'x' + Math.round(el.getBoundingClientRect().height) + 'px (minimum 24x24)', snippet: snip(el)}, rect(el))));
  return {markers, small_total: small.length, docHeight: document.documentElement.scrollHeight, scrollWidth: document.documentElement.scrollWidth};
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
    screenshot: bytes | None = None
    shot_w: int = 0
    shot_h: int = 0
    markers: list = field(default_factory=list)
    cta_tops: list = field(default_factory=list)
    doc_height: int = 0
    mobile_screenshot: bytes | None = None
    mobile_shot_w: int = 0
    mobile_shot_h: int = 0
    mobile_markers: list = field(default_factory=list)
    small_tap_targets: int = 0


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

    async def analyze(self, url: str, mobile_check: bool = True, broken_urls: set | None = None, screenshots: bool = True) -> BrowserResult:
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
            try:
                facts = await page.evaluate(MARKERS_JS, {"broken": sorted(broken_urls or [])})
                res.markers, res.cta_tops, res.doc_height = facts["markers"], facts["ctas"], facts["docHeight"]
                if screenshots and res.doc_height:
                    h = min(res.doc_height, MAX_SHOT_HEIGHT)
                    res.screenshot = await page.screenshot(type="jpeg", quality=58, full_page=True, scale="css", clip={"x": 0, "y": 0, "width": 1366, "height": h})
                    res.shot_w, res.shot_h = 1366, h
                    res.markers = [m for m in res.markers if m["y"] < h]
            except Exception as exc:  # layout facts / screenshot are best-effort
                self.log("warning", f"Visual capture failed for {url}: {str(exc).splitlines()[0][:120]}")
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
                m = await mpage.evaluate(MOBILE_JS)
                res.mobile_scroll_width = int(m["scrollWidth"])
                res.mobile_overflow = m["scrollWidth"] > 390 + 2
                res.small_tap_targets = int(m["small_total"])
                res.mobile_markers = m["markers"]
                if screenshots and m["docHeight"]:
                    h = min(int(m["docHeight"]), MAX_MOBILE_SHOT_HEIGHT)
                    w = max(390, min(int(m["scrollWidth"]), 900))
                    res.mobile_screenshot = await mpage.screenshot(type="jpeg", quality=58, full_page=True, scale="css", clip={"x": 0, "y": 0, "width": w, "height": h})
                    res.mobile_shot_w, res.mobile_shot_h = w, h
                    res.mobile_markers = [mk for mk in res.mobile_markers if mk["y"] < h and mk["x"] < w]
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
