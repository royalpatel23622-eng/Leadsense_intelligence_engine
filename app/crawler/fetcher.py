"""Safe HTTP fetcher: validated + IP-pinned requests, manual redirects, size/time limits."""
from __future__ import annotations

import asyncio
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.config import Settings
from app.security import UnsafeURLError, assert_public_url

TEXT_TYPES = ("text/", "application/xml", "application/xhtml", "application/json", "application/rss", "application/atom")


@dataclass
class FetchResult:
    url: str
    final_url: str
    status_code: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    content_type: str = ""
    text: str = ""
    size_bytes: int = 0
    elapsed_ms: int = 0
    ttfb_ms: int | None = None
    redirect_chain: list[str] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None
    error_type: str | None = None  # blocked | timeout | connect | tls | too_many_redirects | unsafe | other
    tls_valid: bool | None = None
    content_encoding: str | None = None
    set_cookies: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code is not None and self.status_code < 400

    @property
    def is_html(self) -> bool:
        return "html" in self.content_type or "xhtml" in self.content_type


class Fetcher:
    def __init__(self, settings: Settings, log=None):
        self.s = settings
        self.log = log or (lambda level, msg: None)
        self._clients: dict[bool, httpx.AsyncClient] = {}
        self._last_request: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self.request_count = 0
        self.crawl_delay: float = 0.0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        for c in self._clients.values():
            await c.aclose()
        self._clients.clear()

    def _client(self, verify: bool) -> httpx.AsyncClient:
        if verify not in self._clients:
            self._clients[verify] = httpx.AsyncClient(
                verify=verify,
                follow_redirects=False,
                trust_env=False,
                timeout=httpx.Timeout(self.s.request_timeout_seconds, connect=min(10.0, self.s.request_timeout_seconds)),
                headers={"User-Agent": self.s.user_agent, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5"},
            )
        return self._clients[verify]

    async def _throttle(self, host: str) -> None:
        delay = max(self.s.rate_limit_delay_seconds, self.crawl_delay)
        if delay <= 0:
            return
        async with self._lock:
            last = self._last_request.get(host, 0.0)
            wait = last + delay - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
                self._waited = getattr(self, "_waited", 0.0) + wait
            self._last_request[host] = time.monotonic()

    async def fetch(self, url: str, read_body: bool = True) -> FetchResult:
        """GET `url`, validating every hop. Never raises; errors are reported on the result."""
        start = time.monotonic()
        self._waited = 0.0
        result = FetchResult(url=url, final_url=url)
        current = url
        for hop in range(self.s.max_redirects + 1):
            try:
                target = await assert_public_url(current, self.s.allow_private_networks)
            except UnsafeURLError as exc:
                result.error, result.error_type = str(exc), "unsafe"
                result.final_url = current
                break
            current = target.url
            result.final_url = current
            await self._throttle(target.host)
            resp = await self._request_with_retries(target, result, read_body)
            if resp is None:
                break
            status, headers = resp
            if status in (301, 302, 303, 307, 308) and headers.get("location"):
                nxt = urljoin(current, headers["location"])
                result.redirect_chain.append(nxt)
                if hop >= self.s.max_redirects:
                    result.error, result.error_type = "Too many redirects", "too_many_redirects"
                    break
                current = nxt
                result.text, result.size_bytes = "", 0
                continue
            break
        result.elapsed_ms = max(0, int((time.monotonic() - start - getattr(self, '_waited', 0.0)) * 1000))
        return result

    async def _request_with_retries(self, target, result: FetchResult, read_body: bool):
        last_exc: Exception | None = None
        verify = True
        attempt = 0
        while attempt <= self.s.max_retries:
            try:
                status, headers = await self._single_request(target, result, read_body, verify)
                if status in (502, 503, 504) and attempt < self.s.max_retries:
                    attempt += 1
                    await asyncio.sleep(0.4 * attempt)
                    continue
                result.error = None
                result.error_type = None
                if target.scheme == "https":
                    result.tls_valid = verify
                return status, headers
            except ssl.SSLError as exc:
                last_exc = exc
                if verify:  # retry once without verification just to read the site; flag as invalid TLS
                    verify = False
                    result.tls_valid = False
                    self.log("warning", f"TLS verification failed for {target.host}: {exc}")
                    continue
                break
            except httpx.ConnectError as exc:
                last_exc = exc
                if "CERTIFICATE" in str(exc).upper() or "SSL" in str(exc).upper():
                    if verify:
                        verify = False
                        result.tls_valid = False
                        self.log("warning", f"TLS verification failed for {target.host}: {exc}")
                        continue
                attempt += 1
                await asyncio.sleep(0.4 * attempt)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                attempt += 1
                await asyncio.sleep(0.4 * attempt)
        result.error = f"{type(last_exc).__name__}: {last_exc}" if last_exc else "Request failed"
        name = type(last_exc).__name__.lower() if last_exc else ""
        result.error_type = "timeout" if "timeout" in name else ("tls" if result.tls_valid is False else "connect")
        return None

    async def _single_request(self, target, result: FetchResult, read_body: bool, verify: bool):
        """One pinned request. Connects to the validated IP; Host header and SNI keep the real hostname."""
        ip = target.ips[0]
        parts = urlsplit(target.url)
        ip_host = f"[{ip}]" if ":" in ip else ip
        default_port = 443 if target.scheme == "https" else 80
        netloc = ip_host if target.port == default_port else f"{ip_host}:{target.port}"
        pinned = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
        host_header = target.host if target.port == default_port else f"{target.host}:{target.port}"
        ext = {"sni_hostname": target.host} if target.scheme == "https" else {}
        self.request_count += 1
        t0 = time.monotonic()
        async with self._client(verify).stream("GET", pinned, headers={"Host": host_header}, extensions=ext) as resp:
            result.ttfb_ms = int((time.monotonic() - t0) * 1000)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            result.status_code = resp.status_code
            result.headers = headers
            result.content_type = headers.get("content-type", "").split(";")[0].strip().lower()
            result.content_encoding = headers.get("content-encoding")
            result.set_cookies = resp.headers.get_list("set-cookie")
            is_redirect = resp.status_code in (301, 302, 303, 307, 308)
            wants_body = read_body and not is_redirect and (
                not result.content_type or result.content_type.startswith(TEXT_TYPES) or "xml" in result.content_type
            )
            if wants_body:
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > self.s.max_response_bytes:
                        keep = len(chunk) - (total - self.s.max_response_bytes)
                        chunks.append(chunk[:max(keep, 0)])
                        result.truncated = True
                        total = self.s.max_response_bytes
                        break
                    chunks.append(chunk)
                body = b"".join(chunks)
                result.size_bytes = total
                enc = resp.encoding or "utf-8"
                result.text = body.decode(enc, errors="replace")
            else:
                try:
                    result.size_bytes = int(headers.get("content-length", 0))
                except ValueError:
                    result.size_bytes = 0
            return resp.status_code, headers
