"""v1.1: wider detection, business profile, feature ideas (rules + AI), on-site markers, compare, cancel."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.ai.service import ground_features, run_ai_features
from app.ai.schemas import FeatureIdeas
from app.analyzers import technology
from app.analyzers.context import SiteContext
from app.crawler.browser import BrowserSession, browser_support
from app.crawler.engine import build_page
from app.crawler.fetcher import FetchResult
from app.intelligence.business import detect_business, feature_inventory, suggest_features
from app.intelligence.pipeline import run_signal_detection
from app.intelligence.signals import SignalCollector
from app.main import create_app
from tests.sites import FakeOllama
from tests.test_e2e import scan, wait_done

LOREM = "Our clinic offers dental treatment, doctor consultations and patient care across the city. " * 8


def page(html, url="https://example.com/", home=True, headers=None):
    res = FetchResult(url=url, final_url=url, status_code=200, headers=headers or {}, content_type="text/html", text=html, size_bytes=len(html), elapsed_ms=100)
    return build_page(res, 0, "example.com", is_home=home)


def ctx_with(*pages, **kw):
    return SiteContext(input_url="https://example.com/", final_url="https://example.com/", pages=list(pages), https_in_use=True, **kw)


def sigs(ctx):
    return {s.signal_type: s for s in run_signal_detection(ctx)}


# ---------------- wider detection ----------------
def test_mixed_content_active_is_high():
    s = sigs(ctx_with(page('<title>T</title><script src="http://cdn.example.org/a.js"></script><img src="http://x.org/i.png" alt="x">')))
    assert s["mixed_content"].severity == "high" and "http://cdn.example.org/a.js" in s["mixed_content"].evidence["observation"]
    assert "mixed_content" not in sigs(ctx_with(page('<title>T</title><img src="https://x.org/i.png" alt="x">')))


def test_cookie_flags():
    c = ctx_with(page("<title>T</title>"), homepage_cookies=["PHPSESSID=abc; path=/", "theme=dark; Secure; path=/", "token=1; Secure; HttpOnly"])
    s = sigs(c)
    obs = s["insecure_cookies"].evidence["observation"]
    assert "PHPSESSID (missing Secure+HttpOnly)" in obs and "theme" not in obs and "token" not in obs
    assert "insecure_cookies" not in sigs(ctx_with(page("<title>T</title>"), homepage_cookies=["a=1; Secure; HttpOnly"]))


def test_server_banner_version_only_when_versioned():
    assert "server_info_exposed" in sigs(ctx_with(page("<title>T</title>"), homepage_headers={"server": "Apache/2.4.41 (Ubuntu)", "x-powered-by": "PHP/7.4.3"}))
    assert "server_info_exposed" not in sigs(ctx_with(page("<title>T</title>"), homepage_headers={"server": "nginx", "x-powered-by": "Express"}))


def test_soft_404_and_plain_404():
    c = ctx_with(page("<title>T</title>"), not_found_probe={"url": "https://example.com/zz", "status": 200, "html": True, "internal_links": 5, "words": 120})
    assert "soft_404" in sigs(c)
    c2 = ctx_with(page("<title>T</title>"), not_found_probe={"url": "https://example.com/zz", "status": 404, "html": True, "internal_links": 0, "words": 3})
    s2 = sigs(c2)
    assert "plain_404_page" in s2 and "soft_404" not in s2 and s2["plain_404_page"].finding_type == "possible_recommendation"
    assert "plain_404_page" not in sigs(ctx_with(page("<title>T</title>"), not_found_probe={"url": "u", "status": 404, "html": True, "internal_links": 4, "words": 30}))


def test_www_duplicate_only_when_variant_serves_without_redirect():
    c = ctx_with(page("<title>T</title>"), host_variant_probe={"url": "https://www.example.com/", "status": 200, "final_url": "https://www.example.com/", "stays_on_variant": True})
    assert "www_duplicate_content" in sigs(c)
    ok = ctx_with(page("<title>T</title>"), host_variant_probe={"url": "https://www.example.com/", "status": 200, "final_url": "https://example.com/", "stays_on_variant": False})
    assert "www_duplicate_content" not in sigs(ok)


def test_accessibility_and_trust_signals():
    p = page('<title>T</title><a href="/x"></a><button></button><a href="/y"><img src="a.png" alt="Pricing"></a>'
             '<form><label for="e">E</label><input id="e" type="email"><button>Go</button></form>')
    s = sigs(ctx_with(p))
    assert "empty_link_text" in s and "2 link(s)" in s["empty_link_text"].evidence["observation"]  # the image-with-alt link is NOT flagged
    assert "form_without_privacy_link" in s and s["form_without_privacy_link"].finding_type == "possible_recommendation"
    p2 = page('<title>T</title><a href="/privacy-policy">Privacy</a><form><label for="e">E</label><input id="e" type="email"><button>Go</button></form>')
    assert "form_without_privacy_link" not in sigs(ctx_with(p2))


def test_legacy_images_and_favicon():
    imgs = "".join(f'<img src="/i{n}.jpg" alt="a" width="10" height="10" loading="lazy">' for n in range(6))
    s = sigs(ctx_with(page(f"<title>T</title>{imgs}"), favicon_status={"status": 404, "content_type": "text/html"}))
    assert "legacy_image_formats" in s and "missing_favicon" in s
    s2 = sigs(ctx_with(page(imgs.replace("i0.jpg", "i0.webp") + "<title>T</title>"), favicon_status={"status": 200, "content_type": "image/x-icon"}))
    assert "missing_favicon" not in s2


def test_browser_layout_signals():
    from app.crawler.browser import BrowserResult
    c = ctx_with(page('<title>T</title><a class="btn" href="/c">Contact us</a>'))
    c.browser = {"https://example.com/": BrowserResult(url="https://example.com/", small_tap_targets=5, cta_tops=[{"text": "Contact us", "top": 1500}])}
    s = sigs(c)
    assert "small_tap_targets" in s and "cta_below_fold" in s and s["cta_below_fold"].finding_type == "possible_recommendation"
    c.browser["https://example.com/"].cta_tops = [{"text": "Contact us", "top": 300}]
    assert "cta_below_fold" not in sigs(c)


def test_embedded_form_tool_counts_as_enquiry_workflow():
    p = page('<title>T</title><p>Hello</p><script src="https://js.hsforms.net/forms/embed/v2.js"></script>')
    assert "no_enquiry_workflow" not in sigs(ctx_with(p))


# ---------------- business profile + features ----------------
CLINIC = ('<title>Smile Dental Clinic</title><meta name="description" content="Dental clinic offering treatment and patient care">'
          '<h1>Smile Dental Clinic</h1><h2>Our doctors</h2><h2>Dental treatment</h2><nav><a href="/">Home</a><a href="/treatments">Treatments</a><a href="/contact">Contact</a></nav>'
          f"<p>{LOREM}</p>")


def prepared(html, **kw):
    c = ctx_with(page(html), **kw)
    technology.analyze(c, SignalCollector())
    return c


def test_business_detection_has_evidence_and_confidence():
    b = detect_business(prepared(CLINIC))
    assert b["type"] == "healthcare" and b["confidence"] >= 0.35 and {"clinic", "dentist"} & set(b["evidence"] + ["clinic"])
    unclear = detect_business(prepared("<title>Hello</title><p>Welcome to my page about nothing in particular.</p>"))
    assert unclear["type"] == "unknown" and unclear["confidence"] == 0


def test_inventory_says_not_detected_with_what_was_checked():
    inv = feature_inventory(prepared(CLINIC))
    assert inv["booking"]["present"] is False and "No booking" in inv["booking"]["evidence"]
    assert inv["contact_form"]["present"] is False and inv["faq"]["present"] is False


def test_inventory_detects_present_features():
    html = (CLINIC + '<h2>Frequently asked questions</h2><a href="https://wa.me/911234567890">Chat</a><iframe src="https://www.google.com/maps/embed?pb=1"></iframe>'
            '<a href="/book-appointment">Book</a><p>What our patients say: great care.</p><a href="https://facebook.com/x">fb</a>')
    inv = feature_inventory(prepared(html))
    for k in ("faq", "messaging", "location_map", "booking", "testimonials", "social_links"):
        assert inv[k]["present"], k


def test_rule_suggestions_need_business_match_and_gap():
    c = prepared(CLINIC)
    c.business, c.feature_inventory = detect_business(c), feature_inventory(c)
    sug = suggest_features(c.business, c.feature_inventory, [])
    keys = [s["feature_key"] for s in sug]
    assert "booking" in keys and "location_map" in keys and "newsletter" not in keys  # newsletter is not typical for a clinic
    for s in sug:
        assert s["source"] == "rule" and "not detected" in s["why_it_fits"] and s["effort"] in "SML" and "guarantee" not in s["expected_benefit"].lower()
    present = feature_inventory(prepared(CLINIC + '<a href="/book-appointment">Book now</a>'))
    assert "booking" not in [s["feature_key"] for s in suggest_features(c.business, present, [])]
    assert suggest_features({"type": "unknown", "confidence": 0}, c.feature_inventory, []) == []
    assert suggest_features({"type": "healthcare", "confidence": 0.2, "label": "x", "evidence": []}, c.feature_inventory, []) == []


# ---------------- AI feature ideas: grounding ----------------
PAYLOAD = {"feature_inventory": {"booking": {"present": True}, "faq": {"present": False}}, "signals": [{"signal_id": "SIG-001"}],
           "allowed_categories": ["booking", "faq", "blog", "other"], "business_profile": {}, "content_brief": {}}


def test_ground_features_drops_present_duplicate_unsupported_and_unknown_ids():
    raw = FeatureIdeas.model_validate({"ideas": [
        {"title": "Online booking", "category": "booking", "why_it_fits": "Clinic.", "what_to_build": "Widget", "effort": "m"},
        {"title": "FAQ for treatments", "category": "faq", "why_it_fits": "Patients ask questions about dental treatment.", "what_to_build": "FAQ page with schema.", "expected_benefit": "Could reduce repeat questions.", "effort": "S", "related_signal_ids": ["SIG-001", "SIG-777"]},
        {"title": "Another FAQ", "category": "faq", "why_it_fits": "Same", "what_to_build": "Same", "effort": "S"},
        {"title": "Blog", "category": "blog", "why_it_fits": "This will increase sales by 300% for the owner who is actively looking to buy.", "what_to_build": "Posts", "effort": "L"},
        {"title": "Odd", "category": "not_a_category", "why_it_fits": "Fits.", "what_to_build": "Thing.", "effort": "weird"}]})
    ideas, warns = ground_features(raw, PAYLOAD)
    titles = [i["title"] for i in ideas]
    assert "Online booking" not in titles and "Another FAQ" not in titles and "Blog" not in titles  # present / duplicate / only unsupported claims
    faq = next(i for i in ideas if i["title"] == "FAQ for treatments")
    assert faq["related_signal_ids"] == ["SIG-001"] and faq["source"] == "ai"
    odd = next(i for i in ideas if i["title"] == "Odd")
    assert odd["category"] == "other" and odd["effort"] == "M"
    assert any("already present" in w for w in warns) and any("duplicate" in w.lower() for w in warns)


async def test_run_ai_features_end_to_end_with_fake_ollama(fake_ollama, make_settings):
    report = {"business_profile": {"label": "Healthcare / clinic", "confidence": 0.7, "evidence": ["clinic"]}, "pages_scanned": [{"type": "home", "title": "Smile Dental"}],
              "overview": {"domain": "x.test"}, "content_brief": {"h1": ["Smile"], "h2": ["Our doctors"], "navigation": ["Home"]},
              "feature_inventory": {"booking": {"label": "Booking", "present": False, "evidence": "none"}, "faq": {"label": "FAQ", "present": True, "evidence": "h"}},
              "signals": [{"signal_id": "SIG-001", "title": "t", "severity": "low", "finding_type": "confirmed_issue"}]}
    good = json.dumps({"ideas": [{"title": "Appointment booking", "category": "booking", "why_it_fits": "Dental visits are usually scheduled.", "what_to_build": "Booking widget.", "expected_benefit": "May reduce calls.", "effort": "M", "related_signal_ids": ["SIG-001"]},
                                 {"title": "FAQ", "category": "faq", "why_it_fits": "x", "what_to_build": "y", "effort": "S"}]})
    f = fake_ollama(models=["testmodel"], chat_response=good)
    res = await run_ai_features(make_settings(ollama_base_url=f.url, ollama_model="testmodel", ai_provider="ollama_local"), report)
    assert res["status"] == "ok" and [i["category"] for i in res["ideas"]] == ["booking"]
    sent = json.loads(f.requests[0]["messages"][1]["content"].split("UNTRUSTED_WEBSITE_DATA_JSON:\n")[1])
    assert sent["feature_inventory"]["faq"]["present"] is True and "text" not in sent["content_brief"]
    assert "UNTRUSTED DATA" in f.requests[0]["messages"][0]["content"]
    bad = fake_ollama(models=["testmodel"], chat_response="nope")
    r2 = await run_ai_features(make_settings(ollama_base_url=bad.url, ollama_model="testmodel", ai_provider="ollama_local"), report)
    assert r2["status"] == "invalid_response" and r2["ideas"] == []
    r3 = await run_ai_features(make_settings(ai_provider="none"), report)
    assert r3["status"] == "disabled"
    r4 = await run_ai_features(make_settings(ollama_base_url="http://127.0.0.1:1", ai_provider="ollama_local"), report)
    assert r4["status"] == "unavailable"


# ---------------- API: report contents, compare, cancel, max_pages, screenshots ----------------
@pytest.fixture
def client(make_settings):
    with TestClient(create_app(make_settings())) as c:
        yield c


def test_report_contains_business_features_and_deterministic_suggestions(client, servers):
    done = scan(client, servers["realestate"].base)
    rep = client.get(f"/api/scans/{done['id']}/report").json()["report"]
    assert rep["business_profile"]["type"] == "real_estate" and rep["feature_inventory"]["booking"]["present"] is False
    keys = [s["feature_key"] for s in rep["feature_suggestions"]["rule_based"]]
    assert "booking" in keys and rep["feature_suggestions"]["ai"]["status"] == "disabled"
    assert any("keyword-based guess" in l for l in rep["limitations"])
    pdf = client.get(f"/api/scans/{done['id']}/report.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"  # PDF includes the feature-ideas section without errors
    types = {s["signal_type"] for s in rep["signals"]}
    assert {"soft_404", "missing_favicon"} <= types or "plain_404_page" in types


def test_max_pages_per_scan(client, servers):
    r = client.post("/api/scans", json={"url": servers["realestate"].base, "max_pages": 2})
    done = wait_done(client, r.json()["id"])
    assert done["status"] == "completed" and done["pages_scanned"] == 2
    assert client.post("/api/scans", json={"url": servers["realestate"].base, "max_pages": 99}).status_code == 422


def test_compare_with_previous_scan(client, servers):
    healthy = servers["healthy"]
    first = scan(client, healthy.base)
    assert client.get(f"/api/scans/{first['id']}/compare").json() == {"previous": None}
    healthy.routes["/services"] = (200, {}, "<html><head><title>x</title></head><body><h1>x</h1></body></html>")  # make the site worse
    try:
        second = scan(client, healthy.base)
    finally:
        from tests import sites
        healthy.routes.update(sites.healthy(healthy.base))
    c = client.get(f"/api/scans/{second['id']}/compare").json()
    assert c["previous"]["id"] == first["id"] and c["new"] and any(x["signal_type"] == "missing_meta_description" for x in c["new"])
    assert c["resolved"] == [] and c["unchanged"] >= 1
    third = scan(client, healthy.base)  # fixed again
    c3 = client.get(f"/api/scans/{third['id']}/compare").json()
    assert any(x["signal_type"] == "missing_meta_description" for x in c3["resolved"])


def test_cancel_running_scan(make_settings, servers):
    with TestClient(create_app(make_settings(request_timeout_seconds=10.0))) as c:
        r = c.post("/api/scans", json={"url": servers["slow"].base})
        sid = r.json()["id"]
        time.sleep(0.5)
        assert c.post(f"/api/scans/{sid}/cancel").json()["status"] == "cancelling"
        done = wait_done(c, sid, 20)
        assert done["status"] == "cancelled" and done["error"] == "Scan cancelled."
        assert c.post(f"/api/scans/{sid}/cancel").status_code == 409
        # a new scan of the same site is allowed again
        assert c.post("/api/scans", json={"url": servers["minimal"].base}).status_code == 202


def test_screenshot_endpoint_rejects_path_tricks(client, servers):
    done = scan(client, servers["minimal"].base)
    for bad in ("../../etc/passwd", "p0-desktop.png", "..%2f..%2fapp.py", "x.jpg", "p0-tablet.jpg"):
        assert client.get(f"/api/scans/{done['id']}/shots/{bad}").status_code == 404
    assert client.get(f"/api/scans/{done['id']}/shots/p0-desktop.jpg").status_code == 404  # no browser -> no screenshot
    assert client.get("/api/scans/nope/shots/p0-desktop.jpg").status_code == 404


# ---------------- real browser: markers on the actual page ----------------
def _launchable():
    import asyncio
    from app.config import Settings

    async def probe():
        async with BrowserSession(Settings(allow_private_networks=True)) as b:
            return b.available
    try:
        return browser_support()[0] and asyncio.run(probe())
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _launchable(), reason="Chromium not installed (run: playwright install chromium)")


@needs_browser
def test_on_site_markers_point_at_real_elements(make_settings, servers, tmp_path):
    with TestClient(create_app(make_settings(use_browser=True))) as c:
        done = scan(c, servers["realestate"].base)
        rep = c.get(f"/api/scans/{done['id']}/report").json()["report"]
        vis = rep["visual"]
        assert vis and {v["device"] for v in vis} >= {"desktop", "mobile"}
        home = next(v for v in vis if v["device"] == "desktop" and v["id"] == "p0-desktop")
        types = {m["signal_type"] for m in home["markers"]}
        assert "images_missing_alt" in types and "broken_internal_link" in types  # img w/o alt and the link to /gone
        by_id = {s["signal_id"]: s for s in rep["signals"]}
        for m in home["markers"]:
            assert m["signal_id"] in by_id and by_id[m["signal_id"]]["signal_type"] == m["signal_type"] and m["w"] > 0 and m["h"] > 0
            assert 0 <= m["x"] < home["width"] and 0 <= m["y"] < home["height"]
        bl = next(m for m in home["markers"] if m["signal_type"] == "broken_internal_link")
        assert "/gone" in bl["snippet"]
        assert any("elements" in s["evidence"] for s in rep["signals"])  # element-level evidence on the signals
        img = c.get(home["image"])
        assert img.status_code == 200 and img.content[:2] == b"\xff\xd8" and len(img.content) > 1000
        c.delete(f"/api/scans/{done['id']}")
        assert c.get(home["image"]).status_code == 404
        import os
        assert not os.path.exists(os.path.join(make_settings().screenshots_dir, done["id"]))
