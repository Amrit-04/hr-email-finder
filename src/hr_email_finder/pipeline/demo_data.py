"""Clearly labelled demo data seeder for local UI exploration without live API keys."""

from __future__ import annotations

from hr_email_finder.db.repositories import Repository
from hr_email_finder.models import (
    EmailType,
    OutreachStatus,
    SearchMode,
    SourceRecord,
    VerificationStatus,
)


def seed_demo_data(repo: Repository) -> dict[str, int]:
    """Insert clearly marked [DEMO] sample records for UI preview and testing."""
    ibm = repo.upsert_company(
        name="IBM (Demo)",
        website="https://www.ibm.com",
        domain="ibm.com",
        location="Bengaluru, India",
        evidence={"demo": True},
    )
    thales = repo.upsert_company(
        name="Thales (Demo)",
        website="https://www.thalesgroup.com",
        domain="thalesgroup.com",
        location="Noida, India",
        evidence={"demo": True},
    )

    c1 = repo.upsert_contact(
        company_id=ibm.id,
        name="Ananya Iyer [DEMO]",
        designation="Senior Talent Acquisition Partner",
        department="Talent Acquisition",
        location="Bengaluru, India",
        profile_url="https://www.linkedin.com/in/demo-ananya-iyer",
        email="careers@ibm.com",
        email_type=EmailType.ROLE_INBOX,
        verification_status=VerificationStatus.PUBLICLY_FOUND,
        confidence_score=82,
        confidence_reason=(
            "DEMO SAMPLE • Public recruiting/HR role inbox (+24) • "
            "Official company domain source (+28) • Corporate domain DNS MX verified (+12)"
        ),
        validation_metadata={"demo": True, "syntax_valid": True, "has_mx": True},
        sources=[
            SourceRecord(
                source_url="https://www.ibm.com/in-en/careers",
                source_title="IBM India Careers (Demo Sample)",
                evidence_snippet="Demo sample illustrating an official careers role inbox.",
                discovery_method="demo_seed",
            )
        ],
        is_demo=True,
    )

    c2 = repo.upsert_contact(
        company_id=thales.id,
        name="Rohan Verma [DEMO]",
        designation="Technical Recruiter — Engineering",
        department="Talent Acquisition",
        location="Noida, India",
        profile_url="https://www.linkedin.com/in/demo-rohan-verma",
        email="rohan.verma@thalesgroup.com",
        email_type=EmailType.PATTERN_INFERRED,
        verification_status=VerificationStatus.PATTERN_INFERRED,
        confidence_score=58,
        confidence_reason=(
            "DEMO SAMPLE • Inferred from 2 consistent corporate email examples (+20) • "
            "Capped at 65 because email is pattern-inferred"
        ),
        validation_metadata={"demo": True, "syntax_valid": True, "has_mx": True},
        sources=[
            SourceRecord(
                source_url="https://www.thalesgroup.com/en/india",
                source_title="Thales India Overview (Demo Sample)",
                evidence_snippet=(
                    "Demo sample illustrating a clearly labeled pattern-inferred candidate."
                ),
                discovery_method="demo_seed",
            )
        ],
        is_demo=True,
    )

    repo.save_contact(
        c1.id,
        notes="Demo note: Follow up on Bengaluru backend roles.",
        outreach_status=OutreachStatus.NOT_CONTACTED,
    )
    repo.create_search_history(
        company_name="IBM (Demo)",
        person_name=None,
        search_mode=SearchMode.COMPANY,
        search_parameters={"location": "India", "demo": True},
        results_count=1,
        status="demo",
        contact_ids=[c1.id],
    )
    return {"companies": 2, "contacts": 2, "demo_ids": len([c1.id, c2.id])}
