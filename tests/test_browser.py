import asyncio

import pytest

from app.crawler.browser import BrowserResult, BrowserSession, browser_support


class FakeReq:
    def __init__(self, url): self.url = url


class FakeRoute:
    def __init__(self, url):
        self.request, self.result = FakeReq(url), None

    async def continue_(self): self.result = "continue"
    async def abort(self): self.result = "abort"


async def guard(settings, url, blocked=None):
    s = BrowserSession(settings)
    route = FakeRoute(url)
    await s._guard(route, blocked if blocked is not None else [])
    return route.result


@pytest.mark.parametrize("url", ["http://127.0.0.1/admin", "http://localhost:8080/", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/",
                                 "http://[::1]/", "file:///etc/passwd", "ftp://x.com/f", "chrome://settings", "http://2130706433/"])
async def test_browser_guard_blocks_internal_and_non_http(make_settings, url):
    blocked = []
    assert await guard(make_settings(allow_private_networks=False), url, blocked) == "abort" and blocked


async def test_browser_guard_allows_public_ip_and_data_urls(make_settings):
    s = make_settings(allow_private_networks=False)
    assert await guard(s, "http://93.184.216.34/app.js") == "continue"
    assert await guard(s, "data:image/png;base64,AAAA") == "continue"


async def test_browser_guard_caches_host_decisions(make_settings):
    s = BrowserSession(make_settings(allow_private_networks=False))
    for _ in range(3):
        await s._guard(FakeRoute("http://127.0.0.1/x"), [])
    assert s._host_ok == {"127.0.0.1": False}


async def test_unavailable_browser_degrades_gracefully(make_settings, monkeypatch):
    from app.crawler import browser
    monkeypatch.setattr(browser, "PLAYWRIGHT_IMPORTED", False)
    async with BrowserSession(make_settings()) as b:
        assert not b.available
        res = await b.analyze("http://x.com/")
    assert isinstance(res, BrowserResult) and not res.available and res.error


def _launchable():
    async def probe():
        async with BrowserSession(__import__("app.config", fromlist=["Settings"]).Settings(allow_private_networks=True)) as b:
            return b.available
    try:
        return asyncio.run(probe())
    except Exception:
        return False


@pytest.mark.skipif(not browser_support()[0] or not _launchable(), reason="Chromium not installed (run: playwright install chromium)")
async def test_real_browser_renders_javascript_and_measures(servers, make_settings):
    from app.crawler.engine import CrawlEngine
    ctx = await CrawlEngine(make_settings(use_browser=True)).run(servers["jsapp"].base)
    home = ctx.homepage
    assert home.rendered_with_browser and "Rendered by JS" in " ".join(home.h1s)
    br = next(iter(ctx.browser.values()))
    assert br.nav.get("loadEventEnd") and br.mobile_overflow is not None and br.measurement_type == "browser_measurement"
