"""Respectful public web page fetcher honoring robots.txt and rate limits."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from hr_email_finder.providers.rate_limiter import AsyncRateLimiter

logger = logging.getLogger(__name__)

_BLOCKED_DIRECT_HOSTS = {
    "linkedin.com",
    "www.linkedin.com",
    "in.linkedin.com",
    "facebook.com",
    "www.facebook.com",
    "instagram.com",
    "www.instagram.com",
    "x.com",
    "twitter.com",
}

USER_AGENT = "HREmailFinder/0.1 (+https://github.com/Amrit-04/hr-email-finder; local-research)"
MAX_CONTENT_BYTES = 1_500_000


@dataclass
class FetchedPage:
    url: str
    final_url: str
    title: str
    text: str
    mailto_emails: list[str] = field(default_factory=list)
    allowed_by_robots: bool = True
    error: str | None = None


class PublicWebFetcher:
    """Fetches public HTML pages while respecting robots.txt and skipping social auth walls."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_sec: float = 10.0,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self._external_client = client
        self._timeout_sec = timeout_sec
        self._rate_limiter = rate_limiter or AsyncRateLimiter(requests_per_second=2.0)
        self._robots_cache: dict[str, RobotFileParser | None] = {}

    def is_host_allowed_for_direct_fetch(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return False
        host = (parsed.hostname or "").lower()
        if not host:
            return False
        return not (
            host in _BLOCKED_DIRECT_HOSTS
            or any(host.endswith(f".{blocked}") for blocked in _BLOCKED_DIRECT_HOSTS)
        )

    async def _check_robots(self, client: httpx.AsyncClient, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._robots_cache:
            rp = self._robots_cache[origin]
            return True if rp is None else rp.can_fetch(USER_AGENT, url)

        robots_url = f"{origin}/robots.txt"
        rp = RobotFileParser()
        try:
            resp = await client.get(
                robots_url,
                headers={"User-Agent": USER_AGENT},
                timeout=4.0,
            )
            if resp.status_code == 200 and resp.text:
                rp.parse(resp.text.splitlines())
                self._robots_cache[origin] = rp
                return rp.can_fetch(USER_AGENT, url)
        except Exception:
            pass
        self._robots_cache[origin] = None
        return True

    async def fetch(self, url: str) -> FetchedPage | None:
        if not self.is_host_allowed_for_direct_fetch(url):
            return None

        parsed = urlparse(url)
        host = (parsed.hostname or "default").lower()
        await self._rate_limiter.acquire(f"web:{host}")

        if self._external_client is not None:
            return await self._fetch_with_client(self._external_client, url)

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout_sec),
            follow_redirects=True,
            max_redirects=4,
        ) as client:
            return await self._fetch_with_client(client, url)

    async def _fetch_with_client(
        self, client: httpx.AsyncClient, url: str
    ) -> FetchedPage | None:
        try:
            allowed = await self._check_robots(client, url)
            if not allowed:
                return FetchedPage(
                    url=url,
                    final_url=url,
                    title="",
                    text="",
                    allowed_by_robots=False,
                    error="Disallowed by robots.txt",
                )

            resp = await client.get(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
                },
            )
            if resp.status_code >= 400:
                return None

            content_type = resp.headers.get("content-type", "").lower()
            if "html" not in content_type and "text/plain" not in content_type:
                return None

            raw_bytes = resp.content[:MAX_CONTENT_BYTES]
            html = raw_bytes.decode(resp.encoding or "utf-8", errors="replace")

            soup = BeautifulSoup(html, "html.parser")
            mailto_emails: list[str] = []
            for a_tag in soup.find_all("a", href=True):
                href = str(a_tag["href"]).strip()
                if href.lower().startswith("mailto:"):
                    addr = href[7:].split("?")[0].strip().lower()
                    if addr and "@" in addr:
                        mailto_emails.append(addr)

            for tag in soup(["script", "style", "noscript", "svg"]):
                tag.decompose()

            title = soup.title.string.strip() if soup.title and soup.title.string else ""
            text = " ".join(soup.get_text(" ", strip=True).split())

            return FetchedPage(
                url=url,
                final_url=str(resp.url),
                title=title[:300],
                text=text[:40000],
                mailto_emails=list(dict.fromkeys(mailto_emails)),
                allowed_by_robots=True,
            )
        except Exception as exc:
            logger.debug("Skipping %s: %s", url, exc)
            return None
