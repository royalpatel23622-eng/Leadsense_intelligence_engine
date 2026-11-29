import httpx
import pytest

from app.crawler import fetcher as fetcher_mod
from app.crawler.discovery import RobotsInfo, load_robots, load_sitemap, priority_score
from app.crawler.engine import CrawlEngine
from app.crawler.fetcher import Fetcher
from app.crawler.parser import classify_page, parse_html
from app.security import UnsafeURLError, ValidatedTarget


async def crawl(settings, url):
    return await CrawlEngine(settings).run(url)


async def test_fetcher_reads_page_and_headers(servers, make_settings):
    async with Fetcher(make_settings()) as f:
        r = await f.fetch(servers["healthy"].base)
    assert r.ok and r.status_code == 200 and "Acme Plumbing" in r.text and r.is_html and r.ttfb_ms is not None


async def test_fetcher_follows_redirect_chain_and_records_it(servers, make_settings):
    async with Fetcher(make_settings()) as f:
        r = await f.fetch(servers["redirects"].base)
    assert r.ok and r.final_url.endswith("/final") and len(r.redirect_chain) == 4


async def test_fetcher_redirect_limit(servers, make_settings):
    async with Fetcher(make_settings(max_redirects=2)) as f:
        r = await f.fetch(servers["redirects"].base)
    assert r.error_type == "too_many_redirects"


async def test_fetcher_truncates_large_response(servers, make_settings):
    async with Fetcher(make_settings(max_response_bytes=50_000)) as f:
        r = await f.fetch(servers["huge"].base)
    assert r.truncated and r.size_bytes == 50_000


async def test_fetcher_timeout_reports_error_not_exception(servers, make_settings):
    async with Fetcher(make_settings(request_timeout_seconds=1.0)) as f:
        r = await f.fetch(servers["slow"].base)
    assert r.error_type == "timeout" and r.status_code is None


async def test_fetcher_unreachable_port(make_settings):
    async with Fetcher(make_settings()) as f:
        r = await f.fetch("http://127.0.0.1:1/")
    assert r.error_type in ("connect", "timeout") and not r.ok


async def test_redirect_to_internal_address_is_blocked(servers, make_settings, monkeypatch):
    """Every hop is re-validated: a redirect from an allowed host to a private one must be refused."""
    allowed_port = servers["redirects"].port

    async def fake_assert(url, allow_private=False):
        from urllib.parse import urlsplit
        sp = urlsplit(url)
        if sp.port != allowed_port:
            raise UnsafeURLError("blocked by test policy")
        return ValidatedTarget(url=url, scheme="http", host="127.0.0.1", port=sp.port, ips=("127.0.0.1",))
    monkeypatch.setattr(fetcher_mod, "assert_public_url", fake_assert)
    servers["redirects"].routes["/"] = (302, {"Location": "http://169.254.169.254/latest/meta-data/"}, "")
    async with Fetcher(make_settings()) as f:
        r = await f.fetch(servers["redirects"].base)
    servers["redirects"].routes["/"] = (302, {"Location": "/a"}, "")
    assert r.error_type == "unsafe" and r.status_code == 302


async def test_robots_blocking_is_respected(servers, make_settings):
    ctx = await crawl(make_settings(), servers["blocked"].base)
    assert ctx.blocked_by_robots and not ctx.pages
    assert "/" not in [h for h in servers["blocked"].hits if h != "/robots.txt"]  # homepage never fetched


async def test_robots_can_be_disabled_by_config(servers, make_settings):
    ctx = await crawl(make_settings(respect_robots=False), servers["blocked"].base)
    assert not ctx.blocked_by_robots and len(ctx.pages) == 1


async def test_crawl_discovers_pages_via_sitemap_and_links(servers, make_settings):
    ctx = await crawl(make_settings(), servers["healthy"].base)
    urls = {p.final_url.rstrip("/").split("/")[-1] for p in ctx.pages}
    assert {"services", "contact"} <= urls and ctx.sitemap.exists and len(ctx.sitemap.urls) == 3


async def test_crawl_respects_page_limit(servers, make_settings):
    ctx = await crawl(make_settings(max_pages=2), servers["realestate"].base)
    assert len(ctx.pages) == 2 and ctx.discovered_not_crawled > 0


async def test_crawl_finds_broken_links_and_http_errors(servers, make_settings):
    ctx = await crawl(make_settings(max_pages=3), servers["realestate"].base)
    assert any(c["status"] == 404 for c in ctx.link_checks) or any(p.status_code == 404 for p in ctx.pages)


async def test_unreachable_site_flagged(make_settings):
    ctx = await crawl(make_settings(), "http://127.0.0.1:1/")
    assert ctx.unreachable and ctx.fetch_error


async def test_crawl_rejects_unsafe_start_url(make_settings):
    with pytest.raises(UnsafeURLError):
        await crawl(make_settings(allow_private_networks=False), "http://127.0.0.1/")


async def test_single_page_site_without_sitemap(servers, make_settings):
    ctx = await crawl(make_settings(), servers["minimal"].base)
    assert len(ctx.pages) == 1 and not ctx.sitemap.exists and not ctx.robots.exists


async def test_robots_parsing_and_sitemap_directive(servers, make_settings):
    async with Fetcher(make_settings()) as f:
        robots = await load_robots(f, servers["healthy"].base)
        sm = await load_sitemap(f, servers["healthy"].base, robots, "127.0.0.1")
    assert robots.exists and robots.has_sitemap_directive and not robots.disallow_all and sm.exists


def test_priority_prefers_contact_services_over_blog():
    assert priority_score("https://x.com/contact", 1) > priority_score("https://x.com/blog/post-1", 1)
    assert priority_score("https://x.com/", 0) == 100
    assert priority_score("https://x.com/privacy-policy", 1) < priority_score("https://x.com/services", 1)


def test_classify_page():
    assert classify_page("https://x.com/contact-us") == "contact" and classify_page("https://x.com/our-services") == "services"
    assert classify_page("https://x.com/", True) == "home"


def test_parser_extracts_core_fields():
    html = ('<html lang="en"><head><title> T </title><meta name="description" content="D"><meta name="viewport" content="w">'
            '<link rel="canonical" href="https://x.com/"></head><body><h1>A</h1><h2>B</h2><nav><a href="/a">a</a></nav>'
            '<img src="/i.png"><img src="/j.png" alt="ok"><form><input type="email" name="e"><button>Go</button></form>'
            '<a href="tel:123">t</a><a href="https://other.com/">o</a></body></html>')
    d = parse_html(html, "https://x.com/", "x.com")
    assert d["title"] == "T" and d["meta_description"] == "D" and d["viewport"] and d["canonical"] and d["lang"] == "en"
    assert d["h1s"] == ["A"] and len(d["images"]) == 2 and d["images"][0]["alt"] is None and d["images"][1]["alt"] == "ok"
    assert d["forms"][0]["has_email"] and d["forms"][0]["has_submit"] and d["tel_links"] == ["123"]
    assert [l["internal"] for l in d["links"]] == [True, False] and d["has_nav"]


def test_parser_survives_garbage_html():
    d = parse_html("<<<not html>>> <div><p>unclosed", "https://x.com/", "x.com")
    assert d["title"] is None and isinstance(d["word_count"], int)
    assert parse_html("", "https://x.com/", "x.com")["word_count"] == 0
