"""Tests for DNS/MX validation and deterministic confidence scoring."""

from __future__ import annotations

from hr_email_finder.models import EmailType, SourceRecord, VerificationStatus
from hr_email_finder.scoring import compute_confidence
from hr_email_finder.validation import DnsDomainReport, EmailValidator


def _fake_dns(domain: str) -> DnsDomainReport:
    if domain == "thalesgroup.com":
        return DnsDomainReport(
            domain=domain,
            domain_exists=True,
            has_mx=True,
            mx_hosts=["mx1.thalesgroup.com"],
        )
    if domain == "nomx.example":
        return DnsDomainReport(domain=domain, domain_exists=True, has_mx=False)
    return DnsDomainReport(
        domain=domain, domain_exists=False, has_mx=False, error="NXDOMAIN"
    )


async def test_email_validation_statuses() -> None:
    validator = EmailValidator(dns_lookup=_fake_dns)

    pub = await validator.validate(
        "careers@thalesgroup.com", email_type=EmailType.PUBLIC_OFFICIAL
    )
    assert pub.verification_status == VerificationStatus.PUBLICLY_FOUND
    assert pub.has_mx is True

    inferred = await validator.validate(
        "deepshikha.gupta@thalesgroup.com", email_type=EmailType.PATTERN_INFERRED
    )
    assert inferred.verification_status == VerificationStatus.PATTERN_INFERRED

    disposable = await validator.validate(
        "recruiter@mailinator.com", email_type=EmailType.PUBLIC_EXTERNAL
    )
    assert disposable.verification_status == VerificationStatus.INVALID
    assert disposable.is_disposable is True

    nx = await validator.validate(
        "hr@nonexistent.invalid", email_type=EmailType.PUBLIC_EXTERNAL
    )
    assert nx.verification_status == VerificationStatus.INVALID

    empty = await validator.validate(None, email_type=EmailType.NOT_FOUND)
    assert empty.verification_status == VerificationStatus.NOT_FOUND


async def test_confidence_scoring_ranking_and_caps() -> None:
    validator = EmailValidator(dns_lookup=_fake_dns)
    pub_val = await validator.validate(
        "hr@thalesgroup.com", email_type=EmailType.PUBLIC_OFFICIAL
    )
    inf_val = await validator.validate(
        "deepshikha.gupta@thalesgroup.com", email_type=EmailType.PATTERN_INFERRED
    )

    pub_score, pub_reason = compute_confidence(
        email="hr@thalesgroup.com",
        email_type=EmailType.PUBLIC_OFFICIAL,
        company_domain="thalesgroup.com",
        sources=[
            SourceRecord(
                source_url="https://www.thalesgroup.com/en/careers",
                discovery_method="official_website",
            )
        ],
        validation=pub_val,
        person_name_matched=True,
        company_matched=True,
        hr_role_matched=True,
    )
    inf_score, inf_reason = compute_confidence(
        email="deepshikha.gupta@thalesgroup.com",
        email_type=EmailType.PATTERN_INFERRED,
        company_domain="thalesgroup.com",
        sources=[
            SourceRecord(
                source_url="https://www.thalesgroup.com/en/careers",
                discovery_method="pattern_inference",
            )
        ],
        validation=inf_val,
        person_name_matched=True,
        company_matched=True,
        hr_role_matched=True,
        pattern_example_count=2,
    )

    assert pub_score >= 90
    assert "Official company domain source" in pub_reason
    assert inf_score <= 65
    assert pub_score > inf_score
