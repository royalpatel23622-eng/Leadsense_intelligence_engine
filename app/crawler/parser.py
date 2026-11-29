"""HTML -> structured PageData. Pure functions, no network."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup

SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".pdf", ".zip", ".rar", ".mp4", ".mp3", ".avi",
            ".mov", ".css", ".js", ".json", ".xml", ".woff", ".woff2", ".ttf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".exe", ".dmg")

PAGE_TYPE_HINTS = [
    ("contact", ("contact", "get-in-touch", "reach-us", "enquiry", "inquiry", "book", "appointment")),
    ("about", ("about", "our-story", "who-we-are", "company", "team")),
    ("services", ("service", "solutions", "what-we-do", "treatment", "offering", "practice", "pricing", "plans")),
    ("product", ("product", "shop", "store", "catalog", "collection", "item", "listing", "properties", "property")),
    ("blog", ("blog", "news", "article", "post", "insights", "resources")),
]


def classify_page(url: str, is_home: bool = False) -> str:
    if is_home:
        return "home"
    path = urlsplit(url).path.lower()
    if path in ("", "/"):
        return "home"
    for ptype, hints in PAGE_TYPE_HINTS:
        if any(h in path for h in hints):
            return ptype
    return "other"


def same_site(host_a: str, host_b: str) -> bool:
    strip = lambda h: (h or "").lower().rstrip(".").removeprefix("www.")
    return strip(host_a) == strip(host_b)


@dataclass
class PageData:
    url: str
    final_url: str
    status_code: int | None
    depth: int = 0
    page_type: str = "other"
    headers: dict = field(default_factory=dict)
    redirect_chain: list = field(default_factory=list)
    load_ms: int | None = None
    ttfb_ms: int | None = None
    size_bytes: int = 0
    truncated: bool = False
    content_encoding: str | None = None
    error: str | None = None
    rendered_with_browser: bool = False
    # parsed
    title: str | None = None
    meta_description: str | None = None
    canonical: str | None = None
    robots_meta: str | None = None
    viewport: str | None = None
    lang: str | None = None
    h1s: list = field(default_factory=list)
    headings: list = field(default_factory=list)  # [{"level":2,"text":..}]
    images: list = field(default_factory=list)
    links: list = field(default_factory=list)  # [{"href","text","internal"}]
    forms: list = field(default_factory=list)
    scripts: list = field(default_factory=list)
    inline_scripts: list = field(default_factory=list)
    stylesheets: list = field(default_factory=list)
    head_blocking_scripts: int = 0
    og: dict = field(default_factory=dict)
    twitter: dict = field(default_factory=dict)
    json_ld_types: list = field(default_factory=list)
    has_microdata: bool = False
    meta_generator: str | None = None
    text: str = ""
    word_count: int = 0
    has_nav: bool = False
    header_links: int = 0
    cta_candidates: list = field(default_factory=list)
    tel_links: list = field(default_factory=list)
    mailto_links: list = field(default_factory=list)
    social_links: list = field(default_factory=list)
    address_hint: bool = False
    iframes: list = field(default_factory=list)
    mixed_resources: list = field(default_factory=list)  # http:// subresources on an https page
    empty_links: list = field(default_factory=list)  # links/buttons with no accessible name
    has_favicon: bool = False
    has_privacy_link: bool = False
    image_exts: list = field(default_factory=list)
    details_count: int = 0
    html: str = ""  # raw html kept in memory for analyzers; not persisted

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code is not None and self.status_code < 400

    def to_storable(self) -> dict:
        """Compact JSON-safe summary persisted with the Page row (no raw HTML)."""
        return {
            "meta_description": self.meta_description, "canonical": self.canonical, "robots_meta": self.robots_meta,
            "viewport": self.viewport, "lang": self.lang, "h1s": self.h1s[:5],
            "headings": self.headings[:30], "word_count": self.word_count,
            "images": {"total": len(self.images), "missing_alt": sum(1 for i in self.images if i.get("alt") is None)},
            "links": {"total": len(self.links), "internal": sum(1 for l in self.links if l["internal"])},
            "forms": len(self.forms), "scripts": len(self.scripts), "stylesheets": len(self.stylesheets),
            "og": self.og, "json_ld_types": self.json_ld_types, "redirect_chain": self.redirect_chain,
            "ttfb_ms": self.ttfb_ms, "rendered_with_browser": self.rendered_with_browser,
            "tel_links": self.tel_links[:3], "mailto_links": self.mailto_links[:3],
        }


CTA_WORDS = re.compile(
    r"\b(contact|get in touch|get started|book|schedule|request|get a quote|free quote|quote|enquire|inquire|enquiry|inquiry|buy|"
    r"shop|order|sign up|subscribe|call|apply|register|try|demo|consult|visit|reserve|add to cart|download|learn more|view|click here|read more|submit|send)\b", re.I)
ADDRESS_RE = re.compile(r"\b(\d{1,5}\s+\w+(\s\w+){0,3}\s(street|st\.|road|rd\.|avenue|ave\.|lane|ln\.|nagar|marg|sector|floor|block|plaza|tower)\b)|\b(pin\s?code|zip\s?code|postcode)\b", re.I)
SOCIAL_HOSTS = ("facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com", "wa.me", "api.whatsapp.com", "t.me")


def _clean(s: str | None, limit: int = 300) -> str | None:
    if s is None:
        return None
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] if s else ""


def parse_html(html: str, url: str, base_host: str, *, depth: int = 0) -> dict:
    """Return the parsed fields (dict) to merge into a PageData."""
    soup = BeautifulSoup(html or "", "lxml")
    out: dict = {}
    t = soup.find("title")
    out["title"] = _clean(t.get_text()) if t else None
    def meta(name: str, attr: str = "name"):
        el = soup.find("meta", attrs={attr: re.compile(f"^{re.escape(name)}$", re.I)})
        return _clean(el.get("content"), 500) if el and el.get("content") is not None else None
    out["meta_description"] = meta("description")
    out["robots_meta"] = meta("robots")
    out["viewport"] = meta("viewport")
    out["meta_generator"] = meta("generator")
    canon = soup.find("link", rel=lambda r: r and "canonical" in (r if isinstance(r, list) else [r]))
    out["canonical"] = canon.get("href").strip() if canon and canon.get("href") else None
    html_tag = soup.find("html")
    out["lang"] = html_tag.get("lang") if html_tag else None
    out["og"] = {m["property"].lower(): _clean(m.get("content"), 200) for m in soup.find_all("meta", property=re.compile(r"^og:", re.I)) if m.get("property")}
    out["twitter"] = {m["name"].lower(): _clean(m.get("content"), 200) for m in soup.find_all("meta", attrs={"name": re.compile(r"^twitter:", re.I)})}

    types: list[str] = []
    for s in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except (ValueError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                ty = node.get("@type")
                if isinstance(ty, str):
                    types.append(ty)
                elif isinstance(ty, list):
                    types.extend(str(x) for x in ty)
                stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
            elif isinstance(node, list):
                stack.extend(node)
    out["json_ld_types"] = sorted(set(types))[:20]
    out["has_microdata"] = bool(soup.find(attrs={"itemscope": True}))

    out["headings"] = [{"level": int(h.name[1]), "text": _clean(h.get_text(), 160) or ""} for h in soup.find_all(re.compile(r"^h[1-6]$"))][:80]
    out["h1s"] = [h["text"] for h in out["headings"] if h["level"] == 1]

    images = []
    for img in soup.find_all("img")[:200]:
        src = img.get("src") or img.get("data-src") or ""
        images.append({
            "src": urljoin(url, src) if src else "", "alt": img.get("alt"),
            "width": img.get("width"), "height": img.get("height"), "loading": img.get("loading"),
            "decorative": img.get("role") == "presentation" or img.get("aria-hidden") == "true",
        })
    out["images"] = images

    links, tel, mail, social = [], [], [], []
    header_links = 0
    nav_container = soup.find("nav") or soup.find("header")
    if nav_container:
        header_links = len(nav_container.find_all("a", href=True))
    for a in soup.find_all("a", href=True):
        href = (a["href"] or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        low = href.lower()
        if low.startswith("tel:"):
            tel.append(href[4:60]); continue
        if low.startswith("mailto:"):
            mail.append(href[7:100].split("?")[0]); continue
        absolute, _ = urldefrag(urljoin(url, href))
        sp = urlsplit(absolute)
        if sp.scheme not in ("http", "https"):
            continue
        if any(h in sp.netloc.lower() for h in SOCIAL_HOSTS):
            social.append(absolute[:150])
        links.append({"href": absolute, "text": _clean(a.get_text(), 100) or _clean(a.get("aria-label"), 100) or "",
                      "internal": same_site(sp.hostname or "", base_host)})
    out["links"] = links
    out["tel_links"], out["mailto_links"], out["social_links"] = tel, mail, social[:10]
    out["has_nav"] = bool(soup.find("nav") or soup.find(attrs={"role": "navigation"}))
    out["header_links"] = header_links

    forms = []
    for f in soup.find_all("form"):
        inputs = []
        for i in f.find_all(["input", "textarea", "select"]):
            itype = (i.get("type") or ("textarea" if i.name == "textarea" else i.name)).lower()
            if itype in ("hidden", "submit", "button", "image", "reset"):
                continue
            iid = i.get("id")
            labelled = bool(i.get("aria-label") or i.get("aria-labelledby") or (iid and soup.find("label", attrs={"for": iid})) or i.find_parent("label"))
            inputs.append({"type": itype, "name": i.get("name"), "labelled": labelled, "has_placeholder": bool(i.get("placeholder"))})
        has_submit = bool(f.find(["button"], attrs={"type": re.compile("submit", re.I)}) or f.find("input", attrs={"type": re.compile("^(submit|image)$", re.I)}) or (f.find("button") and not f.find("button", attrs={"type": re.compile("^(button|reset)$", re.I)})))
        text = f.get_text(" ", strip=True).lower()
        kind = "search" if (f.get("role") == "search" or any(x["type"] == "search" for x in inputs)) else \
               "newsletter" if ("subscribe" in text or "newsletter" in text) and len(inputs) <= 2 else \
               "login" if any(x["type"] == "password" for x in inputs) else "enquiry"
        forms.append({"action": f.get("action"), "method": (f.get("method") or "get").lower(), "inputs": inputs,
                      "has_submit": has_submit, "kind": kind, "has_email": any(x["type"] == "email" or "mail" in (x["name"] or "").lower() for x in inputs)})
    out["forms"] = forms

    scripts, inline = [], []
    head = soup.find("head")
    blocking = 0
    for s in soup.find_all("script"):
        src = s.get("src")
        if src:
            scripts.append(urljoin(url, src))
            if head and s.parent == head and not (s.has_attr("async") or s.has_attr("defer") or (s.get("type") or "").lower() == "module"):
                blocking += 1
        else:
            body = (s.string or s.get_text() or "")[:4000]
            if body.strip():
                inline.append(body)
    out["scripts"], out["inline_scripts"], out["head_blocking_scripts"] = scripts, inline[:40], blocking
    out["stylesheets"] = [urljoin(url, l["href"]) for l in soup.find_all("link", rel=lambda r: r and "stylesheet" in (r if isinstance(r, list) else [r]), href=True)]
    out["iframes"] = [urljoin(url, i.get("src")) for i in soup.find_all("iframe", src=True)][:15]

    ctas = []
    for el in soup.find_all(["a", "button"]):
        txt = _clean(el.get_text(), 80) or _clean(el.get("aria-label"), 80) or ""
        if not txt or not CTA_WORDS.search(txt):
            continue
        cls = " ".join(el.get("class") or []).lower()
        ctas.append({"text": txt, "tag": el.name, "styled_button": any(k in cls for k in ("btn", "button", "cta", "primary")) or el.name == "button",
                     "in_header": bool(el.find_parent(["header", "nav"])), "href": el.get("href", "")[:120] if el.name == "a" else ""})
    out["cta_candidates"] = ctas[:25]


    # ---- extra precision facts ----
    mixed = []
    if url.lower().startswith("https://"):
        for tag, attr in (("script", "src"), ("link", "href"), ("img", "src"), ("iframe", "src"), ("source", "src"), ("video", "src"), ("audio", "src")):
            for el in soup.find_all(tag):
                if tag == "link" and not any(r in (el.get("rel") or []) for r in ("stylesheet", "icon", "preload")):
                    continue
                v = (el.get(attr) or "").strip()
                if v.lower().startswith("http://"):
                    mixed.append({"tag": tag, "url": v[:200], "active": tag in ("script", "iframe") or tag == "link"})
    out["mixed_resources"] = mixed[:30]
    empty = []
    for el in soup.find_all(["a", "button"]):
        if el.name == "a" and not el.get("href"):
            continue
        has_name = bool(_clean(el.get_text(), 50)) or el.get("aria-label") or el.get("aria-labelledby") or el.get("title") or \
            el.find("img", alt=lambda v: v and v.strip()) or (el.find("svg") and el.find("svg").find("title")) or el.get("value")
        if not has_name:
            empty.append({"tag": el.name, "href": (el.get("href") or "")[:120]})
    out["empty_links"] = empty[:30]
    out["has_favicon"] = bool(soup.find("link", rel=lambda r: r and any(x in ("icon", "shortcut") for x in (r if isinstance(r, list) else r.split()))))
    out["has_privacy_link"] = any("privacy" in (l["href"] or "").lower() or "privacy" in (l["text"] or "").lower() for l in links)
    out["image_exts"] = [re.sub(r"[?#].*$", "", i["src"]).rsplit(".", 1)[-1].lower() for i in images if i.get("src") and "." in re.sub(r"[?#].*$", "", i["src"]).rsplit("/", 1)[-1]][:100]
    out["details_count"] = len(soup.find_all("details"))

    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    out["text"] = text[:25000]
    out["word_count"] = len(text.split())
    out["address_hint"] = bool(soup.find("address") or ADDRESS_RE.search(text))
    return out


def should_crawl(url: str) -> bool:
    return not urlsplit(url).path.lower().endswith(SKIP_EXT)
