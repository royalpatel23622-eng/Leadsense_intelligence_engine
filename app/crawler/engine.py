"""Crawl orchestration: homepage -> robots/sitemap -> prioritised internal crawl -> link & resource checks -> browser."""
from __future__ import annotations

import secrets
from collections import defaultdict
from urllib.parse import urldefrag, urlsplit, urlunsplit

from app.analyzers.context import SiteContext
from app.config import Settings
from app.crawler.browser import BrowserSession, run_lighthouse
from app.crawler.discovery import RobotsInfo, eligible, load_robots, load_sitemap, rank_candidates
from app.crawler.fetcher import FetchResult, Fetcher
from app.crawler.parser import PageData, classify_page, parse_html, same_site
from app.security import UnsafeURLError, assert_public_url


def canonical_key(url: str) -> str:
    sp = urlsplit(urldefrag(url)[0])
    path = sp.path.rstrip("/") or "/"
    return urlunsplit((sp.scheme, sp.netloc.lower().removeprefix("www."), path, sp.query, ""))


def build_page(res: FetchResult, depth: int, base_host: str, is_home: bool = False) -> PageData:
    page = PageData(
        url=res.url, final_url=res.final_url, status_code=res.status_code, depth=depth,
        page_type=classify_page(res.final_url, is_home), headers=res.headers, redirect_chain=res.redirect_chain,
        load_ms=res.elapsed_ms, ttfb_ms=res.ttfb_ms, size_bytes=res.size_bytes, truncated=res.truncated,
        content_encoding=res.content_encoding, error=res.error,
    )
    if res.error is None and res.is_html and res.text:
        for k, v in parse_html(res.text, res.final_url, base_host, depth=depth).items():
            setattr(page, k, v)
        page.html = res.text
    return page


async def _noop_progress(stage, pct, msg=None):
    return None


class CrawlEngine:
    def __init__(self, settings: Settings, log=None, progress=None):
        self.s = settings
        self.log = log or (lambda level, msg: None)
        self.progress = progress or _noop_progress

    async def run(self, start_url: str) -> SiteContext:
        target = await assert_public_url(start_url, self.s.allow_private_networks)  # raises UnsafeURLError
        ctx = SiteContext(input_url=target.url)
        async with Fetcher(self.s, self.log) as fetcher:
            await self.progress("discovery", 8, "Fetching robots.txt and sitemap")
            origin = f"{target.scheme}://{urlsplit(target.url).netloc}"
            ctx.robots = await load_robots(fetcher, origin)
            if ctx.robots.crawl_delay:
                fetcher.crawl_delay = min(ctx.robots.crawl_delay, 5.0)
                self.log("info", f"robots.txt crawl-delay honoured: {fetcher.crawl_delay}s")
            self.log("info", f"robots.txt: {'found' if ctx.robots.exists else 'not found'} (status {ctx.robots.status_code})")

            if self.s.respect_robots and not ctx.robots.allowed(self.s.user_agent, target.url):
                ctx.blocked_by_robots = True
                ctx.final_url = target.url
                self.log("warning", "robots.txt disallows crawling the start URL; scan stopped (robots.txt is respected)")
                return ctx

            await self.progress("crawling", 12, "Fetching homepage")
            home_res = await fetcher.fetch(target.url)
            ctx.final_url = home_res.final_url
            ctx.tls_valid = home_res.tls_valid
            ctx.https_in_use = urlsplit(home_res.final_url).scheme == "https"
            if home_res.error and home_res.status_code is None:
                ctx.unreachable, ctx.fetch_error = True, f"{home_res.error_type}: {home_res.error}"
                self.log("error", f"Homepage unreachable: {home_res.error}")
                return ctx
            base_host = urlsplit(home_res.final_url).hostname or ""
            ctx.homepage_headers = home_res.headers
            ctx.homepage_cookies = home_res.set_cookies
            home = build_page(home_res, 0, base_host, is_home=True)
            ctx.pages.append(home)
            self.log("info", f"Homepage {home.final_url} -> HTTP {home.status_code} in {home.load_ms} ms")

            if target.scheme == "https" or ctx.https_in_use:
                http_probe = await fetcher.fetch("http://" + urlsplit(home_res.final_url).netloc + "/", read_body=False)
                if http_probe.error is None:
                    ctx.http_redirects_to_https = urlsplit(http_probe.final_url).scheme == "https"

            ctx.sitemap = await load_sitemap(fetcher, f"{urlsplit(home_res.final_url).scheme}://{urlsplit(home_res.final_url).netloc}", ctx.robots, base_host)
            self.log("info", f"sitemap.xml: {'found, %d URLs' % len(ctx.sitemap.urls) if ctx.sitemap.exists else 'not found'}")

            await self._crawl(fetcher, ctx, home, base_host)
            await self.progress("probes", 52, "Probing 404 handling and hostname variants")
            await self._probes(fetcher, ctx, home)
            await self.progress("links", 55, "Checking internal links")
            await self._check_links(fetcher, ctx, base_host)
            await self.progress("resources", 62, "Measuring page resources")
            await self._check_resources(fetcher, ctx, home, base_host)

        await self._browser_phase(ctx)
        return ctx

    async def _crawl(self, fetcher: Fetcher, ctx: SiteContext, home: PageData, base_host: str) -> None:
        visited = {canonical_key(home.final_url), canonical_key(home.url)}
        frontier: dict[str, int] = {}
        def add(url: str, depth: int):
            key = canonical_key(url)
            if key in visited or depth > self.s.max_depth or not eligible(url):
                return
            if not same_site(urlsplit(url).hostname or "", base_host):
                return
            frontier[url] = min(depth, frontier.get(url, depth))
        if ctx.sitemap and ctx.sitemap.urls:
            for u in ctx.sitemap.urls:
                add(u, 1)
        for l in home.links:
            if l["internal"]:
                add(l["href"], 1)
        crawled = 1
        while frontier and crawled < self.s.max_pages:
            ranked = rank_candidates(list(frontier.items()))
            url, depth = ranked[0]
            frontier.pop(url, None)
            key = canonical_key(url)
            if key in visited:
                continue
            visited.add(key)
            if self.s.respect_robots and not ctx.robots.allowed(self.s.user_agent, url):
                ctx.skipped_by_robots.append(url)
                self.log("info", f"Skipped (robots.txt): {url}")
                continue
            pct = 12 + int(40 * crawled / self.s.max_pages)
            await self.progress("crawling", pct, f"Scanning {url}")
            res = await fetcher.fetch(url)
            if res.error is None and not same_site(urlsplit(res.final_url).hostname or "", base_host):
                self.log("info", f"Skipped (redirected off-site): {url}")
                continue
            if res.error is None and res.status_code and res.status_code < 400 and not res.is_html:
                self.log("info", f"Skipped (non-HTML {res.content_type}): {url}")
                continue
            page = build_page(res, depth, base_host)
            ctx.pages.append(page)
            crawled += 1
            visited.add(canonical_key(res.final_url))
            self.log("info" if page.ok else "warning", f"[{crawled}/{self.s.max_pages}] {url} -> {page.status_code or page.error} ({page.load_ms} ms)")
            if page.ok:
                for l in page.links:
                    if l["internal"]:
                        add(l["href"], depth + 1)
        ctx.discovered_not_crawled = len(frontier)


    async def _probes(self, fetcher: Fetcher, ctx: SiteContext, home: PageData) -> None:
        """Three tiny extra requests: unknown-URL behaviour, www/non-www duplicate, favicon.ico."""
        sp = urlsplit(home.final_url)
        origin = f"{sp.scheme}://{sp.netloc}"
        base_host = sp.hostname or ""
        path = f"/ws-probe-{secrets.token_hex(4)}"
        if not self.s.respect_robots or ctx.robots.allowed(self.s.user_agent, origin + path):
            res = await fetcher.fetch(origin + path)
            if res.error is None and res.status_code:
                nav = 0
                if res.is_html and res.text:
                    nav = sum(1 for l in parse_html(res.text, res.final_url, base_host)["links"] if l["internal"])
                ctx.not_found_probe = {"url": origin + path, "status": res.status_code, "html": res.is_html, "internal_links": nav, "words": len(res.text.split())}
        import ipaddress
        try:
            ipaddress.ip_address(base_host)
            is_ip = True
        except ValueError:
            is_ip = base_host == "localhost"
        if not is_ip:
            variant = base_host[4:] if base_host.startswith("www.") else "www." + base_host
            vurl = f"{sp.scheme}://{variant}" + (f":{sp.port}" if sp.port else "") + "/"
            vres = await fetcher.fetch(vurl, read_body=False)
            ctx.host_variant_probe = {"url": vurl, "status": vres.status_code, "final_url": vres.final_url, "error": vres.error,
                                      "stays_on_variant": bool(vres.status_code and vres.status_code < 400 and (urlsplit(vres.final_url).hostname or "") == variant)}
        if not home.has_favicon:
            fres = await fetcher.fetch(origin + "/favicon.ico", read_body=False)
            ctx.favicon_status = {"status": fres.status_code, "content_type": fres.content_type}

    def _broken_urls(self, ctx: SiteContext) -> set:
        bad = {c["url"] for c in ctx.link_checks if (c["status"] or 0) >= 400 and c["status"] not in (401, 403, 429, 999)}
        bad |= {p.url for p in ctx.pages if (p.status_code or 0) >= 400 and p.status_code not in (401, 403, 429, 999)}
        bad |= {p.final_url for p in ctx.pages if (p.status_code or 0) >= 400 and p.status_code not in (401, 403, 429, 999)}
        return bad | {u.rstrip("/") for u in bad}

    async def _check_links(self, fetcher: Fetcher, ctx: SiteContext, base_host: str) -> None:
        crawled = {canonical_key(p.final_url) for p in ctx.pages} | {canonical_key(p.url) for p in ctx.pages}
        sources: dict[str, set[str]] = defaultdict(set)
        for p in ctx.html_pages:
            for l in p.links:
                if l["internal"] and eligible(l["href"]):
                    sources[l["href"]].add(p.final_url)
        pending = [(u, s) for u, s in sources.items() if canonical_key(u) not in crawled]
        pending.sort(key=lambda x: -len(x[1]))
        for url, srcs in pending[: self.s.max_link_checks]:
            if self.s.respect_robots and ctx.robots and not ctx.robots.allowed(self.s.user_agent, url):
                continue
            res = await fetcher.fetch(url, read_body=False)
            ctx.link_checks.append({"url": url, "status": res.status_code, "error": res.error, "sources": sorted(srcs)[:5]})

    async def _check_resources(self, fetcher: Fetcher, ctx: SiteContext, home: PageData, base_host: str) -> None:
        cands = [(u, "script") for u in home.scripts] + [(u, "stylesheet") for u in home.stylesheets] + [(i["src"], "image") for i in home.images if i.get("src")]
        seen, n = set(), 0
        for url, kind in cands:
            if n >= 20 or url in seen or not url.startswith(("http://", "https://")):
                continue
            seen.add(url)
            if not same_site(urlsplit(url).hostname or "", base_host):
                continue
            if self.s.respect_robots and ctx.robots and not ctx.robots.allowed(self.s.user_agent, url):
                continue
            res = await fetcher.fetch(url, read_body=False)
            n += 1
            ctx.resource_checks.append({"url": url, "kind": kind, "status": res.status_code,
                                        "size_bytes": res.size_bytes or None, "encoding": res.content_encoding})

    async def _browser_phase(self, ctx: SiteContext) -> None:
        home = ctx.homepage
        if not self.s.use_browser or home is None or not home.ok:
            ctx.browser_note = "Browser analysis disabled" if not self.s.use_browser else "No page available for browser analysis"
            return
        await self.progress("browser", 68, "Running browser analysis")
        async with BrowserSession(self.s, self.log) as session:
            if not session.available:
                ctx.browser_note = f"Browser analysis unavailable: {session.unavailable_reason}"
                self.log("warning", ctx.browser_note)
                return
            targets = [home]
            broken = self._broken_urls(ctx)
            for p in ctx.html_pages:
                thin_js = p.word_count < 60 and len(p.scripts) >= 3
                if p is not home and (thin_js or p.page_type in ("contact", "services")) and len(targets) < 3:
                    targets.append(p)
            for p in targets:
                br = await session.analyze(p.final_url, mobile_check=(p is home), broken_urls=broken, screenshots=True)
                ctx.browser[p.final_url] = br
                if br.error:
                    self.log("warning", f"Browser analysis failed for {p.final_url}: {br.error}")
                    continue
                self.log("info", f"Browser: {p.final_url} loadEventEnd={br.nav.get('loadEventEnd')} ms, {br.request_count} requests")
                if p.word_count < 60 and br.rendered_html:  # JS-rendered content: re-parse the rendered DOM
                    rendered = parse_html(br.rendered_html, p.final_url, urlsplit(p.final_url).hostname or "")
                    if rendered["word_count"] > p.word_count:
                        for k, v in rendered.items():
                            setattr(p, k, v)
                        p.html, p.rendered_with_browser = br.rendered_html, True
                        self.log("info", f"JS-rendered content detected on {p.final_url}; analysed rendered DOM")
        if self.s.enable_lighthouse:
            ctx.lighthouse = await run_lighthouse(home.final_url)
            self.log("info", "Lighthouse completed" if ctx.lighthouse else "Lighthouse not available or failed")
