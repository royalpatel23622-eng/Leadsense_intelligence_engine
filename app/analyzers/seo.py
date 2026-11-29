"""SEO intelligence. Separates confirmed issues from possible recommendations; never claims rankings or traffic."""
from __future__ import annotations

from collections import defaultdict

from app.analyzers.context import SiteContext
from app.intelligence.signals import SignalCollector


def analyze(ctx: SiteContext, col: SignalCollector) -> None:
    pages = ctx.html_pages
    if not pages:
        return
    site_url = ctx.final_url
    descs: dict[str, list[str]] = defaultdict(list)
    any_structured = False
    for p in pages:
        u = p.final_url
        robots = (p.robots_meta or "").lower()
        xrobots = (p.headers.get("x-robots-tag") or "").lower()
        if "noindex" in robots or "noindex" in xrobots:
            where = "meta robots" if "noindex" in robots else "X-Robots-Tag header"
            col.add("noindex_page", u, f"noindex directive found in {where}: \"{(robots or xrobots)[:60]}\"",
                    severity="high" if p.page_type == "home" else None)
        if p.json_ld_types or p.has_microdata:
            any_structured = True
        if not (p.og.get("og:title") and p.og.get("og:description")):
            if p.page_type in ("home", "services", "product", "about", "contact", "blog"):
                col.add("missing_open_graph", u, f"Open Graph tags present: {sorted(p.og) or 'none'}")
        if 0 < p.word_count < 100 and p.page_type != "contact":
            col.add("thin_content", u, f"Only {p.word_count} words of visible text")
        internal = [l for l in p.links if l["internal"]]
        if 0 < len({l['href'] for l in internal}) < 3 and len(pages) > 1:
            col.add("weak_internal_linking", u, f"Only {len({l['href'] for l in internal})} distinct internal link(s)")
        levels = [h["level"] for h in p.headings]
        for a, b in zip(levels, levels[1:]):
            if b - a > 1:
                col.add("heading_hierarchy_skips", u, f"Heading jumps from H{a} to H{b}")
                break
        if not p.lang:
            col.add("missing_lang_attribute", u, "<html> element has no lang attribute")
        if (p.meta_description or "").strip():
            descs[p.meta_description.strip().lower()].append(u)
    for d, urls in descs.items():
        if len(urls) > 1:
            for u in urls:
                col.add("duplicate_meta_description", u, f"Meta description shared by {len(urls)} pages: \"{d[:70]}\"")
    if not any_structured:
        col.add("missing_structured_data", site_url, f"No JSON-LD or microdata on any of the {len(pages)} scanned pages")
