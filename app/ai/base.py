"""Replaceable AI provider interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class AIProviderError(Exception):
    pass


class AIUnavailable(AIProviderError):
    """Server down, model missing, auth failure, timeout."""


class AIInvalidResponse(AIProviderError):
    """Model answered but not with valid, schema-conforming JSON."""


@dataclass
class ProviderStatus:
    provider: str
    configured: bool
    reachable: bool = False
    model: str = ""
    model_available: bool = False
    available_models: list[str] = field(default_factory=list)
    message: str = ""
    setup_instructions: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.configured and self.reachable and self.model_available

    def to_dict(self) -> dict:
        return {"provider": self.provider, "configured": self.configured, "reachable": self.reachable, "model": self.model,
                "model_available": self.model_available, "available_models": self.available_models[:30], "ready": self.ready,
                "message": self.message, "setup_instructions": self.setup_instructions}


class AIProvider(ABC):
    name: str = "base"
    model: str = ""

    @abstractmethod
    async def status(self) -> ProviderStatus:
        """Check connectivity and model availability. Must not raise."""

    @abstractmethod
    async def generate_json(self, system: str, user: str, schema: dict, repair_note: str | None = None) -> str:
        """Return the model's raw JSON text constrained to `schema`. Raise AIUnavailable on infrastructure problems."""
