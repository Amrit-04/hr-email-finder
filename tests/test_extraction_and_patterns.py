"""Tests for email extraction, pattern inference, and contact parsing."""

from __future__ import annotations

from hr_email_finder.extraction import (
    detect_domain_pattern,
    extract_emails,
    infer_email_for_person,
    parse_search_hit_for_contacts,
)


def test_extract_emails_filters_personal_assets_and_handles_obfuscation() -> None:
    text = (
        "Contact careers@thalesgroup.com or deepshikha.gupta [at] thalesgroup [dot] com. "
        "Ignore logo@2x.png, noreply@thalesgroup.com, user@gmail.com, and demo@example.com."
    )
    emails = extract_emails(text, include_obfuscated=True, exclude_personal=True)
    assert emails == [
        "careers@thalesgroup.com",
        "deepshikha.gupta@thalesgroup.com",
    ]


def test_pattern_inference_requires_examples_by_default() -> None:
    examples = [
        ("jane.doe@thalesgroup.com", "Jane Doe"),
        ("alex.smith@thalesgroup.com", "Alex Smith"),
    ]
    detected = detect_domain_pattern("thalesgroup.com", examples)
    assert detected is not None
    assert detected.pattern == "first.last"
    assert len(detected.supporting_examples) == 2

    inferred = infer_email_for_person("Deepshikha Gupta", "thalesgroup.com", examples)
    assert inferred is not None
    assert inferred.email == "deepshikha.gupta@thalesgroup.com"
    assert inferred.is_generic is False

    # Never fabricates when no supporting examples exist and allow_generic=False
    no_examples = infer_email_for_person("Deepshikha Gupta", "thalesgroup.com", [])
    assert no_examples is None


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
