"""Tests for SQLite migrations and duplicate prevention."""

from __future__ import annotations

from pathlib import Path

from hr_email_finder.db import CURRENT_SCHEMA_VERSION, Database, Repository, run_migrations
from hr_email_finder.db.migrations import get_schema_version
from hr_email_finder.models import EmailType, SourceRecord, VerificationStatus


def test_migrations_apply_and_are_idempotent(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    db = Database(db_file)
    try:
        applied_first = run_migrations(db)
        assert applied_first == [1, 2]
        assert get_schema_version(db) == CURRENT_SCHEMA_VERSION

        applied_second = run_migrations(db)
        assert applied_second == []
        assert get_schema_version(db) == CURRENT_SCHEMA_VERSION

        tables = {
            r["name"]
            for r in db.fetchall("SELECT name FROM sqlite_master WHERE type='table';")
        }
        assert {
            "companies",
            "contacts",
            "sources",
            "search_history",
            "saved_contacts",
            "provider_usage",
            "search_cache",
            "app_settings",
        }.issubset(tables)
    finally:
        db.close()


def test_company_and_contact_deduplication_preserves_distinct_people() -> None:
    db = Database(":memory:")
    run_migrations(db)
    repo = Repository(db)
    try:
        c1 = repo.upsert_company(name="Thales", domain="thalesgroup.com", location="India")
        c2 = repo.upsert_company(name="Thales Group", domain="thalesgroup.com")
        assert c1.id == c2.id

        # Distinct company with similar name but different domain must NOT merge
        c3 = repo.upsert_company(name="Thales Consulting", domain="thalesconsulting.example")
        assert c3.id != c1.id

        # Two different people sharing corporate domain and similar first name stay separate
        p1 = repo.upsert_contact(
            company_id=c1.id,
            name="Rahul Sharma",
            designation="Talent Acquisition Partner",
            email="rahul.sharma@thalesgroup.com",
            email_type=EmailType.PUBLIC_OFFICIAL,
            verification_status=VerificationStatus.PUBLICLY_FOUND,
            confidence_score=85,
            sources=[
                SourceRecord(
                    source_url="https://www.thalesgroup.com/team",
                    discovery_method="official_website",
                )
            ],
        )
        p2 = repo.upsert_contact(
            company_id=c1.id,
            name="Rahul Verma",
            designation="Technical Recruiter",
            email="rahul.verma@thalesgroup.com",
            email_type=EmailType.PUBLIC_OFFICIAL,
            verification_status=VerificationStatus.PUBLICLY_FOUND,
            confidence_score=80,
        )
        assert p1.id != p2.id

        # Same person enriched with public email upgrades inferred record cleanly
        inferred = repo.upsert_contact(
            company_id=c1.id,
            name="Priya Nair",
            designation="HR Manager",
            email="priya.nair@thalesgroup.com",
            email_type=EmailType.PATTERN_INFERRED,
            verification_status=VerificationStatus.PATTERN_INFERRED,
            confidence_score=55,
        )
        upgraded = repo.upsert_contact(
            company_id=c1.id,
            name="Priya Nair",
            designation="Senior HR Manager",
            email="priya.nair@thalesgroup.com",
            email_type=EmailType.PUBLIC_OFFICIAL,
            verification_status=VerificationStatus.PUBLICLY_FOUND,
            confidence_score=90,
        )
        assert upgraded.id == inferred.id
        assert upgraded.verification_status == VerificationStatus.PUBLICLY_FOUND
        assert upgraded.confidence_score == 90
    finally:
        db.close()
