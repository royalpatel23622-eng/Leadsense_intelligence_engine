"""Technical intelligence: HTTP health, HTTPS/TLS, metadata, crawlability. Evidence-only; no guesses."""
from __future__ import annotations

import re
from collections import defaultdict

from app.analyzers.context import SiteContext
from app.intelligence.signals import SignalCollector

NOT_BROKEN_STATUSES = {401, 403, 429, 999}  # usually bot protection / auth / rate limits, not real breakage
BIG_JS_CSS = 1_000_000
BIG_IMAGE = 500_000


def analyze(ctx: SiteContext, col: SignalCollector) -> None:
    site_url = ctx.final_url or ctx.input_url
    home = ctx.homepage

    if ctx.unreachable:
        return
    if ctx.final_url and not ctx.https_in_use:
        col.add("no_https", site_url, f"Final URL {ctx.final_url} uses http://")
    if ctx.https_in_use and ctx.http_redirects_to_https is False:
        col.add("http_not_redirected_to_https", site_url, "http:// version of the site did not redirect to https://")
    if ctx.tls_valid is False:
        col.add("invalid_tls_certificate", site_url, "HTTPS certificate verification failed during the scan")

    # robots / sitemap (site-level)
    r = ctx.robots
    if r is not None:
        if not r.exists and r.status_code is not None:
            col.add("missing_robots_txt", r.url, f"{r.url} returned HTTP {r.status_code}")
        if r.disallow_all:
            col.add("robots_blocks_all", r.url, "robots.txt contains 'User-agent: *' with 'Disallow: /'")
        if r.exists and not r.has_sitemap_directive:
            col.add("robots_no_sitemap_reference", r.url, "robots.txt has no Sitemap: directive")
    if ctx.sitemap is not None and not ctx.sitemap.exists and ctx.pages:
        col.add("missing_sitemap", site_url, f"No valid sitemap at: {', '.join(ctx.sitemap.checked) or '/sitemap.xml'}")

    # HTTP errors on crawled pages
    for p in ctx.pages:
        if p.status_code is not None and p.status_code >= 400 and p.status_code not in NOT_BROKEN_STATUSES:
            sev = "critical" if p.page_type == "home" else ("high" if p.status_code >= 500 else None)
            col.add("http_error_page", p.url, f"{p.url} returned HTTP {p.status_code}", severity=sev, status=p.status_code)
        elif p.error and p.status_code is None:
            col.add("http_error_page", p.url, f"{p.url} failed: {p.error[:140]}", confidence=0.8)

    # broken internal links
    bad: dict[str, list[tuple[str, str]]] = defaultdict(list)  # source -> [(target, why)]
    crawled_bad = {p.url: p for p in ctx.pages if p.status_code and p.status_code >= 400 and p.status_code not in NOT_BROKEN_STATUSES}
    for c in ctx.link_checks:
        st = c["status"]
        if st is not None and st >= 400 and st not in NOT_BROKEN_STATUSES:
            for src in c["sources"]:
                bad[src].append((c["url"], f"HTTP {st}"))
        elif st is None and c.get("error"):
            for src in c["sources"]:
                bad[src].append((c["url"], "connection failed"))
    for p in ctx.html_pages:
        for l in p.links:
            if l["internal"] and l["href"] in crawled_bad:
                bad[p.final_url].append((l["href"], f"HTTP {crawled_bad[l['href']].status_code}"))
    total_bad = sum(len(v) for v in bad.values())
    for src, items in bad.items():
        shown = "; ".join(f"{t} ({w})" for t, w in items[:3])
        col.add("broken_internal_link", src, f"{len(items)} broken link(s): {shown}",
                severity="high" if total_bad >= 5 else None, broken_links=[{"target": t, "reason": w, "source": src} for t, w in items[:5]])

    titles: dict[str, list[str]] = defaultdict(list)
    for p in ctx.html_pages:
        u = p.final_url
        if not (p.title or "").strip():
            col.add("missing_title", u, "No <title> element or it is empty")
        else:
            titles[p.title.strip().lower()].append(u)
            n = len(p.title.strip())
            if n < 15 or n > 65:
                col.add("title_length_issue", u, f"Title is {n} characters: \"{p.title[:80]}\"")
        if not (p.meta_description or "").strip():
            col.add("missing_meta_description", u, "No meta description element found")
        if not p.canonical:
            col.add("missing_canonical", u, "No <link rel=\"canonical\"> found")
        if not p.h1s:
            col.add("missing_h1", u, "No H1 element found")
        elif len(p.h1s) > 1:
            col.add("multiple_h1", u, f"{len(p.h1s)} H1 elements: " + " | ".join(h[:40] for h in p.h1s[:3]))
        if not p.viewport:
            col.add("missing_viewport", u, "No meta viewport tag found")
        content_imgs = [i for i in p.images if i.get("alt") is None and not i.get("decorative") and i.get("src")]
        if content_imgs:
            ratio = len(content_imgs) / max(len(p.images), 1)
            col.add("images_missing_alt", u, f"{len(content_imgs)} of {len(p.images)} images have no alt attribute",
                    severity="medium" if (ratio > 0.5 or len(content_imgs) >= 5) else "low",
                    examples_src=[i["src"][:100] for i in content_imgs[:3]])
        if len(p.redirect_chain) > 2:
            col.add("excessive_redirects", u, f"{len(p.redirect_chain)} redirects: " + " -> ".join(p.redirect_chain[:4]))
        if p.truncated:
            col.add("page_truncated", u, f"Response exceeded {ctx_limit_text(p)} and was truncated")
        elif p.size_bytes > 500_000:
            col.add("large_html_document", u, f"HTML document is {p.size_bytes/1024:.0f} KB")
    for t, urls in titles.items():
        if len(urls) > 1:
            for u in urls:
                col.add("duplicate_title", u, f"Title \"{t[:70]}\" shared by {len(urls)} pages", shared_with=urls[:5])

    # large same-site resources (HTTP size checks + browser measurements)
    for rc in ctx.resource_checks:
        size = rc.get("size_bytes")
        limit = BIG_IMAGE if rc["kind"] == "image" else BIG_JS_CSS
        if size and size > limit and (rc.get("status") or 0) < 400:
            col.add("large_resource", rc["url"], f"{rc['kind']} is {size/1024:.0f} KB (Content-Length header)")
    for url, br in ctx.browser.items():
        for lr in br.largest_resources[:3]:
            lim = BIG_IMAGE if lr["type"] == "img" else BIG_JS_CSS
            if lr["bytes"] > lim:
                col.add("large_resource", lr["url"], f"{lr['type']} transferred {lr['bytes']/1024:.0f} KB in browser measurement")
    extra_checks(ctx, col)


def ctx_limit_text(p) -> str:
    return "the maximum response size"


SESSION_LIKE = re.compile(r"(sess|auth|token|sid|login|jwt|csrf)", re.I)
VERSIONED = re.compile(r"[A-Za-z][\w.\-]*/\d+(\.\d+)+|\b\d+\.\d+\.\d+\b|PHP/\d")


def extra_checks(ctx: SiteContext, col: SignalCollector) -> None:
    """Precision checks added in v1.1: mixed content, cookies, server banner, 404 handling, hostname variants."""
    home = ctx.homepage
    site_url = ctx.final_url
    for p in ctx.html_pages:
        if p.mixed_resources:
            active = [m for m in p.mixed_resources if m.get("active")]
            first = (active or p.mixed_resources)[0]
            col.add("mixed_content", p.final_url, f"{len(p.mixed_resources)} http:// resource(s) on an https page, e.g. <{first['tag']}> {first['url'][:90]}",
                    severity="high" if active else None, resources=p.mixed_resources[:5])
    # cookies (homepage response only)
    if home and ctx.homepage_cookies:
        weak = []
        for raw in ctx.homepage_cookies[:20]:
            name = raw.split("=", 1)[0].strip()
            flags = raw.lower()
            lacks_secure = ctx.https_in_use and "secure" not in [f.strip() for f in flags.split(";")[1:]]
            lacks_httponly = SESSION_LIKE.search(name) and "httponly" not in flags
            if lacks_secure or lacks_httponly:
                miss = [x for x, bad in (("Secure", lacks_secure), ("HttpOnly", lacks_httponly)) if bad]
                weak.append(f"{name} (missing {'+'.join(miss)})")
        if weak:
            col.add("insecure_cookies", home.final_url, "Cookies set without security flags: " + "; ".join(weak[:4]), cookies=weak[:8])
    hdrs = ctx.homepage_headers or {}
    exposed = [f"{h}: {hdrs[h][:60]}" for h in ("server", "x-powered-by", "x-aspnet-version", "x-generator") if h in hdrs and VERSIONED.search(hdrs[h])]
    if exposed and home:
        col.add("server_info_exposed", home.final_url, "Version information in response headers: " + "; ".join(exposed))
    nf = ctx.not_found_probe
    if nf:
        if nf["status"] == 200 and nf["html"]:
            col.add("soft_404", nf["url"], f"A made-up URL returned HTTP 200 ({nf['words']} words of content) instead of 404")
        elif nf["status"] == 404 and nf["html"] and nf["internal_links"] == 0:
            col.add("plain_404_page", nf["url"], "The 404 page contains no links back to the site")
    hv = ctx.host_variant_probe
    if hv and hv.get("stays_on_variant"):
        col.add("www_duplicate_content", hv["url"], f"{hv['url']} answers with HTTP {hv['status']} without redirecting to the main hostname")
