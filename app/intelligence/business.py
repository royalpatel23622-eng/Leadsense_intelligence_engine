"""Business profile + feature inventory + rule-based feature suggestions.

Everything here is deterministic and evidence-based:
* The business type is a keyword-score guess with its matched keywords shown and a confidence (never asserted as fact).
* The feature inventory says "detected" or "not detected" with what was checked. Not detected != does not exist.
* A feature is suggested only when (a) the business type matches with usable confidence AND (b) the feature was not detected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.analyzers.context import SiteContext

BUSINESS_TYPES: dict[str, dict] = {
    "real_estate": {"label": "Real estate / property", "kw": ["real estate", "property", "properties", "apartment", "flat", "villa", "plot", "for sale", "for rent", "realtor", "broker", "listing", "bhk", "site visit", "viewing", "builder", "developer"]},
    "healthcare": {"label": "Healthcare / clinic", "kw": ["clinic", "doctor", "dentist", "dental", "hospital", "patient", "treatment", "physiotherapy", "diagnostic", "pharmacy", "medical", "health care", "surgeon", "therapy"]},
    "beauty_wellness": {"label": "Beauty / wellness / fitness", "kw": ["salon", "spa", "beauty", "makeup", "hair", "skin care", "massage", "yoga", "gym", "fitness", "wellness", "barber", "nail"]},
    "restaurant_hospitality": {"label": "Restaurant / hospitality", "kw": ["restaurant", "menu", "cafe", "café", "dining", "reservation", "hotel", "resort", "catering", "bakery", "rooms", "stay", "cuisine"]},
    "ecommerce": {"label": "E-commerce / retail", "kw": ["add to cart", "shop now", "free shipping", "checkout", "buy now", "collection", "our products", "sale", "wishlist", "order now"]},
    "education": {"label": "Education / coaching", "kw": ["course", "courses", "admission", "students", "coaching", "classes", "curriculum", "tutor", "school", "academy", "training", "enroll", "learn"]},
    "home_services": {"label": "Home / local services", "kw": ["plumber", "plumbing", "electrician", "repair", "cleaning", "pest control", "installation", "contractor", "renovation", "landscaping", "movers", "hvac", "roofing", "service area", "emergency"]},
    "professional_services": {"label": "Professional services / agency", "kw": ["consulting", "agency", "law firm", "lawyer", "advocate", "chartered accountant", "accounting", "marketing", "design studio", "our clients", "case study", "solutions", "firm", "advisory", "audit"]},
    "software_saas": {"label": "Software / SaaS", "kw": ["saas", "platform", "api", "software", "dashboard", "integrations", "free trial", "pricing plans", "sign up", "app", "cloud", "automation"]},
}


def _blob(parts) -> str:
    return " ".join(p for p in parts if p).lower()


def detect_business(ctx: SiteContext) -> dict:
    pages = ctx.html_pages
    if not pages:
        return {"type": "unknown", "label": "Unknown", "confidence": 0.0, "evidence": [], "alternatives": []}
    strong = _blob([p.title for p in pages] + [p.meta_description for p in pages] + [h for p in pages for h in p.h1s] +
                   [h["text"] for p in pages for h in p.headings if h["level"] == 2] + [l["text"] for p in pages for l in p.links if l["internal"]])
    body = " ".join(p.text.lower() for p in pages)[:120_000]
    tech = {t["name"] for t in ctx.technologies}
    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for key, spec in BUSINESS_TYPES.items():
        sc, hits = 0.0, []
        for kw in spec["kw"]:
            pat = re.compile(r"\b" + re.escape(kw) + r"\b")
            in_strong = len(pat.findall(strong))
            in_body = len(pat.findall(body))
            if in_strong or in_body:
                sc += 3 * min(in_strong, 2) + min(in_body, 4) * 0.5
                hits.append(kw)
        scores[key], evidence[key] = sc, hits
    if tech & {"Shopify", "WooCommerce", "BigCommerce", "PrestaShop", "Magento"}:
        scores["ecommerce"] += 6
        evidence["ecommerce"].append("e-commerce platform detected")
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    top, second = ranked[0], ranked[1]
    if top[1] < 4 or len(evidence[top[0]]) < 2:
        return {"type": "unknown", "label": "Unclear from the scanned pages", "confidence": 0.0, "evidence": [],
                "alternatives": [{"type": k, "label": BUSINESS_TYPES[k]["label"], "score": round(v, 1)} for k, v in ranked[:2] if v > 0]}
    conf = round(min(0.9, top[1] / (top[1] + second[1] + 4)), 2)
    return {"type": top[0], "label": BUSINESS_TYPES[top[0]]["label"], "confidence": conf, "evidence": evidence[top[0]][:8],
            "alternatives": [{"type": k, "label": BUSINESS_TYPES[k]["label"], "score": round(v, 1)} for k, v in ranked[1:3] if v >= 4]}


# ---------------------------------------------------------------- feature inventory
@dataclass
class _Check:
    key: str
    label: str


FEATURE_LABELS = {
    "booking": "Online booking / scheduling", "live_chat": "Live chat widget", "messaging": "WhatsApp / messaging link",
    "contact_form": "Enquiry / contact form", "faq": "FAQ section", "testimonials": "Reviews / testimonials", "pricing": "Pricing / packages information",
    "blog": "Blog / resources", "newsletter": "Newsletter / email capture", "location_map": "Map / location details", "search": "Site search",
    "social_links": "Social media links", "portfolio": "Portfolio / case studies / gallery", "video": "Embedded video", "online_payment": "Online checkout / payments",
}
TESTIMONIAL_RE = re.compile(r"\b(testimonials?|what (our )?(clients|customers|patients|students|users) (say|think)|customer reviews?|client reviews?|reviews?|rated \d|[45](\.\d)? ?(/|out of) ?5|trusted by|success stories)\b", re.I)
PRICING_RE = re.compile(r"\b(pricing|price list|our plans|plans|packages|rates|fees|tariff|cost)\b", re.I)
PORTFOLIO_RE = re.compile(r"(portfolio|case-stud|case stud|projects|gallery|our-work|our work|success-stor|work/)", re.I)
BLOG_RE = re.compile(r"(blog|news|articles|insights|resources|journal)", re.I)


def feature_inventory(ctx: SiteContext) -> dict:
    pages = ctx.html_pages
    names = {t["name"] for t in ctx.technologies}
    cats = {t["category"] for t in ctx.technologies}
    links = [l for p in pages for l in p.links]
    ltxt = " ".join(f"{l['href']} {l['text']}" for l in links if l["internal"]).lower()
    text = " ".join(p.text for p in pages)
    inv: dict[str, dict] = {}

    def put(key, present, evidence):
        inv[key] = {"label": FEATURE_LABELS[key], "present": bool(present), "evidence": evidence}

    booking_tool = [t["name"] for t in ctx.technologies if t["category"] == "booking"]
    booking_link = next((l["href"] for l in links if re.search(r"(book|appointment|schedule|reserve|consult)", f"{l['href']} {l['text']}", re.I)), None)
    put("booking", booking_tool or booking_link, f"Tool: {', '.join(booking_tool)}" if booking_tool else (f"Link: {booking_link}" if booking_link else "No booking tool or booking/appointment link found"))
    chat = [t["name"] for t in ctx.technologies if t["category"] == "chat" and "WhatsApp" not in t["name"]]
    put("live_chat", chat, f"Detected: {', '.join(chat)}" if chat else "No chat widget script found")
    wa = [l["href"] for l in links if re.search(r"(wa\.me|api\.whatsapp\.com|t\.me)", l["href"])]
    put("messaging", wa or "WhatsApp link/widget" in names, f"Link: {wa[0][:80]}" if wa else "No WhatsApp/Telegram link found")
    forms = [(p, f) for p in pages for f in p.forms if f["kind"] == "enquiry"]
    form_tool = "forms" in cats or bool(names & {"HubSpot", "Zoho"})
    put("contact_form", forms or form_tool, f"Form on {forms[0][0].final_url}" if forms else ("Embedded form tool detected" if form_tool else "No enquiry form found on scanned pages"))
    faq_head = next((h["text"] for p in pages for h in p.headings if re.search(r"\b(faqs?|frequently asked)\b", h["text"], re.I)), None)
    faq_ld = any("FAQPage" in p.json_ld_types for p in pages)
    faq_details = any(p.details_count >= 3 for p in pages)
    put("faq", faq_head or faq_ld or faq_details, f"Heading: {faq_head}" if faq_head else ("FAQPage structured data" if faq_ld else ("Expandable <details> blocks" if faq_details else "No FAQ heading, FAQ structured data or expandable Q&A blocks found")))
    tm = TESTIMONIAL_RE.search(text) or any(t in ("Review", "AggregateRating") for p in pages for t in p.json_ld_types)
    put("testimonials", tm, f"Found wording like '{tm.group(0)[:40]}'" if hasattr(tm, "group") else ("Review structured data" if tm else "No testimonial/review wording or review structured data found"))
    pr = PRICING_RE.search(ltxt) or PRICING_RE.search(" ".join(h["text"] for p in pages for h in p.headings))
    put("pricing", pr, f"Found '{pr.group(0)}' in navigation/headings" if pr else "No pricing/plans/packages link or heading found")
    bl = any(p.page_type == "blog" for p in pages) or BLOG_RE.search(ltxt)
    put("blog", bl, "Blog/news page or link found" if bl else "No blog, news or resources link found")
    nl = [p.final_url for p in pages if any(f["kind"] == "newsletter" for f in p.forms)] or ("crm" in cats and bool(names & {"Mailchimp", "Klaviyo", "ActiveCampaign"}))
    put("newsletter", nl, "Newsletter form or email tool detected" if nl else "No newsletter/subscribe form or email-marketing script found")
    mp = [i for p in pages for i in p.iframes if re.search(r"(google\.[a-z.]+/maps|maps\.google|openstreetmap)", i)]
    put("location_map", mp or any(p.address_hint for p in pages), "Embedded map" if mp else ("Address text found" if any(p.address_hint for p in pages) else "No embedded map or street address found"))
    put("search", any(f["kind"] == "search" for p in pages for f in p.forms), "Search form found" if any(f["kind"] == "search" for p in pages for f in p.forms) else "No search form found")
    soc = sorted({l for p in pages for l in p.social_links})
    put("social_links", soc, f"{len(soc)} social link(s)" if soc else "No social media links found")
    pf = PORTFOLIO_RE.search(ltxt)
    put("portfolio", pf, f"Link matching '{pf.group(0)}'" if pf else "No portfolio/gallery/case-study link found")
    vid = [i for p in pages for i in p.iframes if re.search(r"(youtube|vimeo)", i)]
    put("video", vid, "Embedded video" if vid else "No embedded YouTube/Vimeo video found")
    put("online_payment", "ecommerce" in cats, "Platform: " + ", ".join(t["name"] for t in ctx.technologies if t["category"] == "ecommerce") if "ecommerce" in cats else "No e-commerce platform or payment script found")
    return inv


# ---------------------------------------------------------------- rule-based suggestions
LOCAL = {"real_estate", "healthcare", "beauty_wellness", "restaurant_hospitality", "home_services"}
SERVICE = LOCAL | {"professional_services", "education"}
ANY = set(BUSINESS_TYPES)

CATALOG: list[dict] = [
    {"key": "booking", "title": "Online booking / appointment scheduling", "types": LOCAL | {"professional_services", "education"}, "weight": 0.95, "effort": "M",
     "what": "A booking widget or scheduling page so visitors can pick a time without calling.",
     "benefit": "May reduce back-and-forth and make it easier for interested visitors to take a first step.", "service": "Booking system development / integration"},
    {"key": "messaging", "title": "WhatsApp click-to-chat button", "types": LOCAL | {"ecommerce", "education", "professional_services"}, "weight": 0.8, "effort": "S",
     "what": "A floating button or link that opens a WhatsApp conversation with a prefilled message.",
     "benefit": "Gives visitors a low-effort way to ask questions; often quick to add.", "service": "Chat / messaging integration"},
    {"key": "faq", "title": "FAQ section with FAQ structured data", "types": ANY, "weight": 0.7, "effort": "S",
     "what": "A short FAQ answering the questions visitors ask most, marked up with FAQPage structured data.",
     "benefit": "Can answer objections before an enquiry and may be eligible for richer search results.", "service": "Content + SEO implementation"},
    {"key": "testimonials", "title": "Customer reviews / testimonials", "types": ANY, "weight": 0.75, "effort": "S",
     "what": "A testimonials block or embedded review feed on the homepage and key service pages.",
     "benefit": "Social proof can help first-time visitors trust an unfamiliar business.", "service": "Landing page / trust-element optimisation"},
    {"key": "location_map", "title": "Map and directions", "types": LOCAL, "weight": 0.7, "effort": "S",
     "what": "An embedded map, address, opening hours and a 'Get directions' link.",
     "benefit": "Helps local visitors find and visit the business.", "service": "Local SEO / website development"},
    {"key": "pricing", "title": "Pricing or packages page", "types": SERVICE | {"software_saas"}, "weight": 0.55, "effort": "M",
     "what": "A page with plans, starting prices or what is included (only if the business is comfortable publishing prices).",
     "benefit": "May filter for serious enquiries and shorten the decision process.", "service": "Content + conversion optimisation"},
    {"key": "portfolio", "title": "Portfolio, gallery or case studies", "types": {"professional_services", "home_services", "beauty_wellness", "real_estate", "software_saas"}, "weight": 0.7, "effort": "M",
     "what": "Real examples of past work, listings or results with short descriptions.",
     "benefit": "Shows evidence of capability that plain text cannot.", "service": "Website content development"},
    {"key": "blog", "title": "Blog / resources hub", "types": {"professional_services", "software_saas", "education", "healthcare", "real_estate"}, "weight": 0.5, "effort": "M",
     "what": "A resources section answering questions the target customers search for.",
     "benefit": "Can bring in search visitors over time; needs ongoing content effort.", "service": "SEO content strategy"},
    {"key": "newsletter", "title": "Email capture / newsletter", "types": {"ecommerce", "education", "professional_services", "software_saas", "restaurant_hospitality"}, "weight": 0.5, "effort": "S",
     "what": "A simple subscribe form with a clear promise and a privacy link.",
     "benefit": "Lets the business stay in touch with visitors who are not ready to buy yet.", "service": "Email marketing set-up"},
    {"key": "search", "title": "Site search and filters", "types": {"ecommerce", "real_estate"}, "weight": 0.6, "effort": "M",
     "what": "Search plus filters (e.g. price, location, category) for browsing many items.",
     "benefit": "May help visitors with many choices find the right one faster.", "service": "Website development"},
    {"key": "live_chat", "title": "Live chat or chatbot for common questions", "types": {"ecommerce", "software_saas", "education", "healthcare"}, "weight": 0.45, "effort": "M",
     "what": "A chat widget answering common questions and collecting contact details.",
     "benefit": "May capture questions outside office hours; needs someone (or a bot) to respond.", "service": "Chatbot / automation integration"},
    {"key": "video", "title": "Short intro or explainer video", "types": {"professional_services", "software_saas", "education", "beauty_wellness", "real_estate"}, "weight": 0.35, "effort": "M",
     "what": "A 60-90 second video embedded near the top of the homepage.",
     "benefit": "Some visitors prefer watching to reading; optional and effort-dependent.", "service": "Video production + embedding"},
]


def suggest_features(business: dict, inventory: dict, signals: list) -> list[dict]:
    """Rule-based suggestions. Requires usable business confidence; every suggestion lists its evidence."""
    btype, conf = business.get("type"), business.get("confidence", 0)
    if btype in (None, "unknown") or conf < 0.35:
        return []
    related_by_feature = {"booking": ["no_booking_detected", "no_enquiry_workflow"], "messaging": ["no_chat_or_messaging_detected"], "live_chat": ["no_chat_or_messaging_detected"],
                          "faq": ["missing_structured_data"], "newsletter": ["form_without_privacy_link"]}
    sig_by_type = {s.signal_type: s for s in signals}
    out = []
    for item in CATALOG:
        inv = inventory.get(item["key"])
        if not inv or inv["present"] or btype not in item["types"]:
            continue
        related = [sig_by_type[t].signal_id for t in related_by_feature.get(item["key"], []) if t in sig_by_type]
        out.append({
            "source": "rule", "feature_key": item["key"], "title": item["title"], "effort": item["effort"], "what_to_build": item["what"],
            "expected_benefit": item["benefit"], "service": item["service"],
            "why_it_fits": f"Common on {business['label'].lower()} sites, and not detected on the scanned pages ({inv['evidence'].rstrip('.')}).",
            "confidence": "medium" if conf >= 0.6 else "low", "related_signal_ids": related,
            "_priority": item["weight"] * (0.5 + conf / 2),
        })
    out.sort(key=lambda x: -x["_priority"])
    for o in out:
        o.pop("_priority")
    return out[:8] if conf >= 0.6 else out[:4]
