import pytest

from app.analyzers.context import SiteContext
from app.analyzers import technology
from app.crawler.engine import CrawlEngine, build_page
from app.crawler.fetcher import FetchResult
from app.intelligence.pipeline import run_signal_detection
from app.intelligence.signals import CATALOG, SignalCollector


async def signals_for(settings, url):
    ctx = await CrawlEngine(settings).run(url)
    sigs = run_signal_detection(ctx)
    return ctx, {s.signal_type: s for s in sigs}


def page(html, url="https://example.com/", status=200, home=True, headers=None):
    res = FetchResult(url=url, final_url=url, status_code=status, headers=headers or {}, content_type="text/html", text=html, size_bytes=len(html), elapsed_ms=100)
    return build_page(res, 0, "example.com", is_home=home)


def ctx_with(*pages, **kw):
    c = SiteContext(input_url="https://example.com/", final_url="https://example.com/", pages=list(pages), https_in_use=True, **kw)
    return c


def types_for(ctx):
    return {s.signal_type: s for s in run_signal_detection(ctx)}


async def test_realestate_site_matches_spec_example(servers, make_settings):
    ctx, s = await signals_for(make_settings(), servers["realestate"].base)
    for expected in ("missing_viewport", "missing_meta_description", "no_enquiry_workflow", "duplicate_title", "missing_h1" if False else "multiple_h1",
                     "images_missing_alt", "missing_sitemap", "no_booking_detected", "missing_canonical"):
        assert expected in s, expected
    assert s["missing_viewport"].affected_pages == len(ctx.html_pages)
    assert s["no_booking_detected"].finding_type == "possible_recommendation" and s["no_booking_detected"].confidence < 0.6
    assert any("gone" in str(sig.evidence) for sig in s.values() if sig.signal_type in ("broken_internal_link", "http_error_page"))


async def test_healthy_site_has_no_core_issues(servers, make_settings):
    _, s = await signals_for(make_settings(), servers["healthy"].base)
    for absent in ("missing_viewport", "missing_title", "missing_meta_description", "missing_h1", "missing_sitemap", "no_enquiry_workflow",
                   "no_contact_information", "missing_canonical", "http_error_page", "broken_internal_link", "missing_structured_data"):
        assert absent not in s, absent


async def test_every_signal_has_required_fields_and_evidence(servers, make_settings):
    ctx = await CrawlEngine(make_settings()).run(servers["realestate"].base)
    sigs = run_signal_detection(ctx)
    assert sigs and len({s.signal_id for s in sigs}) == len(sigs)
    for s in sigs:
        d = s.to_dict()
        assert d["signal_id"].startswith("SIG-") and d["category"] in ("technical", "seo", "performance", "ux", "conversion", "technology")
        assert d["severity"] in ("low", "medium", "high", "critical") and 0 <= d["confidence"] <= 1
        assert d["evidence"].get("observation") and d["affected_pages"] >= 1 and d["detected_at"]


async def test_single_page_site_signals(servers, make_settings):
    _, s = await signals_for(make_settings(), servers["minimal"].base)
    assert {"missing_sitemap", "missing_robots_txt", "missing_meta_description", "missing_viewport", "missing_h1"} <= set(s)
    assert "navigation_dead_end" not in s  # a one-page site is not a dead end


async def test_redirect_chain_detected(servers, make_settings):
    _, s = await signals_for(make_settings(), servers["redirects"].base)
    assert "excessive_redirects" in s and "4 redirects" in s["excessive_redirects"].evidence["observation"]


async def test_large_page_flagged_as_truncated(servers, make_settings):
    _, s = await signals_for(make_settings(max_response_bytes=50_000), servers["huge"].base)
    assert "page_truncated" in s


def test_duplicate_titles_and_descriptions():
    a = page('<title>Same</title><meta name="description" content="d"><h1>a</h1>', "https://example.com/")
    b = page('<title>Same</title><meta name="description" content="d"><h1>b</h1>', "https://example.com/b", home=False)
    s = types_for(ctx_with(a, b))
    assert s["duplicate_title"].affected_pages == 2 and "duplicate_meta_description" in s


def test_heading_checks():
    p = page("<title>A reasonable page title here</title><h1>One</h1><h1>Two</h1><h4>x</h4>")
    s = types_for(ctx_with(p))
    assert "multiple_h1" in s and "heading_hierarchy_skips" in s and "missing_h1" not in s


def test_noindex_detected_from_meta_and_header():
    s = types_for(ctx_with(page('<title>T</title><meta name="robots" content="noindex,nofollow">')))
    assert s["noindex_page"].severity == "high"  # on the homepage
    s2 = types_for(ctx_with(page("<title>T</title>", headers={"x-robots-tag": "noindex"})))
    assert "noindex_page" in s2


def test_optional_features_not_flagged_as_failures():
    """Structured data / chat are optional: only possible recommendations, never confirmed issues."""
    s = types_for(ctx_with(page("<title>Fine title for the page</title><h1>x</h1>")))
    assert s["missing_structured_data"].finding_type == "possible_recommendation"
    assert s["no_chat_or_messaging_detected"].finding_type == "possible_recommendation"
    assert s["no_analytics_detected"].finding_type == "possible_recommendation"


def test_insecure_and_missing_https_flags():
    c = ctx_with(page("<title>T</title>"))
    c.https_in_use, c.tls_valid, c.final_url = False, None, "http://example.com/"
    assert "no_https" in types_for(c)
    c2 = ctx_with(page("<title>T</title>"))
    c2.tls_valid = False
    assert types_for(c2)["invalid_tls_certificate"].severity == "critical"
    c3 = ctx_with(page("<title>T</title>"))
    c3.http_redirects_to_https = False
    assert "http_not_redirected_to_https" in types_for(c3)


def test_security_headers_listed():
    s = types_for(ctx_with(page("<title>T</title>"), homepage_headers={"strict-transport-security": "max-age=1", "server": "x"}))
    assert "HSTS" not in s["missing_security_headers"].evidence["missing"] and "CSP" in s["missing_security_headers"].evidence["missing"]


def test_http_status_403_is_not_reported_as_broken_link():
    p = page('<title>T</title><a href="/protected">x</a>')
    c = ctx_with(p, link_checks=[{"url": "https://example.com/protected", "status": 403, "error": None, "sources": ["https://example.com/"]},
                                 {"url": "https://example.com/gone", "status": 404, "error": None, "sources": ["https://example.com/"]}])
    s = types_for(c)
    assert "broken_internal_link" in s and "403" not in s["broken_internal_link"].evidence["observation"] and "404" in s["broken_internal_link"].evidence["observation"]


def test_form_checks():
    p = page('<title>T</title><form action="http://x.com/s" method="post"><input type="text" name="n"><input type="email" name="e"></form>')
    s = types_for(ctx_with(p))
    assert {"form_missing_labels", "form_without_submit", "insecure_form_action"} <= set(s)
    ok = page('<title>T</title><form><label for="a">A</label><input id="a" name="a" type="email"><button>Send</button></form>')
    s2 = types_for(ctx_with(ok))
    assert "form_missing_labels" not in s2 and "no_enquiry_workflow" not in s2


def test_cta_heuristics():
    weak = page('<title>T</title><a class="btn" href="/x">Click here</a><a class="btn" href="/y">Read more</a>')
    assert "weak_cta_wording" in types_for(ctx_with(weak))
    none = page("<title>T</title><p>nothing to do</p>")
    assert "no_visible_cta" in types_for(ctx_with(none))


def test_booking_not_flagged_without_business_context_or_when_tool_exists():
    plain = page("<title>T</title><p>We build software for banks.</p>")
    assert "no_booking_detected" not in types_for(ctx_with(plain))
    with_tool = page('<title>T</title><p>Book an appointment for a consultation at our clinic.</p><script src="https://assets.calendly.com/assets/external/widget.js"></script>')
    s = types_for(ctx_with(with_tool))
    assert "no_booking_detected" not in s and "booking_integration_detected" in s


def test_technology_detection_from_public_signals():
    html = ('<title>T</title><meta name="generator" content="WordPress 5.8"><link rel="stylesheet" href="/wp-content/themes/x/style.css">'
            '<script src="https://www.googletagmanager.com/gtag/js?id=G-1"></script><script src="https://js.hs-scripts.com/1.js"></script>'
            '<script src="https://embed.tawk.to/abc"></script><script src="https://connect.facebook.net/en_US/fbevents.js"></script>')
    c = ctx_with(page(html))
    technology.analyze(c, SignalCollector())
    names = {t["name"] for t in c.technologies}
    assert {"WordPress", "Google Analytics", "HubSpot", "Tawk.to", "Meta (Facebook) Pixel"} <= names
    s = types_for(ctx_with(page(html)))
    assert "outdated_platform_version_exposed" in s and "no_analytics_detected" not in s and "no_chat_or_messaging_detected" not in s


def test_absent_tech_is_possible_recommendation_with_caveat_in_description():
    s = types_for(ctx_with(page("<title>T</title>")))
    assert "may run via a tag manager or server-side" in s["no_analytics_detected"].description


def test_browser_derived_signals():
    from app.crawler.browser import BrowserResult
    c = ctx_with(page("<title>T</title>"))
    br = BrowserResult(url="https://example.com/", nav={"loadEventEnd": 9000.0}, request_count=150, js_bytes=2_000_000, mobile_overflow=True, mobile_scroll_width=900)
    c.browser = {"https://example.com/": br}
    s = types_for(c)
    assert s["slow_browser_load"].severity == "high" and "not Lighthouse" in s["slow_browser_load"].evidence["observation"]
    assert {"many_requests", "heavy_javascript", "mobile_horizontal_overflow"} <= set(s)


def test_no_core_web_vitals_fabricated():
    from app.analyzers.performance import summarize
    out = summarize(ctx_with(page("<title>T</title>")))
    assert "never estimated" in out["core_web_vitals"] and out["lighthouse"] is None


def test_collector_rejects_unknown_types_and_missing_evidence():
    col = SignalCollector()
    with pytest.raises(KeyError):
        col.add("invented_by_ai", "u", "x")
    with pytest.raises(ValueError):
        col.add("missing_title", "u", "")


def test_collector_deduplicates_and_counts_pages():
    col = SignalCollector()
    for u in ("https://a/1", "https://a/2", "https://a/2"):
        col.add("missing_title", u, "no title")
    sigs = col.build()
    assert len(sigs) == 1 and sigs[0].affected_pages == 2 and sigs[0].signal_id == "SIG-001"


def test_catalog_integrity():
    for k, d in CATALOG.items():
        assert d.severity in ("low", "medium", "high", "critical") and 0 < d.confidence <= 1 and d.title and d.description, k
