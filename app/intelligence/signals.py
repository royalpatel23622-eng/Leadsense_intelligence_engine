"""Standardised signal model + collector.

Signals are produced ONLY by deterministic analyzers from observed evidence. AI never creates signals.
Repeated findings of the same type are merged into one signal with `affected_pages` and example evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

CATEGORIES = ("technical", "seo", "performance", "ux", "conversion", "technology")
SEVERITIES = ("low", "medium", "high", "critical")
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}
FINDING_TYPES = ("confirmed_issue", "possible_recommendation", "observation")


@dataclass(frozen=True)
class SignalDef:
    category: str
    title: str
    description: str
    severity: str
    confidence: float
    finding_type: str = "confirmed_issue"
    scope: str = "page"  # page | site


def _d(category, title, description, severity, confidence, finding_type="confirmed_issue", scope="page"):
    return SignalDef(category, title, description, severity, confidence, finding_type, scope)


CATALOG: dict[str, SignalDef] = {
    # --- technical ---
    "no_https": _d("technical", "Site is served over HTTP, not HTTPS", "The site's final URL uses plain HTTP, so traffic is not encrypted.", "high", 0.99, scope="site"),
    "http_not_redirected_to_https": _d("technical", "HTTP version does not redirect to HTTPS", "The HTTPS site is reachable, but the plain-HTTP address does not redirect to it.", "medium", 0.9, scope="site"),
    "invalid_tls_certificate": _d("technical", "TLS certificate failed validation", "The HTTPS certificate could not be validated, which causes browser security warnings.", "critical", 0.95, scope="site"),
    "http_error_page": _d("technical", "Pages returning HTTP errors", "Pages discovered by the crawler returned a 4xx/5xx status.", "medium", 0.99),
    "broken_internal_link": _d("technical", "Broken internal links", "Internal links point to URLs that return errors.", "medium", 0.97),
    "missing_canonical": _d("technical", "Missing canonical tag", "The page has no canonical link element.", "low", 0.95),
    "missing_title": _d("technical", "Missing page title", "The page has no (or an empty) <title> element.", "high", 0.99),
    "title_length_issue": _d("technical", "Page title too short or too long", "Title length is outside the typical 15-65 character range.", "low", 0.9),
    "missing_meta_description": _d("technical", "Missing meta description", "The page has no detectable meta description.", "medium", 0.98),
    "duplicate_title": _d("technical", "Duplicate page titles", "Several pages share the same title.", "medium", 0.98),
    "missing_h1": _d("technical", "Missing H1 heading", "The page has no H1 element.", "medium", 0.97),
    "multiple_h1": _d("technical", "Multiple H1 headings", "The page has more than one H1 element.", "low", 0.95),
    "missing_viewport": _d("technical", "Missing mobile viewport declaration", "No <meta name=\"viewport\"> tag was found, so mobile browsers render a zoomed-out desktop layout.", "high", 0.97),
    "images_missing_alt": _d("technical", "Images without alt attributes", "Content images are missing alt text.", "medium", 0.95),
    "missing_sitemap": _d("technical", "No sitemap.xml detected", "No valid XML sitemap was found at /sitemap.xml or in robots.txt.", "low", 0.85, scope="site"),
    "missing_robots_txt": _d("technical", "No robots.txt detected", "The site has no robots.txt file.", "low", 0.9, scope="site"),
    "robots_blocks_all": _d("technical", "robots.txt disallows all crawlers", "robots.txt contains 'Disallow: /' for all user agents. This may be intentional (e.g. staging).", "high", 0.8, scope="site"),
    "robots_no_sitemap_reference": _d("technical", "robots.txt does not reference a sitemap", "robots.txt exists but has no Sitemap directive.", "low", 0.9, "possible_recommendation", scope="site"),
    "excessive_redirects": _d("technical", "Redirect chains", "Requests pass through more than two redirects before reaching the page.", "medium", 0.97),
    "large_html_document": _d("technical", "Very large HTML document", "The HTML response is unusually large.", "low", 0.95),
    "large_resource": _d("technical", "Large page resources", "Same-site resources above the size threshold were found.", "medium", 0.9),
    "missing_security_headers": _d("technical", "Missing HTTP security headers", "Common security headers are absent from the homepage response.", "low", 0.95, scope="site"),
    "page_truncated": _d("technical", "Page exceeded the size limit", "The response was larger than the crawler's maximum size and was truncated.", "low", 0.99),
    "mixed_content": _d("technical", "Insecure (http://) resources on an HTTPS page", "HTTPS pages load scripts, styles, frames or images over plain HTTP; browsers may block them or show warnings.", "medium", 0.97),
    "insecure_cookies": _d("technical", "Cookies set without security flags", "Cookies are set without the Secure flag (or session-like cookies without HttpOnly).", "low", 0.9, scope="site"),
    "server_info_exposed": _d("technical", "Server software version exposed in headers", "Response headers reveal exact server/framework versions, which helps attackers target known weaknesses.", "low", 0.9, scope="site"),
    "www_duplicate_content": _d("seo", "Both www and non-www versions serve the site", "The alternate hostname returns the site without redirecting to one preferred address, which can split search signals.", "medium", 0.85, scope="site"),
    "soft_404": _d("seo", "Unknown URLs return HTTP 200", "A made-up URL returned a normal 200 page instead of a 404, so search engines may index non-existent pages.", "medium", 0.8, scope="site"),
    "plain_404_page": _d("ux", "404 page offers no way forward", "The error page for unknown URLs has no links back into the site.", "low", 0.7, "possible_recommendation", scope="site"),
    "missing_favicon": _d("ux", "No favicon detected", "No favicon link was declared and /favicon.ico did not return an image.", "low", 0.85, scope="site"),
    "empty_link_text": _d("ux", "Links or buttons without an accessible name", "Screen readers and search engines cannot tell what these links/buttons do.", "low", 0.9),
    "small_tap_targets": _d("ux", "Tap targets smaller than 24x24 px on mobile", "Interactive elements are too small to tap reliably on a phone (WCAG 2.2 minimum is 24x24 CSS px).", "medium", 0.85, scope="site"),
    "cta_below_fold": _d("conversion", "First call-to-action is far down the page", "The first action-oriented button or link sits below the first screen on desktop.", "low", 0.65, "possible_recommendation", scope="site"),
    "form_without_privacy_link": _d("conversion", "Email-collecting form with no privacy policy link", "A form collects email addresses but no privacy policy link was found on the scanned pages.", "low", 0.6, "possible_recommendation"),
    "legacy_image_formats": _d("performance", "Images use older formats only", "Most images are JPEG/PNG and none use modern formats (WebP/AVIF), which are usually smaller.", "low", 0.7, "possible_recommendation"),
    # --- seo ---
    "noindex_page": _d("seo", "Pages marked noindex", "Pages carry a robots noindex directive and will be excluded from search results.", "medium", 0.98),
    "missing_structured_data": _d("seo", "No structured data detected", "No JSON-LD or microdata was found. Structured data is optional but can enable rich results.", "low", 0.85, "possible_recommendation", scope="site"),
    "missing_open_graph": _d("seo", "Missing Open Graph metadata", "No og:title / og:description tags, so social shares use fallback previews.", "low", 0.9, "possible_recommendation"),
    "thin_content": _d("seo", "Pages with very little text", "Pages contain very few words, which limits what search engines can index.", "low", 0.7, "possible_recommendation"),
    "weak_internal_linking": _d("seo", "Weak internal linking", "Pages link to very few other pages on the site.", "low", 0.75, "possible_recommendation"),
    "heading_hierarchy_skips": _d("seo", "Heading hierarchy skips levels", "Headings jump levels (e.g. H1 -> H4), weakening content structure.", "low", 0.85),
    "duplicate_meta_description": _d("seo", "Duplicate meta descriptions", "Several pages share the same meta description.", "low", 0.97),
    "missing_lang_attribute": _d("seo", "Missing html lang attribute", "The <html> element has no lang attribute.", "low", 0.95),
    # --- performance ---
    "slow_response": _d("performance", "Slow server response / page fetch", "Pages took long to fetch over HTTP (approximate, measured from the scanner's location).", "medium", 0.7),
    "slow_browser_load": _d("performance", "Slow page load in a real browser", "The browser load event fired late (measured by headless Chromium; not a Lighthouse score).", "medium", 0.75),
    "many_requests": _d("performance", "Large number of network requests", "The homepage triggers a high number of requests.", "low", 0.85),
    "heavy_javascript": _d("performance", "Heavy JavaScript payload", "The homepage transfers a large amount of JavaScript.", "medium", 0.8),
    "heavy_page_weight": _d("performance", "Heavy total page weight", "The homepage transfers a large total payload.", "medium", 0.8),
    "render_blocking_scripts": _d("performance", "Render-blocking scripts in <head>", "Scripts in <head> without async/defer can delay first paint.", "low", 0.85),
    "no_compression": _d("performance", "Text responses not compressed", "The HTML response had no gzip/brotli content-encoding.", "low", 0.85, scope="site"),
    "images_missing_dimensions": _d("performance", "Images without width/height", "Images without explicit dimensions can cause layout shift.", "low", 0.9),
    "images_not_lazy_loaded": _d("performance", "Many images without lazy loading", "Many images are loaded eagerly.", "low", 0.7, "possible_recommendation"),
    "poor_lighthouse_score": _d("performance", "Low Lighthouse performance score", "A real Lighthouse run scored below 50 for performance.", "high", 0.95, scope="site"),
    # --- ux ---
    "mobile_horizontal_overflow": _d("ux", "Page overflows horizontally on mobile", "In a 390px-wide mobile browser the page content is wider than the screen.", "high", 0.9, scope="site"),
    "missing_navigation": _d("ux", "No clear navigation detected", "No <nav> element and few header links were found on the homepage.", "medium", 0.7),
    "navigation_dead_end": _d("ux", "Pages with no onward internal links", "Pages contain no links to other pages on the site.", "medium", 0.85),
    "form_missing_labels": _d("ux", "Form fields without labels", "Form inputs have no associated label or aria-label.", "low", 0.85),
    "form_without_submit": _d("ux", "Form without a submit control", "A form has no submit button.", "medium", 0.85),
    "insecure_form_action": _d("ux", "Form submits over HTTP", "A form posts data to an insecure HTTP address.", "high", 0.97),
    "javascript_rendered_content": _d("ux", "Content depends on JavaScript rendering", "Raw HTML contained little text; content only appeared after JavaScript ran.", "low", 0.8, "observation"),
    # --- conversion ---
    "no_contact_information": _d("conversion", "No contact details detected", "No phone number, email link or address was detected on the scanned pages.", "medium", 0.8),
    "no_enquiry_workflow": _d("conversion", "No enquiry form or booking flow detected", "No enquiry form, booking widget or messaging link was found on scanned pages (a workflow could exist behind login or on unscanned pages).", "medium", 0.7),
    "contact_page_without_form": _d("conversion", "Contact page has no form", "A contact page was found but it contains no form, so visitors must call or email.", "low", 0.8, "possible_recommendation"),
    "no_visible_cta": _d("conversion", "No clear call-to-action detected on homepage", "No button/link with action-oriented wording was found on the homepage.", "medium", 0.7),
    "weak_cta_wording": _d("conversion", "Generic call-to-action wording", "CTAs use generic wording such as 'Click here', 'Submit' or 'Read more'.", "low", 0.7, "possible_recommendation"),
    "no_booking_detected": _d("conversion", "No online booking detected for an appointment-style business", "The content suggests appointments/viewings/consultations, but no online booking tool was detected.", "low", 0.45, "possible_recommendation", scope="site"),
    "no_cta_in_header": _d("conversion", "No CTA in the page header", "No action-oriented link is present in the header/navigation area.", "low", 0.6, "possible_recommendation", scope="site"),
    # --- technology ---
    "cms_detected": _d("technology", "CMS / site platform detected", "A CMS or site builder was identified from public HTML, headers or scripts.", "low", 0.85, "observation", "site"),
    "ecommerce_detected": _d("technology", "E-commerce platform detected", "An e-commerce platform or payment script was identified.", "low", 0.85, "observation", "site"),
    "booking_integration_detected": _d("technology", "Booking integration detected", "A third-party booking/scheduling tool was identified.", "low", 0.9, "observation", "site"),
    "chat_widget_detected": _d("technology", "Chat widget detected", "A live-chat or messaging widget was identified.", "low", 0.9, "observation", "site"),
    "crm_detected": _d("technology", "CRM / marketing automation detected", "A CRM or marketing-automation integration was identified.", "low", 0.85, "observation", "site"),
    "analytics_detected": _d("technology", "Analytics detected", "Analytics scripts were identified.", "low", 0.9, "observation", "site"),
    "marketing_pixel_detected": _d("technology", "Marketing pixels detected", "Advertising/marketing pixels were identified.", "low", 0.9, "observation", "site"),
    "no_analytics_detected": _d("technology", "No analytics script detected", "No analytics script was visible in the page source (analytics may run via a tag manager or server-side).", "low", 0.55, "possible_recommendation", "site"),
    "no_chat_or_messaging_detected": _d("technology", "No chat or messaging option detected", "No live-chat widget or messaging link (e.g. WhatsApp) was detected.", "low", 0.4, "possible_recommendation", "site"),
    "outdated_platform_version_exposed": _d("technology", "Platform version exposed in page source", "The generator meta tag exposes a specific CMS version number.", "low", 0.9),
}


@dataclass
class Hit:
    signal_type: str
    url: str | None
    observation: str
    severity: str | None = None
    confidence: float | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class Signal:
    signal_id: str
    category: str
    signal_type: str
    title: str
    description: str
    evidence: dict
    severity: str
    confidence: float
    affected_pages: int
    detected_at: str
    finding_type: str = "confirmed_issue"
    scope: str = "page"

    def to_dict(self) -> dict:
        return {
            "signal_id": self.signal_id, "category": self.category, "signal_type": self.signal_type,
            "title": self.title, "description": self.description, "evidence": self.evidence,
            "severity": self.severity, "confidence": self.confidence, "affected_pages": self.affected_pages,
            "detected_at": self.detected_at, "finding_type": self.finding_type, "scope": self.scope,
        }


class SignalCollector:
    """Collects hits from analyzers, merges duplicates by type and emits numbered signals."""

    def __init__(self):
        self._hits: dict[str, list[Hit]] = {}

    def add(self, signal_type: str, url: str | None, observation: str, *, severity: str | None = None,
            confidence: float | None = None, **extra) -> None:
        if signal_type not in CATALOG:
            raise KeyError(f"Unknown signal type: {signal_type}")
        if not observation:
            raise ValueError("Every signal requires evidence (observation)")
        if severity is not None and severity not in SEVERITIES:
            raise ValueError(f"Invalid severity {severity}")
        self._hits.setdefault(signal_type, []).append(Hit(signal_type, url, observation, severity, confidence, extra))

    def build(self) -> list[Signal]:
        now = datetime.now(timezone.utc).isoformat()
        signals: list[Signal] = []
        order = {c: i for i, c in enumerate(CATEGORIES)}
        for stype, hits in self._hits.items():
            d = CATALOG[stype]
            urls = list(dict.fromkeys(h.url for h in hits if h.url))
            sev = max((h.severity or d.severity for h in hits), key=lambda s: SEVERITY_RANK[s])
            conf = round(sum(h.confidence if h.confidence is not None else d.confidence for h in hits) / len(hits), 2)
            first = hits[0]
            evidence = {"url": first.url, "observation": first.observation}
            if len(hits) > 1:
                evidence["examples"] = [{"url": h.url, "observation": h.observation} for h in hits[:8]]
            if len(urls) > 1:
                evidence["urls"] = urls[:15]
            for h in hits:
                for k, v in h.extra.items():
                    evidence.setdefault(k, v)
            affected = max(len(urls), 1) if d.scope == "page" else 1
            signals.append(Signal("", d.category, stype, d.title, d.description, evidence, sev, conf, affected, now, d.finding_type, d.scope))
        signals.sort(key=lambda s: (order[s.category], -SEVERITY_RANK[s.severity], s.signal_type))
        for i, s in enumerate(signals, 1):
            s.signal_id = f"SIG-{i:03d}"
        return signals
