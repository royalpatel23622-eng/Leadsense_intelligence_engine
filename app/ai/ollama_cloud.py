"""Ollama Cloud provider: the same native API served at https://ollama.com with a Bearer API key."""
from __future__ import annotations

from app.ai.base import ProviderStatus
from app.ai.ollama_local import OllamaLocalProvider
from app.config import Settings


class OllamaCloudProvider(OllamaLocalProvider):
    name = "ollama_cloud"
    requires_api_key = True

    def __init__(self, settings: Settings):
        super().__init__(settings, base_url=settings.ollama_cloud_url, api_key=settings.ollama_api_key)

    def _setup_steps(self) -> list[str]:
        return [
            "Create an API key at https://ollama.com/settings/keys and set OLLAMA_API_KEY in .env.",
            "Choose a model that is available on Ollama Cloud and set OLLAMA_MODEL (see https://ollama.com/search?c=cloud).",
            "Note: scan findings (not raw pages) are sent to a third-party service when this provider is enabled.",
        ]

    async def status(self) -> ProviderStatus:
        if not self.api_key:
            return ProviderStatus(provider=self.name, configured=False, model=self.model, message="OLLAMA_API_KEY is not set.",
                                  setup_instructions=self._setup_steps())
        return await super().status()
