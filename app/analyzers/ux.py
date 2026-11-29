"""UX and conversion intelligence from observable page elements.

Heuristic by design: we never claim a conversion rate or visitor behaviour. Optional features
(booking, chat, forms) are only flagged when page content gives a reason they would be relevant.
"""
from __future__ import annotations

import re

from app.analyzers.context import SiteContext
from app.intelligence.signals import SignalCollector

GENERIC_CTA = re.compile(r"^(click here|here|submit|read more|learn more|more|go|send|continue)$", re.I)
BOOKING_KEYWORDS = [
    "appointment", "consultation", "book now", "book a", "schedule a", "site visit", "property viewing", "viewing",
    "clinic", "dentist", "doctor", "salon", "spa", "therapy", "real estate", "reservation", "reserve a table", "test drive",
    "walk-in", "walk in", "tutor", "coaching session",
]
BOOKING_LINK_HINT = re.compile(r"(book|appointment|schedule|reserve|calendly|consult)", re.I)


def analyze(ctx: SiteContext, col: SignalCollector) -> None:
    pages = ctx.html_pages
    if not pages:
        return
    home = ctx.homepage
    site_url = ctx.final_url
    tech_cats = {t["category"] for t in ctx.technologies}
    tech_names = {t["name"] for t in ctx.technologies}

    # ---- UX ----
    for url, br in ctx.browser.items():
        if br.mobile_overflow:
            col.add("mobile_horizontal_overflow", url, f"At a 390px-wide mobile viewport, page content is {br.mobile_scroll_width}px wide (browser measurement)",
                    scroll_width=br.mobile_scroll_width, viewport_width=390)
    if home and home.ok and not home.has_nav and home.header_links < 3 and len({l['href'] for l in home.links if l['internal']}) < 3:
        col.add("missing_navigation", home.final_url, f"No <nav>; {home.header_links} header links; {len(home.links)} links total")
    for p in pages:
        u = p.final_url
        internal = {l["href"] for l in p.links if l["internal"]}
        if len(pages) > 1 and not internal:
            col.add("navigation_dead_end", u, "Page has no links to other pages on the same site")
        if p.rendered_with_browser:
            col.add("javascript_rendered_content", u, "Visible content only appeared after JavaScript rendering")
        for f in p.forms:
            if f["kind"] == "search":
                continue
            unlabeled = [i for i in f["inputs"] if not i["labelled"]]
            if unlabeled:
                only_placeholder = all(i["has_placeholder"] for i in unlabeled)
                col.add("form_missing_labels", u, f"{len(unlabeled)} of {len(f['inputs'])} form fields have no label/aria-label" + (" (placeholder only)" if only_placeholder else ""),
                        confidence=0.6 if only_placeholder else 0.9)
            if f["inputs"] and not f["has_submit"]:
                col.add("form_without_submit", u, "Form has fields but no submit button")
            action = (f.get("action") or "").lower()
            if action.startswith("http://") and u.startswith("https://") and f["method"] == "post":
                col.add("insecure_form_action", u, f"Form posts to {action[:100]}")

    for p in pages:
        if p.empty_links:
            n = len(p.empty_links)
            col.add("empty_link_text", p.final_url, f"{n} link(s)/button(s) have no text, aria-label or title, e.g. <{p.empty_links[0]['tag']}> {p.empty_links[0]['href'] or ''}".strip(),
                    severity="medium" if n >= 5 else None)
    if home and home.ok and not home.has_favicon and ctx.favicon_status is not None:
        fs = ctx.favicon_status
        if not (fs["status"] == 200 and (fs.get("content_type") or "").startswith("image")):
            col.add("missing_favicon", home.final_url, f"No <link rel=icon> and /favicon.ico returned HTTP {fs['status']}")
    for url, br in ctx.browser.items():
        if br.small_tap_targets >= 3:
            col.add("small_tap_targets", url, f"{br.small_tap_targets} interactive elements are smaller than 24x24 px at 390px width (browser measurement)", count=br.small_tap_targets)

    # ---- Conversion ----
    all_text = " ".join(p.text.lower() for p in pages)
    contact_found = any(p.tel_links or p.mailto_links or p.address_hint for p in pages)
    if not contact_found:
        col.add("no_contact_information", site_url, f"No tel:/mailto: links or address detected on {len(pages)} scanned page(s)")
    enquiry_forms = [(p, f) for p in pages for f in p.forms if f["kind"] == "enquiry"]
    has_booking_tool = "booking" in tech_cats
    has_messaging = "chat" in tech_cats
    has_form_tool = "forms" in tech_cats or bool(tech_names & {"HubSpot", "Zoho", "Typeform", "Jotform", "Google Forms"})
    has_booking_link = any(BOOKING_LINK_HINT.search(l["href"]) or BOOKING_LINK_HINT.search(l["text"] or "") for p in pages for l in p.links)
    is_ecom = "ecommerce" in tech_cats and any(n in tech_names for n in ("Shopify", "WooCommerce", "BigCommerce", "Magento", "PrestaShop"))
    if not enquiry_forms and not has_booking_tool and not has_messaging and not has_booking_link and not is_ecom and not has_form_tool:
        col.add("no_enquiry_workflow", site_url, f"No enquiry form, booking tool or messaging link found across {len(pages)} scanned page(s)")
    for p in pages:
        if p.page_type == "contact" and not any(pp is p for pp, _ in enquiry_forms) and not has_booking_tool:
            col.add("contact_page_without_form", p.final_url, "Contact page contains no enquiry form")

    if home and home.ok:
        ctas = home.cta_candidates
        buttons = [c for c in ctas if c["styled_button"]]
        if not ctas:
            col.add("no_visible_cta", home.final_url, "No action-oriented buttons or links found on the homepage")
        else:
            generic = [c for c in (buttons or ctas) if GENERIC_CTA.match(c["text"].strip())]
            if len(generic) >= 2 and len(generic) / len(buttons or ctas) >= 0.5:
                col.add("weak_cta_wording", home.final_url, "Generic CTA text: " + ", ".join(f"\"{c['text']}\"" for c in generic[:4]))
            if not any(c["in_header"] for c in ctas):
                col.add("no_cta_in_header", home.final_url, f"{len(ctas)} CTAs on the page, none in the header/navigation")

    if home and home.ok:
        br = ctx.browser.get(home.final_url)
        if br and br.cta_tops:
            first = min(t["top"] for t in br.cta_tops)
            if first > 900:
                col.add("cta_below_fold", home.final_url, f"The first CTA (\"{min(br.cta_tops, key=lambda t: t['top'])['text'][:40]}\") starts {first}px down the page; the first screen is about 768px", first_cta_px=first)
    privacy_anywhere = any(p.has_privacy_link for p in pages)
    for p in pages:
        if not privacy_anywhere and any(f["has_email"] and f["kind"] in ("enquiry", "newsletter") for f in p.forms):
            col.add("form_without_privacy_link", p.final_url, "A form collects email addresses, but no link containing 'privacy' exists on any scanned page")

    matched = sorted({k for k in BOOKING_KEYWORDS if k in all_text})
    strong = [k for k in matched if k in ("appointment", "consultation", "book now", "book a", "schedule a", "site visit", "property viewing", "viewing", "reservation", "reserve a table", "test drive")]
    if len(matched) >= 2 and strong and not has_booking_tool and not has_booking_link:
        col.add("no_booking_detected", site_url, f"Content mentions {', '.join(matched[:6])} but no booking tool or booking link was detected",
                matched_keywords=matched[:8])
