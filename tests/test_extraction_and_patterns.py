"""Tests for email extraction, pattern inference, and contact parsing."""

from __future__ import annotations

from hr_email_finder.extraction import (
    detect_domain_pattern,
    extract_emails,
    infer_email_for_person,
    is_placeholder_email,
    is_plausible_person_name,
    parse_search_hit_for_contacts,
)


def test_extract_emails_filters_personal_assets_and_handles_obfuscation() -> None:
    text = (
        "Contact careers@thalesgroup.com or deepshikha.gupta [at] thalesgroup [dot] com. "
        "Ignore logo@2x.png, noreply@thalesgroup.com, user@gmail.com, demo@example.com, "
        "or@www.nasdaq.com, and first.last@nasdaq.commost."
    )
    emails = extract_emails(text, include_obfuscated=True, exclude_personal=True)
    assert emails == [
        "careers@thalesgroup.com",
        "deepshikha.gupta@thalesgroup.com",
    ]
    assert is_placeholder_email("jane.doe@nasdaq.com") is True


def test_pattern_inference_requires_examples_and_real_surname() -> None:
    examples = [
        ("rachel.green@thalesgroup.com", "Rachel Green"),
        ("david.miller@thalesgroup.com", "David Miller"),
    ]
    detected = detect_domain_pattern("thalesgroup.com", examples)
    assert detected is not None
    assert detected.pattern == "first.last"
    assert len(detected.supporting_examples) == 2

    inferred = infer_email_for_person("Deepshikha Gupta", "thalesgroup.com", examples)
    assert inferred is not None
    assert inferred.email == "deepshikha.gupta@thalesgroup.com"
    assert inferred.is_generic is False

    # Do not fabricate first.last from 1-letter initials like "Chaitra P V"
    initials_only = infer_email_for_person("Chaitra P V", "thalesgroup.com", examples)
    assert initials_only is None

    # Never fabricates when no supporting examples exist and allow_generic=False
    no_examples = infer_email_for_person("Deepshikha Gupta", "thalesgroup.com", [])
    assert no_examples is None


def test_parse_search_hit_rejects_tickers_job_titles_and_extracts_linkedin_role() -> None:
    # Real LinkedIn snippet where title ends with "- Nasdaq - LinkedIn"
    real = parse_search_hit_for_contacts(
        url="https://in.linkedin.com/in/chaitra-pv-talentadvisor",
        title="Chaitra P V - Nasdaq - LinkedIn",
        content=(
            "# Chaitra P V\n"
            "Current role: Talent Acquisition Partner\n"
            "Location: Bengaluru, Karnataka, India\n"
            "Talent Acquisition Partner at Nasdaq"
        ),
        company_name="Nasdaq",
        company_domain="nasdaq.com",
        target_person="Chaitra P V",
    )
    assert len(real) == 1
    assert real[0].designation == "Talent Acquisition Partner"
    assert "Bengaluru" in real[0].location

    # Job posting mentioning ticker "(Nasdaq: LGN)" must not create fake person
    ticker_job = parse_search_hit_for_contacts(
        url="https://www.wearelegence.com/jobs/temporary-talent-acquisition-partner",
        title="Temporary Talent Acquisition Partner",
        content="Legence (Nasdaq: LGN) is hiring a Temporary Talent Acquisition Partner.",
        company_name="Nasdaq",
        company_domain="nasdaq.com",
    )
    assert ticker_job == []

    # FINRA broker sharing first name at another company must not match target_person
    finra = parse_search_hit_for_contacts(
        url="https://brokercheck.finra.org/individual/summary/5391552",
        title="CHAITRA PURUSHOTHAM - Broker at GOLDMAN SACHS & CO. LLC",
        content="Nasdaq Stock Market registration.",
        company_name="Nasdaq",
        company_domain="nasdaq.com",
        target_person="Chaitra P V",
    )
    assert finra == []

    assert is_plausible_person_name("Temporary Talent Acquisition Partner", "Nasdaq") is False
    assert is_plausible_person_name("Booking Holdings HR Department", "Nasdaq") is False
    assert is_plausible_person_name("Nasdaq Talent Acquisition", "Nasdaq") is False
    assert is_plausible_person_name("Chaitra P V", "Nasdaq") is True


def test_parse_search_hit_for_hr_contacts_and_role_inboxes() -> None:
    hits = parse_search_hit_for_contacts(
        url="https://in.linkedin.com/in/deepshikha-gupta-hr",
        title="Deepshikha Gupta - Talent Acquisition Partner - Thales | LinkedIn",
        content="Deepshikha Gupta leads technical recruiting for Thales in Bengaluru, India.",
        company_name="Thales",
        company_domain="thalesgroup.com",
        target_person="Deepshikha Gupta",
    )
    assert len(hits) == 1
    c = hits[0]
    assert c.name == "Deepshikha Gupta"
    assert "Talent Acquisition Partner" in c.designation
    assert c.india_match is True
    assert c.profile_url == "https://in.linkedin.com/in/deepshikha-gupta-hr"
    assert c.emails == []

    # Unrelated company hit is ignored
    unrelated = parse_search_hit_for_contacts(
        url="https://example.org/other",
        title="Random Person - Recruiter - OtherCorp",
        content="Hiring in Mumbai, India.",
        company_name="Thales",
        company_domain="thalesgroup.com",
    )
    assert unrelated == []
