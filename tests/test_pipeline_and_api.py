"""End-to-end tests for discovery pipeline and FastAPI endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from hr_email_finder.app import create_app
from hr_email_finder.config import AppConfig
from hr_email_finder.models import ProviderEngineInfo, ProviderStatusResponse, VerificationStatus
from hr_email_finder.providers.base import SearchHit, SearchProvider, SearchResponse
from hr_email_finder.providers.public_http import FetchedPage, PublicWebFetcher
from hr_email_finder.validation import DnsDomainReport, EmailValidator


class FakeSearchProvider(SearchProvider):
    async def health_check(self) -> ProviderStatusResponse:
        return ProviderStatusResponse(
            provider="FakeFreeLLMAPI",
            configured=True,
            reachable=True,
            healthy=True,
            base_url="http://127.0.0.1:3001",
            model="gemini-2.5-flash",
            selected_engine="tavily-search",
            engines=[
                ProviderEngineInfo(
                    id="tavily-search",
                    name="Tavily Search",
                    provider="tavily",
                    available=True,
                )
            ],
            message="Fake provider ready.",
        )

    async def list_engines(self) -> list[ProviderEngineInfo]:
        return (await self.health_check()).engines

    async def search(
        self,
        query: str,
        *,
        max_results: int = 8,
        engine: str | None = None,
    ) -> SearchResponse:
        q = query.lower()
        if "thales" in q:
            hits = [
                SearchHit(
                    title="Thales Group Official Website",
                    url="https://www.thalesgroup.com",
                    content="Thales in India operates in Noida and Bengaluru.",
                    score=0.95,
                ),
                SearchHit(
                    title="Deepshikha Gupta - Talent Acquisition Specialist - Thales | LinkedIn",
                    url="https://in.linkedin.com/in/deepshikha-gupta-thales",
                    content="Deepshikha Gupta works in Talent Acquisition at Thales India.",
                    score=0.91,
                ),
                SearchHit(
                    title="Thales India Contact Directory",
                    url="https://www.thalesgroup.com/en/countries/asia-pacific/india",
                    content=(
                        "Press & Talent contacts: rachel.green@thalesgroup.com (Rachel Green) "
                        "and david.miller@thalesgroup.com (David Miller)."
                    ),
                    score=0.88,
                ),
            ]
        elif "ibm" in q:
            hits = [
                SearchHit(
                    title="IBM Official Website",
                    url="https://www.ibm.com",
                    content="IBM India offices in Bengaluru, Hyderabad, Pune.",
                    score=0.96,
                ),
                SearchHit(
                    title="Priya Menon - Technical Recruiter - IBM | LinkedIn",
                    url="https://in.linkedin.com/in/priya-menon-ibm",
                    content=(
                        "Technical Recruiter at IBM India hiring software engineers in Bengaluru."
                    ),
                    score=0.90,
                ),
                SearchHit(
                    title="IBM India Careers",
                    url="https://www.ibm.com/in-en/careers",
                    content="Send recruiting inquiries to careers@ibm.com.",
                    score=0.89,
                ),
            ]
        else:
            hits = []

        return SearchResponse(
            query=query,
            results=hits[:max_results],
            provider="tavily",
            engine=engine or "tavily-search",
        )


class FakeWebFetcher(PublicWebFetcher):
    async def fetch(self, url: str) -> FetchedPage | None:
        if "ibm.com" in url:
            return FetchedPage(
                url=url,
                final_url="https://www.ibm.com/in-en/careers",
                title="IBM India Careers",
                text="Join IBM India in Bengaluru. Email careers@ibm.com for hiring.",
                mailto_emails=["careers@ibm.com"],
                allowed_by_robots=True,
            )
        if "thalesgroup.com" in url:
            return FetchedPage(
                url=url,
                final_url="https://www.thalesgroup.com/en/countries/asia-pacific/india",
                title="Thales India",
                text=(
                    "Thales India offices. Contacts: "
                    "rachel.green@thalesgroup.com, david.miller@thalesgroup.com."
                ),
                mailto_emails=[],
                allowed_by_robots=True,
            )
        return None


def _fake_dns(domain: str) -> DnsDomainReport:
    return DnsDomainReport(
        domain=domain,
        domain_exists=True,
        has_mx=True,
        mx_hosts=[f"mx.{domain}"],
    )


def _create_test_client(tmp_path) -> TestClient:  # type: ignore[no-untyped-def]
    cfg = AppConfig(
        HR_FINDER_DB_PATH=tmp_path / "app.db",
        FREELLMAPI_API_KEY="super-secret-api-key-9999",
    )
    app = create_app(
        config=cfg,
        db_path=tmp_path / "app.db",
        provider=FakeSearchProvider(),
        validator=EmailValidator(dns_lookup=_fake_dns),
        fetcher=FakeWebFetcher(),
    )
    return TestClient(app)


def test_person_and_company_workflows_and_api_endpoints(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with _create_test_client(tmp_path) as client:
        # Health & provider status
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        ps = client.get("/api/providers/status")
        assert ps.status_code == 200
        assert ps.json()["healthy"] is True

        # Settings never leak raw API key
        settings_resp = client.get("/api/settings")
        assert settings_resp.status_code == 200
        s_json = settings_resp.json()
        assert s_json["has_api_key"] is True
        assert "super-secret-api-key-9999" not in settings_resp.text

        # Workflow A: Thales + Deepshikha Gupta
        res_person = client.post(
            "/api/search/person",
            json={"company_name": "Thales", "person_name": "Deepshikha Gupta"},
        )
        assert res_person.status_code == 200
        data_a = res_person.json()
        assert data_a["company"]["domain"] == "thalesgroup.com"
        person_contacts = [c for c in data_a["contacts"] if c["name"] == "Deepshikha Gupta"]
        assert len(person_contacts) == 1
        dg = person_contacts[0]
        assert dg["email"] == "deepshikha.gupta@thalesgroup.com"
        assert dg["verification_status"] == VerificationStatus.PATTERN_INFERRED.value
        assert dg["confidence_score"] <= 65
        assert dg["profile_url"] == "https://in.linkedin.com/in/deepshikha-gupta-thales"

        # Workflow B: IBM recruiters + role inbox
        res_company = client.post(
            "/api/search/company",
            json={"company_name": "IBM"},
        )
        assert res_company.status_code == 200
        data_b = res_company.json()
        assert data_b["company"]["domain"] == "ibm.com"
        emails_b = {c["email"]: c for c in data_b["contacts"]}
        assert "careers@ibm.com" in emails_b
        assert (
            emails_b["careers@ibm.com"]["verification_status"]
            == VerificationStatus.PUBLICLY_FOUND.value
        )
        assert any(c["name"] == "Priya Menon" for c in data_b["contacts"])

        # Save, patch notes, export CSV, history check
        target_id = dg["id"]
        save_r = client.post(
            f"/api/contacts/{target_id}/save",
            json={"notes": "Applied for Embedded role", "outreach_status": "Contacted"},
        )
        assert save_r.status_code == 200
        assert save_r.json()["is_saved"] is True

        patch_r = client.patch(
            f"/api/contacts/{target_id}",
            json={"outreach_status": "Replied", "follow_up_date": "2026-12-20"},
        )
        assert patch_r.status_code == 200
        assert patch_r.json()["saved_info"]["outreach_status"] == "Replied"

        csv_r = client.get("/api/export/csv?saved_only=true")
        assert csv_r.status_code == 200
        assert "deepshikha.gupta@thalesgroup.com" in csv_r.text

        hist_r = client.get("/api/search/history")
        assert hist_r.status_code == 200
        assert len(hist_r.json()) == 2

        # Dashboard HTML pages render cleanly and never leak secret key
        for path in ("/", "/find", "/saved", "/history", "/settings"):
            page = client.get(path)
            assert page.status_code == 200
            assert "super-secret-api-key-9999" not in page.text
