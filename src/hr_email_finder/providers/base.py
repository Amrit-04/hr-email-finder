"""Provider abstraction and shared search types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from hr_email_finder.models import ProviderEngineInfo, ProviderStatusResponse


class SearchHit(BaseModel):
    title: str = ""
    url: str
    content: str = ""
    score: float = 0.0


class SearchResponse(BaseModel):
    query: str
    results: list[SearchHit] = Field(default_factory=list)
    answer: str | None = None
    provider: str = "unknown"
    engine: str = "unknown"
    cached: bool = False


class ProviderError(Exception):
    """Structured error raised by search/LLM providers."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        status_code: int | None = None,
        retry_after_sec: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retry_after_sec = retry_after_sec


class SearchProvider(ABC):
    """Abstract base class so search providers can be swapped cleanly."""

    @abstractmethod
    async def health_check(self) -> ProviderStatusResponse:
        """Return connectivity, engine readiness, and diagnostic message."""

    @abstractmethod
    async def list_engines(self) -> list[ProviderEngineInfo]:
        """List available search engines."""

    @abstractmethod
    async def search(
        self,
        query: str,
        *,
        max_results: int = 8,
        engine: str | None = None,
    ) -> SearchResponse:
        """Execute a web search query."""

    async def extract_contacts_llm(
        self,
        text_blocks: list[dict[str, str]],
        target_company: str,
        target_person: str | None = None,
    ) -> list[dict[str, Any]] | None:
        """Optional structured extraction helper; returns None if unsupported."""
        return None

    async def grounded_search(self, query: str) -> SearchResponse | None:
        """Optional LLM-grounded search fallback; returns None if unsupported."""
        return None
