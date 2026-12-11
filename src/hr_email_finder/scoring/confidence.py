"""Deterministic, evidence-based confidence scoring engine."""

from __future__ import annotations

from hr_email_finder.extraction.email_extractor import domains_match, extract_domain
from hr_email_finder.models import EmailType, SourceRecord, VerificationStatus
from hr_email_finder.validation.email_validator import EmailValidationResult

CREDIBLE_DIRECTORY_HOSTS = (
    "linkedin.com",
    "rocketreach.co",
    "apollo.io",
    "lusha.com",
    "signalhire.com",
    "zoominfo.com",
    "contactout.com",
    "github.com",
    "crunchbase.com",
)


def compute_confidence(
    *,
    email: str | None,
    email_type: EmailType,
    company_domain: str | None,
    sources: list[SourceRecord],
    validation: EmailValidationResult,
    person_name_matched: bool,
    company_matched: bool,
    hr_role_matched: bool,
    pattern_example_count: int = 0,
    is_generic_pattern: bool = False,
) -> tuple[int, str]:
    """Compute a deterministic 0-100 confidence score and transparent explanation."""
    reasons: list[str] = []
    score = 0

    # 1. Email provenance & discovery method
    if email_type == EmailType.PUBLIC_OFFICIAL:
        score += 36
        reasons.append("Explicitly published on official company website (+36)")
    elif email_type == EmailType.PUBLIC_EXTERNAL:
        score += 28
        reasons.append("Publicly listed on external web page (+28)")
    elif email_type == EmailType.ROLE_INBOX:
        score += 24
        reasons.append("Public recruiting/HR role inbox (+24)")
    elif email_type == EmailType.PATTERN_INFERRED:
        if pattern_example_count >= 2:
            score += 20
            reasons.append(
                f"Inferred from {pattern_example_count} consistent corporate email examples (+20)"
            )
        elif pattern_example_count == 1 and not is_generic_pattern:
            score += 12
            reasons.append("Inferred from 1 corporate email example (+12)")
        else:
            score += 5
            reasons.append("Generic pattern guess without supporting domain examples (+5)")
    else:
        reasons.append("No email address discovered (+0)")

    # 2. Source quality
    source_urls = [s.source_url for s in sources]
    on_official_site = any(
        domains_match(extract_domain(u), company_domain) for u in source_urls
    )
    on_credible_dir = any(
        any(h in extract_domain(u) for h in CREDIBLE_DIRECTORY_HOSTS) for u in source_urls
    )

    if on_official_site:
        score += 28
        reasons.append("Official company domain source (+28)")
    elif on_credible_dir:
        score += 20
        reasons.append("Credible professional directory/profile source (+20)")
    elif sources:
        score += 12
        reasons.append("Public web source (+12)")

    # 3. Identity & role alignment
    if person_name_matched and company_matched:
        score += 16
        reasons.append("Person & company identity matched (+16)")
    elif company_matched:
        score += 10
        reasons.append("Company identity matched (+10)")

    if hr_role_matched:
        score += 8
        reasons.append("HR/TA role verified (+8)")

    # 4. Technical email validation
    if email:
        if validation.verification_status == VerificationStatus.INVALID:
            score -= 45
            reasons.append(f"Technical validation failed: {validation.details} (-45)")
        elif validation.has_mx and not validation.is_disposable:
            if company_domain and domains_match(validation.domain, company_domain):
                score += 12
                reasons.append("Corporate domain DNS MX verified (+12)")
            else:
                score += 6
                reasons.append("Domain DNS MX verified (+6)")
        else:
            reasons.append("DNS MX unverified (+0)")

    # Cap pattern-inferred scores so inferred candidates never masquerade as verified public emails
    if email_type == EmailType.PATTERN_INFERRED:
        max_cap = 65 if pattern_example_count >= 2 else (45 if pattern_example_count == 1 else 25)
        if score > max_cap:
            score = max_cap
            reasons.append(f"Capped at {max_cap} because email is pattern-inferred")

    if email_type == EmailType.NOT_FOUND:
        score = min(score, 40)

    final_score = max(0, min(100, score))
    return final_score, " • ".join(reasons)
