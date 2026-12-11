"""Tests for FreeLLMAPI provider, caching, error handling, and missing config."""

from __future__ import annotations

import httpx
import pytest
import respx

from hr_email_finder.config import AppConfig
from hr_email_finder.db import Database, Repository, run_migrations
from hr_email_finder.models import SettingsPayload
from hr_email_finder.providers import FreeLLMAPIProvider, ProviderError


def _setup_repo() -> tuple[Database, Repository]:
    db = Database(":memory:")
    run_migrations(db)
    return db, Repository(db)


async def test_missing_provider_config_reports_gracefully() -> None:
    db, repo = _setup_repo()
    try:
        cfg = AppConfig(FREELLMAPI_BASE_URL="", FREELLMAPI_API_KEY="")
        provider = FreeLLMAPIProvider(repo, base_config=cfg)
        status = await provider.health_check()
        assert status.configured is False
        assert status.healthy is False
        assert "not set" in status.message.lower()
    finally:
        db.close()


@respx.mock
async def test_search_caching_and_engines_status() -> None:
    db, repo = _setup_repo()
    try:
        cfg = AppConfig(
            FREELLMAPI_BASE_URL="http://127.0.0.1:3001",
            FREELLMAPI_API_KEY="freellmapi-test-key",
            HR_FINDER_RATE_LIMIT_RPS=100.0,
        )
        respx.get("http://127.0.0.1:3001/v1/search/engines").mock(
            return_value=httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {
                            "id": "tavily-search",
                            "object": "search_engine",
                            "provider": "tavily",
                            "name": "Tavily Search",
                            "available": True,
                        }
                    ],
                },
            )
        )
        respx.get("http://127.0.0.1:3001/v1/models?available=true").mock(
            return_value=httpx.Response(200, json={"data": [{"id": "gemini-2.5-flash"}]})
        )
        search_route = respx.post("http://127.0.0.1:3001/v1/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "query": "IBM Talent Acquisition India",
                    "provider": "tavily",
                    "engine": "tavily-search",
                    "results": [
                        {
                            "title": "IBM Careers India",
                            "url": "https://www.ibm.com/in-en/careers",
                            "content": "Contact careers@ibm.com for India hiring.",
                            "score": 0.92,
                        }
                    ],
                },
            )
        )

        provider = FreeLLMAPIProvider(repo, base_config=cfg)
        status = await provider.health_check()
        assert status.healthy is True
        assert status.engines[0].id == "tavily-search"

        first = await provider.search("IBM Talent Acquisition India", max_results=5)
        assert first.cached is False
        assert len(first.results) == 1
        assert search_route.call_count == 1

        # Second identical call hits SQLite cache without calling FreeLLMAPI again
        second = await provider.search("IBM Talent Acquisition India", max_results=5)
        assert second.cached is True
        assert second.results[0].url == "https://www.ibm.com/in-en/careers"
        assert search_route.call_count == 1
    finally:
        db.close()


@respx.mock
async def test_provider_rate_limit_and_auth_failures() -> None:
    db, repo = _setup_repo()
    try:
        cfg = AppConfig(
            FREELLMAPI_BASE_URL="http://127.0.0.1:3001",
            FREELLMAPI_API_KEY="bad-key",
            HR_FINDER_RATE_LIMIT_RPS=100.0,
        )
        respx.post("http://127.0.0.1:3001/v1/search").mock(
            return_value=httpx.Response(
                429,
                headers={"Retry-After": "0"},
                json={"error": {"message": "Quota exceeded"}},
            )
        )
        provider = FreeLLMAPIProvider(repo, base_config=cfg)
        with pytest.raises(ProviderError) as exc_info:
            await provider.search("Thales HR India")
        assert exc_info.value.code == "rate_limited"

        repo.save_settings(
            SettingsPayload(
                freellmapi_base_url="http://127.0.0.1:3001", freellmapi_api_key="wrong"
            ),
            cfg,
        )
        respx.get("http://127.0.0.1:3001/v1/search/engines").mock(
            return_value=httpx.Response(401, json={"error": {"message": "Invalid key"}})
        )
        status = await provider.health_check()
        assert status.healthy is False
        assert "auth" in status.message.lower()
    finally:
        db.close()
