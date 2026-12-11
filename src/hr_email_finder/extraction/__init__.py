"""Email extraction, corporate pattern inference, and contact parsing."""

from hr_email_finder.extraction.contact_parser import (
    ParsedContactCandidate,
    classify_hr_relevance,
    detect_india_location,
    parse_search_hit_for_contacts,
)
from hr_email_finder.extraction.email_extractor import (
    domains_match,
    extract_domain,
    extract_emails,
    is_personal_email,
    is_role_inbox,
)
from hr_email_finder.extraction.pattern_engine import (
    DetectedPattern,
    InferredEmail,
    detect_domain_pattern,
    infer_email_for_person,
)

__all__ = [
    "DetectedPattern",
    "InferredEmail",
    "ParsedContactCandidate",
    "classify_hr_relevance",
    "detect_domain_pattern",
    "detect_india_location",
    "domains_match",
    "extract_domain",
    "extract_emails",
    "infer_email_for_person",
    "is_personal_email",
    "is_role_inbox",
    "parse_search_hit_for_contacts",
]
