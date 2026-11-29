"""robots.txt, sitemap.xml and internal-page prioritisation."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree as ET

from app.crawler.fetcher import Fetcher
from app.crawler.parser import should_crawl, same_site


@dataclass
class RobotsInfo:
    url: str
    exists: bool = False
    status_code: int | None = None
    error: str | None = None
    text: str = ""
    sitemaps: list[str] = field(default_factory=list)
    crawl_delay: float | None = None
    disallow_all: bool = False
    blocks_wildcard_agent_fully: bool = False
    has_sitemap_directive: bool = False
    parser: RobotFileParser | None = None
    issues: list[str] = field(default_factory=list)

    def allowed(self, user_agent: str, url: str) -> bool:
        if not self.parser or not self.exists:
            return True
        return self.parser.can_fetch(user_agent, url)


@dataclass
class SitemapInfo:
    exists: bool = False
    url: str | None = None
    status_code: int | None = None
    urls: list[str] = field(default_factory=list)
    error: str | None = None
    checked: list[str] = field(default_factory=list)


async def load_robots(fetcher: Fetcher, origin: str) -> RobotsInfo:
    robots_url = urljoin(origin, "/robots.txt")
    info = RobotsInfo(url=robots_url)
    res = await fetcher.fetch(robots_url)
    info.status_code = res.status_code
    if res.error:
        info.error = res.error
        return info
    if res.status_code != 200 or res.is_html:  # html at /robots.txt is almost always a soft-404
        info.exists = False
        return info
    info.exists = True
    info.text = res.text[:100_000]
    rp = RobotFileParser()
    rp.parse(info.text.splitlines())
    info.parser = rp
    info.sitemaps = [m.group(1).strip() for m in re.finditer(r"(?im)^\s*sitemap:\s*(\S+)", info.text)]
    info.has_sitemap_directive = bool(info.sitemaps)
    # Does the wildcard agent get "Disallow: /"? (proper robots group handling)
    group_star, agents, seen_rule = False, [], False
    for raw in info.text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = [x.strip() for x in line.split(":", 1)]
        k = k.lower()
        if k == "user-agent":
            if seen_rule:
                agents, seen_rule = [], False
            agents.append(v.lower())
        elif k in ("disallow", "allow"):
            seen_rule = True
            if k == "disallow" and v == "/" and "*" in agents:
                group_star = True
    info.blocks_wildcard_agent_fully = group_star
    info.disallow_all = group_star
    delay = rp.crawl_delay(fetcher.s.user_agent) or rp.crawl_delay("*")
    if delay:
        try:
            info.crawl_delay = float(delay)
        except (TypeError, ValueError):
            pass
    if info.disallow_all:
        info.issues.append("robots.txt contains 'Disallow: /' for all user agents")
    if not info.has_sitemap_directive:
        info.issues.append("robots.txt does not reference a sitemap")
    return info


def _parse_sitemap_xml(text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemap_urls)."""
    pages, children = [], []
    try:
        root = ET.fromstring(text.encode("utf-8", errors="ignore"))
    except ET.ParseError:
        return pages, children
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "loc" and el.text:
            loc = el.text.strip()
            children.append(loc) if root.tag.split("}")[-1] == "sitemapindex" else pages.append(loc)
    return pages, children


async def load_sitemap(fetcher: Fetcher, origin: str, robots: RobotsInfo, base_host: str, limit: int = 200) -> SitemapInfo:
    info = SitemapInfo()
    candidates = list(dict.fromkeys(robots.sitemaps + [urljoin(origin, "/sitemap.xml")]))[:4]
    for cand in candidates:
        if not same_site(urlsplit(cand).hostname or "", base_host):
            continue
        info.checked.append(cand)
        res = await fetcher.fetch(cand)
        if res.error or res.status_code != 200 or res.is_html:
            info.status_code = info.status_code or res.status_code
            continue
        pages, children = _parse_sitemap_xml(res.text)
        if not pages and not children:
            continue
        info.exists, info.url, info.status_code = True, cand, res.status_code
        for child in children[:3]:  # sitemap index: read first few children
            if not same_site(urlsplit(child).hostname or "", base_host):
                continue
            cres = await fetcher.fetch(child)
            if cres.status_code == 200 and not cres.is_html:
                p2, _ = _parse_sitemap_xml(cres.text)
                pages.extend(p2)
        info.urls = [u for u in dict.fromkeys(pages) if same_site(urlsplit(u).hostname or "", base_host)][:limit]
        return info
    if info.checked and not info.exists:
        info.error = "No valid sitemap found"
    return info


PRIORITY_KEYWORDS = [
    (("contact", "enquiry", "inquiry", "get-in-touch", "quote"), 95),
    (("service", "solution", "what-we-do", "treatment", "practice"), 90),
    (("product", "shop", "store", "collection", "listing", "propert"), 85),
    (("about", "company", "team", "story"), 80),
    (("pricing", "plans", "book", "appointment"), 75),
    (("blog", "news", "article"), 40),
]
LOW_PRIORITY = ("privacy", "terms", "cookie", "login", "signin", "cart", "checkout", "account", "wp-admin", "tag/", "category/", "author/", "?replytocom", "/feed")


def priority_score(url: str, depth: int) -> float:
    sp = urlsplit(url)
    path = (sp.path + ("?" + sp.query if sp.query else "")).lower()
    if path in ("", "/"):
        return 100
    score = 50.0
    for words, val in PRIORITY_KEYWORDS:
        if any(w in path for w in words):
            score = val
            break
    if any(w in path for w in LOW_PRIORITY):
        score -= 30
    if sp.query:
        score -= 10
    score -= depth * 5 + path.count("/") * 2
    return score


def rank_candidates(candidates: list[tuple[str, int]]) -> list[tuple[str, int]]:
    return sorted(candidates, key=lambda c: -priority_score(c[0], c[1]))


def eligible(url: str) -> bool:
    return should_crawl(url)
