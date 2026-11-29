"""Business technology intelligence: detect observable platforms/integrations from public HTML, headers and scripts."""
from __future__ import annotations

import re

from app.analyzers.context import SiteContext
from app.intelligence.signals import SignalCollector

# (category, name, patterns, confidence). Patterns are matched against lower-cased page source / script URLs / headers.
SIGNATURES: list[tuple[str, str, list[str], float]] = [
    ("cms", "WordPress", [r"/wp-content/", r"/wp-includes/", r"content=\"wordpress", r"/wp-json"], 0.95),
    ("cms", "Shopify", [r"cdn\.shopify\.com", r"shopify\.theme", r"myshopify\.com"], 0.95),
    ("cms", "Wix", [r"static\.parastorage\.com", r"wixstatic\.com", r"x-wix-"], 0.95),
    ("cms", "Squarespace", [r"static1\.squarespace\.com", r"squarespace-cdn", r"content=\"squarespace"], 0.95),
    ("cms", "Webflow", [r"data-wf-page", r"assets\.website-files\.com", r"webflow\.js"], 0.9),
    ("cms", "Drupal", [r"drupal\.settings", r"/sites/default/files", r"x-generator: drupal", r"content=\"drupal"], 0.9),
    ("cms", "Joomla", [r"content=\"joomla", r"/media/jui/", r"/components/com_"], 0.9),
    ("cms", "Ghost", [r"content=\"ghost", r"ghost-url"], 0.85),
    ("cms", "Magento", [r"/static/frontend/magento", r"mage/cookies", r"magento_"], 0.85),
    ("cms", "Next.js", [r"__next_data__", r"/_next/static"], 0.9),
    ("cms", "Gatsby", [r"___gatsby", r"/page-data/"], 0.85),
    ("cms", "Nuxt", [r"__nuxt", r"/_nuxt/"], 0.85),
    ("ecommerce", "WooCommerce", [r"woocommerce", r"wc-add-to-cart", r"wp-content/plugins/woocommerce"], 0.9),
    ("ecommerce", "Shopify", [r"cdn\.shopify\.com", r"shopify\.theme"], 0.95),
    ("ecommerce", "BigCommerce", [r"bigcommerce\.com", r"cdn11\.bigcommerce"], 0.9),
    ("ecommerce", "Magento", [r"/static/frontend/magento", r"mage/cookies"], 0.85),
    ("ecommerce", "PrestaShop", [r"content=\"prestashop", r"/modules/ps_"], 0.85),
    ("ecommerce", "Stripe", [r"js\.stripe\.com"], 0.9),
    ("ecommerce", "Razorpay", [r"checkout\.razorpay\.com"], 0.9),
    ("ecommerce", "PayPal", [r"paypal\.com/sdk", r"paypalobjects\.com"], 0.85),
    ("booking", "Calendly", [r"calendly\.com"], 0.95),
    ("booking", "Acuity Scheduling", [r"acuityscheduling\.com"], 0.95),
    ("booking", "SimplyBook.me", [r"simplybook\.(me|it)"], 0.95),
    ("booking", "Setmore", [r"setmore\.com"], 0.95),
    ("booking", "Square Appointments", [r"squareup\.com/appointments", r"square\.site"], 0.85),
    ("booking", "Booksy", [r"booksy\.com"], 0.95),
    ("booking", "OpenTable", [r"opentable\.com"], 0.95),
    ("booking", "Zocdoc", [r"zocdoc\.com"], 0.95),
    ("booking", "Practo", [r"practo\.com"], 0.95),
    ("booking", "Cal.com", [r"cal\.com/", r"app\.cal\.com"], 0.9),
    ("booking", "Bookly (WordPress)", [r"/plugins/bookly", r"bookly-"], 0.85),
    ("chat", "Intercom", [r"widget\.intercom\.io", r"intercomsettings"], 0.95),
    ("chat", "Drift", [r"js\.driftt\.com", r"drift\.com"], 0.9),
    ("chat", "Tawk.to", [r"embed\.tawk\.to"], 0.95),
    ("chat", "LiveChat", [r"cdn\.livechatinc\.com", r"livechatinc\.com"], 0.95),
    ("chat", "Crisp", [r"client\.crisp\.chat"], 0.95),
    ("chat", "Zendesk", [r"zdassets\.com", r"zopim", r"static\.zdassets"], 0.9),
    ("chat", "Tidio", [r"code\.tidio\.co"], 0.95),
    ("chat", "Freshchat", [r"wchat\.freshchat\.com", r"freshchat"], 0.9),
    ("chat", "Olark", [r"olark\.com"], 0.9),
    ("chat", "HubSpot Chat", [r"js\.usemessages\.com", r"hubspot.*conversations"], 0.85),
    ("chat", "WhatsApp link/widget", [r"wa\.me/", r"api\.whatsapp\.com/send", r"whatsapp://send"], 0.9),
    ("chat", "Zoho SalesIQ", [r"salesiq\.zoho", r"zohosalesiq"], 0.9),
    ("crm", "HubSpot", [r"js\.hs-scripts\.com", r"js\.hsforms\.net", r"hs-analytics", r"hubspot\.com/embed"], 0.95),
    ("crm", "Salesforce / Pardot", [r"pardot\.com", r"force\.com", r"salesforce\.com"], 0.85),
    ("crm", "Zoho", [r"zohopublic\.com", r"zoho\.com/crm", r"zohostatic"], 0.85),
    ("crm", "ActiveCampaign", [r"activehosted\.com", r"activecampaign\.com"], 0.9),
    ("crm", "Mailchimp", [r"chimpstatic\.com", r"list-manage\.com", r"mailchimp\.com"], 0.9),
    ("crm", "Klaviyo", [r"static\.klaviyo\.com", r"klaviyo\.com"], 0.9),
    ("crm", "Pipedrive", [r"pipedrive\.com"], 0.85),
    ("analytics", "Google Analytics", [r"google-analytics\.com", r"gtag\('config'", r"googletagmanager\.com/gtag"], 0.95),
    ("analytics", "Google Tag Manager", [r"googletagmanager\.com/gtm"], 0.95),
    ("analytics", "Plausible", [r"plausible\.io"], 0.95),
    ("analytics", "Matomo", [r"matomo\.(js|php)", r"piwik\.(js|php)"], 0.9),
    ("analytics", "Mixpanel", [r"cdn\.mxpnl\.com", r"mixpanel\.com"], 0.9),
    ("analytics", "Hotjar", [r"static\.hotjar\.com", r"hotjar\.com"], 0.95),
    ("analytics", "Microsoft Clarity", [r"clarity\.ms"], 0.95),
    ("analytics", "Segment", [r"cdn\.segment\.com"], 0.9),
    ("analytics", "Vercel Analytics", [r"/_vercel/insights", r"va\.vercel-scripts\.com"], 0.9),
    ("pixel", "Meta (Facebook) Pixel", [r"connect\.facebook\.net/.*/fbevents", r"fbq\('init'"], 0.95),
    ("pixel", "LinkedIn Insight Tag", [r"snap\.licdn\.com", r"_linkedin_partner_id"], 0.95),
    ("pixel", "TikTok Pixel", [r"analytics\.tiktok\.com"], 0.95),
    ("pixel", "Google Ads", [r"googleadservices\.com", r"googleads\.g\.doubleclick\.net"], 0.9),
    ("pixel", "X (Twitter) Pixel", [r"static\.ads-twitter\.com"], 0.9),
    ("forms", "Typeform", [r"typeform\.com"], 0.95),
    ("forms", "Jotform", [r"jotform\.com"], 0.95),
    ("forms", "Google Forms", [r"docs\.google\.com/forms"], 0.95),
    ("forms", "Formspree", [r"formspree\.io"], 0.95),
    ("forms", "Contact Form 7", [r"wpcf7", r"contact-form-7"], 0.9),
    ("forms", "Gravity Forms", [r"gform_", r"gravityforms"], 0.9),
    ("forms", "WPForms", [r"wpforms"], 0.9),
    ("forms", "Netlify Forms", [r"data-netlify=\"true\""], 0.9),
]

SECURITY_HEADERS = {
    "strict-transport-security": "HSTS",
    "content-security-policy": "CSP",
    "x-frame-options": "X-Frame-Options",
    "x-content-type-options": "X-Content-Type-Options",
    "referrer-policy": "Referrer-Policy",
}


def _corpus(ctx: SiteContext) -> tuple[str, dict[str, str]]:
    """One lower-cased text blob of publicly observable source, plus a tiny map to report where a hit came from."""
    parts = []
    for p in ctx.html_pages:
        parts.append(p.final_url)
        parts.extend(p.scripts)
        parts.extend(p.stylesheets)
        parts.extend(p.iframes)
        parts.extend(l["href"] for l in p.links if not l["internal"])
        parts.extend(s[:1500] for s in p.inline_scripts)
        parts.append((p.html or "")[:250_000])
    hdr = " ".join(f"{k}: {v}" for k, v in (ctx.homepage_headers or {}).items())
    parts.append(hdr)
    return "\n".join(parts).lower(), {}


def detect_technologies(ctx: SiteContext) -> list[dict]:
    blob, _ = _corpus(ctx)
    found, seen = [], set()
    for category, name, patterns, conf in SIGNATURES:
        for pat in patterns:
            m = re.search(pat, blob)
            if m and (category, name) not in seen:
                seen.add((category, name))
                found.append({"category": category, "name": name, "evidence": f"matched '{m.group(0)[:60]}' in page source/headers", "confidence": conf})
                break
    # De-duplicate Shopify/Magento appearing both as cms and ecommerce is intentional (different roles); keep both.
    return found


def analyze(ctx: SiteContext, col: SignalCollector) -> None:
    techs = detect_technologies(ctx)
    ctx.technologies = techs
    home = ctx.homepage
    if not home or not ctx.html_pages:
        return
    url = home.final_url
    by_cat: dict[str, list[dict]] = {}
    for t in techs:
        by_cat.setdefault(t["category"], []).append(t)

    def names(cat): return ", ".join(t["name"] for t in by_cat.get(cat, []))
    for cat, sig in (("cms", "cms_detected"), ("ecommerce", "ecommerce_detected"), ("booking", "booking_integration_detected"),
                     ("chat", "chat_widget_detected"), ("crm", "crm_detected"), ("pixel", "marketing_pixel_detected")):
        if cat in by_cat:
            col.add(sig, url, f"Detected: {names(cat)}", confidence=max(t["confidence"] for t in by_cat[cat]))
    if "analytics" in by_cat:
        col.add("analytics_detected", url, f"Detected: {names('analytics')}")
    else:
        col.add("no_analytics_detected", url, "No known analytics script found in the homepage source or headers")
    if "chat" not in by_cat:
        col.add("no_chat_or_messaging_detected", url, "No live-chat widget or WhatsApp/messaging link found in page source")
    gen = home.meta_generator or ""
    m = re.search(r"(wordpress|joomla|drupal)\s+([\d.]{3,})", gen, re.I)
    if m:
        col.add("outdated_platform_version_exposed", url, f"Generator meta tag exposes '{m.group(0)}'", note="Version exposure is not itself proof the version is outdated.")
    # Security headers (technical but computed from homepage headers)
    hdrs = ctx.homepage_headers or {}
    missing = [label for key, label in SECURITY_HEADERS.items() if key not in hdrs and not (key == "strict-transport-security" and not ctx.https_in_use)]
    if missing and hdrs:
        col.add("missing_security_headers", url, f"Missing: {', '.join(missing)}",
                severity="medium" if len(missing) >= 4 else None, missing=missing)
