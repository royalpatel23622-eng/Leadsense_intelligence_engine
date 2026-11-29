"""SSRF protection: URL validation, DNS resolution checks and IP classification.

Every URL the crawler or browser touches (including redirect targets and browser
subresources) must pass `assert_public_url`. The fetcher then *pins* the connection to
the validated IP, so a DNS answer cannot change between validation and connection.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = {"http", "https"}


class UnsafeURLError(ValueError):
    """Raised when a URL is malformed or points somewhere we must not connect to."""


@dataclass(frozen=True)
class ValidatedTarget:
    url: str
    scheme: str
    host: str
    port: int
    ips: tuple[str, ...]


def normalize_url(raw: str) -> str:
    """Normalise user input into an absolute http(s) URL or raise UnsafeURLError."""
    if raw is None:
        raise UnsafeURLError("URL is required")
    raw = raw.strip()
    if not raw or len(raw) > 2048:
        raise UnsafeURLError("URL is empty or too long")
    if any(ord(c) < 32 or c in " \\" for c in raw):
        raise UnsafeURLError("URL contains illegal characters")
    if "://" not in raw:
        if raw.lower().startswith(("javascript:", "data:", "file:", "mailto:", "tel:", "ftp:", "gopher:")):
            raise UnsafeURLError("Only http and https URLs are allowed")
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise UnsafeURLError(f"Invalid URL: {exc}") from exc
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UnsafeURLError("Only http and https URLs are allowed")
    if not parts.hostname:
        raise UnsafeURLError("URL has no hostname")
    if parts.username or parts.password:
        raise UnsafeURLError("URLs containing credentials are not allowed")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("Invalid port") from exc
    host = parts.hostname.lower().rstrip(".")
    try:
        host_idna = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise UnsafeURLError("Invalid hostname") from exc
    netloc = f"[{host_idna}]" if ":" in host_idna else host_idna
    if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
        netloc += f":{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def is_blocked_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for anything that is not a normal public unicast address."""
    addr = ipaddress.ip_address(ip) if isinstance(ip, str) else ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return is_blocked_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None and is_blocked_ip(addr.sixtofour):
            return True
        if addr.teredo is not None:
            return True
    return (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def resolve_host(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve hostname '{host}'") from exc
    ips: list[str] = []
    for info in infos:
        ip = info[4][0].split("%")[0]
        if ip not in ips:
            ips.append(ip)
    if not ips:
        raise UnsafeURLError(f"Hostname '{host}' has no addresses")
    return ips


async def assert_public_url(url: str, allow_private: bool = False) -> ValidatedTarget:
    """Validate scheme/host/DNS. Raises UnsafeURLError if the target is not safe to contact."""
    normalized = normalize_url(url)
    parts = urlsplit(normalized)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    lowered = host.lower()
    if not allow_private and (lowered == "localhost" or lowered.endswith((".localhost", ".local", ".internal"))):
        raise UnsafeURLError("Local hostnames are not allowed")
    try:
        literal = ipaddress.ip_address(host)
        ips = [str(literal)]
    except ValueError:
        ips = await resolve_host(host, port)
    if not allow_private:
        for ip in ips:
            if is_blocked_ip(ip):
                raise UnsafeURLError("Target resolves to a private, loopback, link-local or reserved address")
    return ValidatedTarget(url=normalized, scheme=parts.scheme, host=host, port=port, ips=tuple(ips))
