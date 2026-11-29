"""Service mapping: group signals into commercial opportunities.

Each signal type belongs to exactly ONE rule, so the same finding never produces two opportunities.
Every opportunity separates four layers:
  confirmed_problem        - what the scanner actually observed
  inferred_implication     - what that may mean for the business (hedged)
  potential_opportunity    - a service a provider could offer
  purchase_intent          - always "unverified"; a missing feature is not evidence of buying intent
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.intelligence.scoring import ScoreResult, score_opportunity
from app.intelligence.signals import Signal

INTENT_NOTE = "Unverified. Nothing in the scan shows this business wants or plans to buy this service."


@dataclass(frozen=True)
class Rule:
    rule_id: str
    title: str
    service: str
    signal_types: frozenset
    inferred_implication: str
    potential_opportunity: str
    relevance: float
    coverage_target: int
    why_service: str
    requires_any: frozenset = frozenset()  # at least one of these must be present to create the opportunity
    requires_also: frozenset = frozenset()  # gate: at least one of these must ALSO exist as a signal


RULES: list[Rule] = [
    Rule("seo_foundations", "Search-engine optimisation fundamentals", "SEO services (on-page and technical)",
         frozenset({"missing_title", "title_length_issue", "missing_meta_description", "duplicate_title", "duplicate_meta_description",
                    "missing_h1", "multiple_h1", "heading_hierarchy_skips", "missing_canonical", "missing_open_graph", "missing_structured_data",
                    "noindex_page", "missing_sitemap", "missing_robots_txt", "robots_blocks_all", "robots_no_sitemap_reference",
                    "images_missing_alt", "thin_content", "weak_internal_linking", "missing_lang_attribute", "www_duplicate_content"}),
         "Missing or duplicated page metadata and weak page structure can make it harder for search engines to understand and present the pages. Actual rankings or traffic are unknown without external data.",
         "On-page SEO clean-up (titles, descriptions, headings, canonicals, structured data) plus sitemap/robots set-up.",
         0.95, 6, "These are standard, well-defined fixes that an SEO or web agency routinely delivers."),
    Rule("mobile_experience", "Mobile usability", "Responsive / mobile-friendly redesign",
         frozenset({"missing_viewport", "mobile_horizontal_overflow"}),
         "Visitors on phones may see a zoomed-out or horizontally scrolling page, which can make browsing and enquiring harder.",
         "Responsive layout fixes or a mobile-first redesign of key pages.",
         0.9, 2, "Layout and viewport problems are solved by front-end/responsive development work."),
    Rule("performance", "Website speed and page weight", "Website performance optimisation",
         frozenset({"slow_response", "slow_browser_load", "many_requests", "heavy_javascript", "heavy_page_weight", "large_resource",
                    "large_html_document", "page_truncated", "render_blocking_scripts", "no_compression", "images_missing_dimensions",
                    "images_not_lazy_loaded", "poor_lighthouse_score", "excessive_redirects", "legacy_image_formats"}),
         "Slow or heavy pages can frustrate visitors and may affect search visibility. The size of any effect on this business is unknown.",
         "Performance audit and optimisation: image compression, script deferral, caching/compression, redirect clean-up.",
         0.85, 4, "Speed work is a common, measurable engagement for developers and performance specialists."),
    Rule("conversion_enquiry", "Enquiry and conversion path", "Conversion optimisation / enquiry form development",
         frozenset({"no_contact_information", "no_enquiry_workflow", "contact_page_without_form", "no_visible_cta", "weak_cta_wording", "no_cta_in_header", "cta_below_fold", "form_without_privacy_link"}),
         "If visitors cannot easily see how to contact the business or take a next step, some interest may not turn into enquiries. Actual conversion rates are unknown (no analytics access).",
         "Add or improve enquiry forms, clearer calls-to-action and contact placement; optionally a focused landing page.",
         0.9, 4, "Forms, CTAs and landing-page work map directly onto the observed gaps."),
    Rule("booking_system", "Online booking / appointment flow", "Booking or appointment system development",
         frozenset({"no_booking_detected"}),
         "The site's content suggests appointment- or viewing-style services, yet no online booking tool was seen. Visitors may need to call or email to book (a booking system could exist on pages that were not scanned).",
         "Integrate an online booking or enquiry-scheduling flow.",
         0.8, 1, "Booking integrations are a typical scoped development or integration project."),
    Rule("support_automation", "Customer support workflow", "Chatbot or enquiry-automation integration",
         frozenset({"no_chat_or_messaging_detected"}),
         "Without chat or messaging options, after-hours questions may only reach the business by form, phone or email. This is not evidence the business wants a chatbot.",
         "A chat widget, WhatsApp link or enquiry-automation set-up.",
         0.6, 1, "Light automation can complement the missing contact paths found.",
         requires_also=frozenset({"no_enquiry_workflow", "no_contact_information", "contact_page_without_form", "no_visible_cta"})),
    Rule("ux_navigation", "Navigation and form usability", "UX / UI improvement",
         frozenset({"missing_navigation", "navigation_dead_end", "form_missing_labels", "form_without_submit", "insecure_form_action", "javascript_rendered_content",
                    "empty_link_text", "small_tap_targets", "plain_404_page", "missing_favicon"}),
         "Navigation dead ends and hard-to-use forms may make it harder for visitors to find information or complete an enquiry.",
         "UX review and fixes for navigation structure and form accessibility.",
         0.8, 3, "UX and front-end work addresses these directly."),
    Rule("site_health", "Broken pages and links", "Website maintenance and repair",
         frozenset({"http_error_page", "broken_internal_link", "soft_404"}),
         "Broken pages and links can interrupt visitors' journeys and signal an unmaintained site.",
         "One-off repair of broken URLs/redirects, or an ongoing maintenance retainer.",
         0.85, 2, "Link and error fixes are small, concrete jobs that often lead to ongoing maintenance."),
    Rule("security_hardening", "HTTPS and security basics", "Website security and SSL set-up",
         frozenset({"no_https", "http_not_redirected_to_https", "invalid_tls_certificate", "missing_security_headers", "outdated_platform_version_exposed",
                    "mixed_content", "insecure_cookies", "server_info_exposed"}),
         "Missing or invalid HTTPS can trigger browser warnings that may deter visitors; missing security headers leave common hardening unconfigured.",
         "HTTPS/certificate set-up, redirects and security-header configuration.",
         0.85, 3, "SSL and header configuration is a standard hosting/development deliverable."),
    Rule("analytics_tracking", "Analytics and measurement", "Analytics and tracking set-up",
         frozenset({"no_analytics_detected"}),
         "No analytics script was visible in the page source. Analytics may run through a tag manager or server-side, so this is only a possibility.",
         "Set up analytics and conversion tracking so the business can measure results.",
         0.5, 1, "Tracking set-up is a small, low-risk entry service."),
]
RULES_BY_ID = {r.rule_id: r for r in RULES}


@dataclass
class Opportunity:
    rule_id: str
    title: str
    service: str
    score: float
    tier: str
    dimensions: dict
    signal_ids: list[str]
    signal_types: list[str]
    confirmed_problem: str
    inferred_implication: str
    potential_opportunity: str
    purchase_intent: str
    why_service: str
    evidence: list[dict]
    rank: int = 0
    outreach_angle: str = ""
    ai_notes: dict | None = None

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id, "title": self.title, "service": self.service, "score": self.score, "tier": self.tier,
            "score_dimensions": self.dimensions, "signal_ids": self.signal_ids, "signal_types": self.signal_types,
            "confirmed_problem": self.confirmed_problem, "inferred_implication": self.inferred_implication,
            "potential_opportunity": self.potential_opportunity, "purchase_intent": self.purchase_intent,
            "why_service": self.why_service, "evidence": self.evidence, "rank": self.rank,
            "outreach_angle": self.outreach_angle, "ai_notes": self.ai_notes,
        }


def build_opportunities(signals: list[Signal], pages_scanned: int) -> list[Opportunity]:
    present = {s.signal_type for s in signals}
    opps: list[Opportunity] = []
    for rule in RULES:
        matched = [s for s in signals if s.signal_type in rule.signal_types and s.finding_type != "observation"]
        if not matched:
            continue
        if rule.requires_also and not (present & rule.requires_also):
            continue
        res: ScoreResult = score_opportunity(matched, rule.relevance, rule.coverage_target, pages_scanned)
        matched.sort(key=lambda s: (-["low", "medium", "high", "critical"].index(s.severity), s.signal_id))
        confirmed = [s for s in matched if s.finding_type == "confirmed_issue"]
        recs = [s for s in matched if s.finding_type != "confirmed_issue"]
        parts = []
        if confirmed:
            parts.append("Confirmed: " + "; ".join(f"{s.title} ({_pages(s)})" for s in confirmed[:4]) + ("." if len(confirmed) <= 4 else f"; plus {len(confirmed)-4} more."))
        if recs:
            parts.append("Possible (heuristic, not confirmed as a problem): " + "; ".join(s.title for s in recs[:3]) + ".")
        opps.append(Opportunity(
            rule_id=rule.rule_id, title=rule.title, service=rule.service, score=res.total, tier=res.tier, dimensions=res.dimensions,
            signal_ids=[s.signal_id for s in matched], signal_types=[s.signal_type for s in matched],
            confirmed_problem=" ".join(parts), inferred_implication=rule.inferred_implication,
            potential_opportunity=rule.potential_opportunity, purchase_intent=INTENT_NOTE, why_service=rule.why_service,
            evidence=[{"signal_id": s.signal_id, "title": s.title, "severity": s.severity, "finding_type": s.finding_type,
                       "confidence": s.confidence, "url": s.evidence.get("url"), "observation": s.evidence.get("observation")} for s in matched],
        ))
    opps.sort(key=lambda o: -o.score)
    for i, o in enumerate(opps, 1):
        o.rank = i
    return opps


def _pages(s: Signal) -> str:
    return "site-wide" if s.scope == "site" else f"{s.affected_pages} page{'s' if s.affected_pages != 1 else ''}"
