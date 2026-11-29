"""Central configuration, read from environment variables / .env (no extra dependency)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _b(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in {"1", "true", "yes", "on"}


def _i(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    # AI
    ai_provider: str = "ollama_local"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3.5:4b"
    ollama_cloud_url: str = "https://ollama.com"
    ollama_api_key: str = ""
    ai_timeout_seconds: float = 180.0
    ai_num_ctx: int = 8192
    # Storage
    database_url: str = "sqlite:///./data/websignal.db"
    # Crawler
    max_pages: int = 10
    max_depth: int = 2
    request_timeout_seconds: float = 15.0
    max_retries: int = 2
    rate_limit_delay_seconds: float = 0.5
    max_response_bytes: int = 2_000_000
    max_redirects: int = 5
    max_link_checks: int = 30
    respect_robots: bool = True
    user_agent: str = "WebSignalBot/1.0 (+public website analysis; respects robots.txt)"
    # Browser
    use_browser: bool = True
    enable_lighthouse: bool = False
    browser_timeout_seconds: float = 25.0
    # Security
    allow_private_networks: bool = False
    screenshots_dir: str = str(ROOT / "data" / "screenshots")
    # Server
    max_concurrent_scans: int = 2
    host: str = "127.0.0.1"
    port: int = 8000


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    d = Settings()
    return Settings(
        ai_provider=os.environ.get("AI_PROVIDER", d.ai_provider).strip().lower(),
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", d.ollama_base_url).rstrip("/"),
        ollama_model=os.environ.get("OLLAMA_MODEL", d.ollama_model).strip(),
        ollama_cloud_url=os.environ.get("OLLAMA_CLOUD_URL", d.ollama_cloud_url).rstrip("/"),
        ollama_api_key=os.environ.get("OLLAMA_API_KEY", ""),
        ai_timeout_seconds=_f("AI_TIMEOUT_SECONDS", d.ai_timeout_seconds),
        ai_num_ctx=_i("AI_NUM_CTX", d.ai_num_ctx),
        database_url=os.environ.get("DATABASE_URL", d.database_url),
        max_pages=max(1, min(_i("MAX_PAGES", d.max_pages), 50)),
        max_depth=max(0, min(_i("MAX_DEPTH", d.max_depth), 5)),
        request_timeout_seconds=_f("REQUEST_TIMEOUT_SECONDS", d.request_timeout_seconds),
        max_retries=max(0, min(_i("MAX_RETRIES", d.max_retries), 5)),
        rate_limit_delay_seconds=max(0.0, _f("RATE_LIMIT_DELAY_SECONDS", d.rate_limit_delay_seconds)),
        max_response_bytes=_i("MAX_RESPONSE_BYTES", d.max_response_bytes),
        max_redirects=max(0, min(_i("MAX_REDIRECTS", d.max_redirects), 10)),
        max_link_checks=_i("MAX_LINK_CHECKS", d.max_link_checks),
        respect_robots=_b("RESPECT_ROBOTS", d.respect_robots),
        user_agent=os.environ.get("USER_AGENT", d.user_agent),
        use_browser=_b("USE_BROWSER", d.use_browser),
        enable_lighthouse=_b("ENABLE_LIGHTHOUSE", d.enable_lighthouse),
        allow_private_networks=_b("ALLOW_PRIVATE_NETWORKS", d.allow_private_networks),
        max_concurrent_scans=max(1, _i("MAX_CONCURRENT_SCANS", d.max_concurrent_scans)),
        screenshots_dir=os.environ.get("SCREENSHOTS_DIR", d.screenshots_dir),
        host=os.environ.get("HOST", d.host),
        port=_i("PORT", d.port),
    )


@lru_cache
def get_settings() -> Settings:
    return load_settings()
