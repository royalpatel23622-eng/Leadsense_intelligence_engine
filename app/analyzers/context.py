"""Shared data container passed from the crawler to every analyzer."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.crawler.discovery import RobotsInfo, SitemapInfo
from app.crawler.parser import PageData


@dataclass
class SiteContext:
    input_url: str
    final_url: str = ""
    pages: list[PageData] = field(default_factory=list)
    robots: RobotsInfo | None = None
    sitemap: SitemapInfo | None = None
    link_checks: list[dict] = field(default_factory=list)  # {"url","status","error","sources":[...]}
    resource_checks: list[dict] = field(default_factory=list)  # {"url","kind","size_bytes","status","encoding"}
    browser: dict = field(default_factory=dict)  # url -> BrowserResult
    browser_note: str | None = None
    lighthouse: dict | None = None
    https_in_use: bool = False
    http_redirects_to_https: bool | None = None
    tls_valid: bool | None = None
    blocked_by_robots: bool = False
    skipped_by_robots: list[str] = field(default_factory=list)
    unreachable: bool = False
    fetch_error: str | None = None
    homepage_headers: dict = field(default_factory=dict)
    discovered_not_crawled: int = 0
    homepage_cookies: list[str] = field(default_factory=list)
    not_found_probe: dict | None = None  # {url,status,final_url,has_nav_links}
    host_variant_probe: dict | None = None  # {url,status,final_url,identical_host}
    favicon_status: dict | None = None
    business: dict | None = None
    feature_inventory: dict | None = None
    technologies: list[dict] = field(default_factory=list)  # filled by the technology analyzer

    @property
    def host(self) -> str:
        return (urlsplit(self.final_url or self.input_url).hostname or "").lower()

    @property
    def homepage(self) -> PageData | None:
        return next((p for p in self.pages if p.page_type == "home" and p.ok), None) or (self.pages[0] if self.pages else None)

    @property
    def html_pages(self) -> list[PageData]:
        """Successfully fetched pages that returned HTML we parsed."""
        return [p for p in self.pages if p.ok and p.html]
