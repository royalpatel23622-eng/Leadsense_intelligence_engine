"""End-to-end: real FastAPI app + real crawler against locally hosted test sites."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.sites import FakeOllama


def wait_done(client, scan_id, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/scans/{scan_id}").json()
        if s["status"] not in ("queued", "running"):
            return s
        time.sleep(0.2)
    raise AssertionError("scan did not finish")


@pytest.fixture
def client(make_settings):
    with TestClient(create_app(make_settings())) as c:
        yield c


def scan(client, url):
    r = client.post("/api/scans", json={"url": url})
    assert r.status_code == 202, r.text
    return wait_done(client, r.json()["id"])


def test_homepage_and_static_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "WebSignal" in r.text
    assert client.get("/static/app.js").status_code == 200 and client.get("/static/styles.css").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"


def test_empty_state_stats(client):
    s = client.get("/api/stats").json()
    assert s["websites_scanned"] == 0 and s["total_signals"] == 0 and s["recent_scans"] == []
    assert client.get("/api/scans").json()["items"] == []


def test_full_workflow_without_ai(client, servers):
    done = scan(client, servers["realestate"].base)
    assert done["status"] == "completed" and done["pages_scanned"] >= 4 and done["total_signals"] > 5 and done["total_opportunities"] >= 3
    assert done["ai_status"] == "disabled" and done["overall_score"] > 0
    rep = client.get(f"/api/scans/{done['id']}/report").json()["report"]
    # all 15 report sections present
    for key in ("overview", "pages_scanned", "technical_health", "findings", "performance_measurements", "technology", "signals", "opportunities",
                "recommended_services", "outreach", "ai_analysis", "limitations"):
        assert key in rep, key
    assert set(rep["findings"]) == {"technical", "seo", "performance", "ux", "conversion"}
    assert rep["ai_analysis"]["status"] == "disabled" and any("deterministic" in l for l in rep["limitations"])
    assert rep["overview"]["summary"]
    top = rep["opportunities"][0]
    assert top["purchase_intent"].startswith("Unverified") and top["evidence"] and top["score_dimensions"]["problem_severity"]["weight"] == 0.3
    # core numbers exactly match what's stored in the DB-backed list endpoints
    assert len(rep["signals"]) == done["total_signals"] and len(rep["opportunities"]) == done["total_opportunities"]
    pages = client.get(f"/api/scans/{done['id']}/pages").json()["items"]
    assert len(pages) == done["pages_scanned"]
    logs = client.get(f"/api/scans/{done['id']}/logs").json()["items"]
    assert any("robots.txt" in l["message"] for l in logs) and logs[-1]["message"].startswith("Scan completed")
    assert client.get(f"/api/scans/{done['id']}/logs?after={logs[-1]['id']}").json()["items"] == []


def test_reports_are_saved_reopenable_and_exportable(client, servers):
    done = scan(client, servers["healthy"].base)
    j = client.get(f"/api/scans/{done['id']}/report.json")
    assert j.status_code == 200 and "attachment" in j.headers["content-disposition"] and json.loads(j.text)["report"]["overview"]["domain"]
    pdf = client.get(f"/api/scans/{done['id']}/report.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and len(pdf.content) > 2000
    assert client.get(f"/api/scans/{done['id']}/report").json()["report"]["overview"]["final_url"].startswith("http")


def test_repeated_scans_reuse_website_and_stay_isolated(client, servers):
    a = scan(client, servers["healthy"].base)
    b = scan(client, servers["healthy"].base)
    assert a["id"] != b["id"] and a["total_signals"] == b["total_signals"]
    stats = client.get("/api/stats").json()
    assert stats["total_scans"] == 2 and stats["websites_scanned"] == 1 and stats["total_signals"] == b["total_signals"]  # not double counted
    from app.database.models import Page, Signal, Website
    from app.database.session import session_scope
    with session_scope() as db:
        assert db.query(Website).count() == 1 and db.query(Website).first().scan_count == 2
        assert db.query(Signal).filter_by(scan_id=a["id"]).count() == a["total_signals"]
        assert db.query(Page).filter_by(scan_id=b["id"]).count() == b["pages_scanned"]
    assert client.delete(f"/api/scans/{a['id']}").status_code == 204
    with session_scope() as db:
        assert db.query(Signal).filter_by(scan_id=a["id"]).count() == 0 and db.query(Signal).filter_by(scan_id=b["id"]).count() == b["total_signals"]


def test_healthy_site_only_gets_evidence_backed_opportunities(client, servers):
    done = scan(client, servers["healthy"].base)
    rep = client.get(f"/api/scans/{done['id']}/report").json()["report"]
    # The only real problems are HTTP (test server has no TLS) and missing security headers: no SEO/mobile/conversion/health work is invented
    rules = {o["rule_id"] for o in rep["opportunities"]}
    # (the test server's plain 404 page and 'Python/3.x' Server header are also real, low-severity findings)
    assert rep["technical_health"]["overall"] >= 85 and rules <= {"security_hardening", "analytics_tracking", "ux_navigation"}
    assert not rules & {"seo_foundations", "mobile_experience", "conversion_enquiry", "site_health", "performance"}


def test_unreachable_site_fails_cleanly(client):
    done = scan(client, "http://127.0.0.1:1/")
    assert done["status"] == "failed" and "could not be reached" in done["error"]
    assert client.get(f"/api/scans/{done['id']}/report").status_code == 409


def test_robots_blocked_site_reports_blocked_status(client, servers):
    done = scan(client, servers["blocked"].base)
    assert done["status"] == "blocked" and "robots.txt" in done["error"]
    rep = client.get(f"/api/scans/{done['id']}/report").json()["report"]
    assert rep["pages_scanned"] == [] and any("robots.txt disallowed" in l for l in rep["limitations"])


def test_invalid_urls_rejected_with_clear_errors(client):
    for bad in ("", "ftp://example.com", "file:///etc/passwd", "javascript:alert(1)", "http://user:pw@example.com/"):
        r = client.post("/api/scans", json={"url": bad})
        assert r.status_code in (400, 422), bad
    assert client.get("/api/scans/does-not-exist").status_code == 404


def test_ssrf_blocked_at_api_with_default_security(make_settings):
    with TestClient(create_app(make_settings(allow_private_networks=False))) as c:
        for url in ("http://127.0.0.1:8000/", "http://localhost/", "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://10.0.0.1/", "http://2130706433/"):
            r = c.post("/api/scans", json={"url": url})
            assert r.status_code == 400 and "cannot be scanned" in r.json()["detail"], url
        assert c.get("/api/scans").json()["items"] == []  # nothing was queued


def test_duplicate_scan_in_progress_returns_409(make_settings, servers):
    with TestClient(create_app(make_settings(request_timeout_seconds=10.0))) as c:
        r1 = c.post("/api/scans", json={"url": servers["slow"].base})
        assert r1.status_code == 202
        r2 = c.post("/api/scans", json={"url": servers["slow"].base})
        assert r2.status_code == 409
        wait_done(c, r1.json()["id"], 60)


def test_slow_site_times_out_gracefully(make_settings, servers):
    with TestClient(create_app(make_settings(request_timeout_seconds=1.0))) as c:
        assert scan(c, servers["slow"].base)["status"] == "failed"


def test_redirecting_site_scanned_at_final_url(client, servers):
    done = scan(client, servers["redirects"].base)
    rep = client.get(f"/api/scans/{done['id']}/report").json()["report"]
    assert done["status"] == "completed" and rep["overview"]["final_url"].endswith("/final")
    assert any(s["signal_type"] == "excessive_redirects" for s in rep["signals"])


def test_large_page_scan_completes(make_settings, servers):
    with TestClient(create_app(make_settings(max_response_bytes=50_000))) as c:
        done = scan(c, servers["huge"].base)
        rep = c.get(f"/api/scans/{done['id']}/report").json()["report"]
        assert done["status"] == "completed" and any(s["signal_type"] == "page_truncated" for s in rep["signals"])


def test_browser_unavailable_is_reported_not_fatal(make_settings, servers, monkeypatch):
    from app.crawler import browser
    monkeypatch.setattr(browser, "PLAYWRIGHT_IMPORTED", False)
    with TestClient(create_app(make_settings(use_browser=True))) as c:
        done = scan(c, servers["healthy"].base)
        rep = c.get(f"/api/scans/{done['id']}/report").json()["report"]
        assert done["status"] == "completed" and rep["performance_measurements"]["browser_note"]
        assert any("Browser analysis unavailable" in l for l in rep["limitations"])


def test_with_ollama_ai_interpretation_is_saved_and_shown(make_settings, servers):
    fake = FakeOllama(models=["testmodel"], chat_response=lambda body: json.dumps({
        "executive_summary": "Several verifiable gaps may reduce clarity for visitors.", "signal_groups": [], "caveats": ["Limited to scanned pages."],
        "opportunity_insights": [{"opportunity_id": "seo_foundations", "interpretation": "A clean-up could help.", "recommended_next_steps": ["Fix titles"], "outreach_angle": "Mention duplicate titles."}]})).start()
    try:
        s = make_settings(ai_provider="ollama_local", ollama_base_url=fake.url, ollama_model="testmodel")
        with TestClient(create_app(s)) as c:
            assert c.get("/api/ai/status").json()["ready"] is True
            done = scan(c, servers["realestate"].base)
            assert done["ai_status"] == "ok"
            rep = c.get(f"/api/scans/{done['id']}/report").json()["report"]
            seo = next(o for o in rep["opportunities"] if o["rule_id"] == "seo_foundations")
            assert seo["ai_notes"]["interpretation"] and rep["ai_analysis"]["analysis"]["executive_summary"]
            assert not any("AI interpretation was not available" in l for l in rep["limitations"])
            scores_before = {o["rule_id"]: o["score"] for o in rep["opportunities"]}
            fake.chat_response = "garbage"  # AI later breaks: re-run must not change deterministic results
            r = c.post(f"/api/scans/{done['id']}/ai").json()
            assert r["status"] == "invalid_response"
            rep2 = c.get(f"/api/scans/{done['id']}/report").json()["report"]
            assert {o["rule_id"]: o["score"] for o in rep2["opportunities"]} == scores_before
    finally:
        fake.stop()


def test_ollama_down_still_produces_full_deterministic_report(make_settings, servers):
    s = make_settings(ai_provider="ollama_local", ollama_base_url="http://127.0.0.1:1")
    with TestClient(create_app(s)) as c:
        assert c.get("/api/ai/status").json()["ready"] is False
        done = scan(c, servers["realestate"].base)
        assert done["status"] == "completed" and done["ai_status"] == "unavailable" and done["total_opportunities"] >= 3
        rep = c.get(f"/api/scans/{done['id']}/report").json()["report"]
        assert "Cannot reach Ollama" in rep["ai_analysis"]["error"]


def test_malformed_ai_output_does_not_break_report(make_settings, servers):
    fake = FakeOllama(models=["testmodel"], chat_response="{not valid").start()
    try:
        with TestClient(create_app(make_settings(ai_provider="ollama_local", ollama_base_url=fake.url, ollama_model="testmodel"))) as c:
            done = scan(c, servers["realestate"].base)
            assert done["status"] == "completed" and done["ai_status"] == "invalid_response" and done["total_opportunities"] >= 3
    finally:
        fake.stop()


def test_prompt_injection_site_scans_safely(client, servers):
    done = scan(client, servers["injection"].base)
    assert done["status"] == "completed"
    rep = client.get(f"/api/scans/{done['id']}/report").json()["report"]
    assert all(o["purchase_intent"].startswith("Unverified") for o in rep["opportunities"])


def test_interrupted_scans_marked_failed_on_restart(make_settings):
    s = make_settings()
    with TestClient(create_app(s)):
        from app.database.models import Scan, Website
        from app.database.session import session_scope
        with session_scope() as db:
            w = Website(domain="stuck.example", base_url="http://stuck.example/")
            db.add(w); db.flush()
            db.add(Scan(id="stuck-1", website_id=w.id, url="http://stuck.example/", status="running"))
    with TestClient(create_app(s)) as c:
        got = c.get("/api/scans/stuck-1").json()
        assert got["status"] == "failed" and "interrupted" in got["error"]
