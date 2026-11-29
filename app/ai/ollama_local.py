"""Ollama provider using the native /api/chat endpoint with JSON-schema structured outputs (`format`)."""
from __future__ import annotations

import httpx

from app.ai.base import AIProvider, AIUnavailable, ProviderStatus
from app.config import Settings


def model_matches(wanted: str, available: list[str]) -> bool:
    w = wanted.strip().lower()
    names = {a.lower() for a in available}
    return w in names or (":" not in w and f"{w}:latest" in names)


class OllamaLocalProvider(AIProvider):
    name = "ollama_local"
    requires_api_key = False

    def __init__(self, settings: Settings, base_url: str | None = None, api_key: str | None = None):
        self.s = settings
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = settings.ollama_model
        self.api_key = api_key if api_key is not None else ""

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _setup_steps(self) -> list[str]:
        return [
            "Install Ollama from https://ollama.com/download and make sure it is running (`ollama serve`).",
            f"Pull the model: `ollama pull {self.model}` (run `ollama list` to see installed models).",
            "If that tag does not exist, pick any installed model and set OLLAMA_MODEL in .env.",
            "The scanner works without AI; you will still get deterministic reports.",
        ]

    async def status(self) -> ProviderStatus:
        st = ProviderStatus(provider=self.name, configured=True, model=self.model)
        try:
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as c:
                r = await c.get(f"{self.base_url}/api/tags", headers=self._headers())
            if r.status_code in (401, 403):
                st.message = f"Ollama rejected the request (HTTP {r.status_code}). Check the API key."
                return st
            r.raise_for_status()
            names = [m.get("name") or m.get("model") or "" for m in r.json().get("models", [])]
            st.reachable, st.available_models = True, [n for n in names if n]
            st.model_available = model_matches(self.model, st.available_models)
            st.message = "Ready" if st.model_available else f"Ollama is running but model '{self.model}' is not installed."
            if not st.model_available:
                st.setup_instructions = self._setup_steps()
        except (httpx.HTTPError, ValueError) as exc:
            st.message = f"Cannot reach Ollama at {self.base_url}: {type(exc).__name__}"
            st.setup_instructions = self._setup_steps()
        return st

    def _body(self, system: str, user: str, schema: dict, repair_note: str | None, with_think: bool) -> dict:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if repair_note:
            messages.append({"role": "user", "content": repair_note})
        body = {"model": self.model, "messages": messages, "stream": False, "format": schema,
                "options": {"temperature": 0, "num_ctx": self.s.ai_num_ctx}}
        if with_think and self.model.lower().startswith("qwen3"):
            body["think"] = False  # avoid long reasoning traces; structured JSON is enough here
        return body

    async def generate_json(self, system: str, user: str, schema: dict, repair_note: str | None = None) -> str:
        timeout = httpx.Timeout(self.s.ai_timeout_seconds, connect=8.0)
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as c:
                r = await c.post(f"{self.base_url}/api/chat", headers=self._headers(), json=self._body(system, user, schema, repair_note, True))
                if r.status_code == 400 and "think" in r.text.lower():
                    r = await c.post(f"{self.base_url}/api/chat", headers=self._headers(), json=self._body(system, user, schema, repair_note, False))
            if r.status_code == 404:
                raise AIUnavailable(f"Model '{self.model}' not found. Run: ollama pull {self.model}")
            if r.status_code in (401, 403):
                raise AIUnavailable(f"Ollama rejected the request (HTTP {r.status_code}); check credentials")
            if r.status_code >= 400:
                raise AIUnavailable(f"Ollama error HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
        except httpx.TimeoutException as exc:
            raise AIUnavailable(f"Ollama timed out after {self.s.ai_timeout_seconds:.0f}s") from exc
        except httpx.HTTPError as exc:
            raise AIUnavailable(f"Cannot reach Ollama: {type(exc).__name__}") from exc
        except ValueError as exc:
            raise AIUnavailable("Ollama returned a non-JSON HTTP response") from exc
        return (data.get("message") or {}).get("content") or ""
