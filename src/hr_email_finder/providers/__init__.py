"""Search and web-fetching providers."""

from hr_email_finder.providers.base import (
    ProviderError,
    SearchHit,
    SearchProvider,
    SearchResponse,
)
from hr_email_finder.providers.freellmapi import FreeLLMAPIProvider
from hr_email_finder.providers.public_http import FetchedPage, PublicWebFetcher

__all__ = [
    "FetchedPage",
    "FreeLLMAPIProvider",
    "ProviderError",
    "PublicWebFetcher",
    "SearchHit",
    "SearchProvider",
    "SearchResponse",
]
