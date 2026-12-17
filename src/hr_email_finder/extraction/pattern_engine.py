"""Corporate email pattern detection and strictly-labeled candidate inference."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from hr_email_finder.extraction.email_extractor import is_personal_email, is_role_inbox

SUPPORTED_PATTERNS = (
    "first.last",
    "first_last",
    "firstlast",
    "f.last",
    "flast",
    "first.l",
    "first",
)


@dataclass(frozen=True)
class DetectedPattern:
    domain: str
    pattern: str
    supporting_examples: list[str] = field(default_factory=list)
    consistency_ratio: float = 0.0


@dataclass(frozen=True)
class InferredEmail:
    email: str
    pattern: str
    supporting_examples: list[str]
    is_generic: bool = False


def _name_tokens(person_name: str) -> list[str]:
    cleaned = re.sub(r"[^a-zA-Z\s]", " ", person_name.lower())
    return [t for t in cleaned.split() if t]


def format_email_by_pattern(person_name: str, domain: str, pattern: str) -> str | None:
    tokens = _name_tokens(person_name)
    if not tokens:
        return None
    first = tokens[0]
    last = tokens[-1] if len(tokens) >= 2 else ""

    if pattern == "first" and len(first) >= 2:
        local = first
    elif not last or len(first) < 2 or len(last) < 2:
        # Require a real multi-letter surname; do not guess first.last from 1-letter initials
        return None
    elif pattern == "first.last":
        local = f"{first}.{last}"
    elif pattern == "first_last":
        local = f"{first}_{last}"
    elif pattern == "firstlast":
        local = f"{first}{last}"
    elif pattern == "f.last":
        local = f"{first[0]}.{last}"
    elif pattern == "flast":
        local = f"{first[0]}{last}"
    elif pattern == "first.l":
        local = f"{first}.{last[0]}"
    else:
        return None

    return f"{local}@{domain.lower()}"


def classify_example_pattern(email: str, person_name: str | None = None) -> str | None:
    """Identify which corporate pattern an observed email matches."""
    if "@" not in email or is_personal_email(email) or is_role_inbox(email):
        return None
    local, domain = email.strip().lower().split("@", 1)

    if person_name:
        for pat in SUPPORTED_PATTERNS:
            formatted = format_email_by_pattern(person_name, domain, pat)
            if formatted and formatted.split("@", 1)[0] == local:
                return pat

    # Structural fallback when no full name is attached to the example
    if re.fullmatch(r"[a-z]{2,}\.[a-z]{2,}", local):
        return "first.last"
    if re.fullmatch(r"[a-z]{2,}_[a-z]{2,}", local):
        return "first_last"
    if re.fullmatch(r"[a-z]\.[a-z]{2,}", local):
        return "f.last"
    if re.fullmatch(r"[a-z]{2,}\.[a-z]", local):
        return "first.l"
    return None


def detect_domain_pattern(
    domain: str,
    observed_examples: list[tuple[str, str | None]],
) -> DetectedPattern | None:
    """Detect the dominant email pattern from independently sourced examples on a domain."""
    clean_domain = domain.strip().lower()
    votes: Counter[str] = Counter()
    examples_by_pattern: dict[str, list[str]] = {}

    seen_emails: set[str] = set()
    for raw_email, person_hint in observed_examples:
        email = raw_email.strip().lower()
        if email in seen_emails or not email.endswith(f"@{clean_domain}"):
            continue
        seen_emails.add(email)
        pat = classify_example_pattern(email, person_hint)
        if pat:
            votes[pat] += 1
            examples_by_pattern.setdefault(pat, []).append(email)

    if not votes:
        return None

    best_pattern, best_count = votes.most_common(1)[0]
    total = sum(votes.values())
    return DetectedPattern(
        domain=clean_domain,
        pattern=best_pattern,
        supporting_examples=examples_by_pattern[best_pattern],
        consistency_ratio=round(best_count / total, 2),
    )


def infer_email_for_person(
    person_name: str,
    domain: str,
    observed_examples: list[tuple[str, str | None]],
    *,
    allow_generic: bool = False,
) -> InferredEmail | None:
    """Infer a candidate email when backed by a domain pattern (or allow_generic)."""
    tokens = _name_tokens(person_name)
    if len(tokens) < 2:
        return None

    detected = detect_domain_pattern(domain, observed_examples)
    if detected is not None:
        candidate = format_email_by_pattern(person_name, domain, detected.pattern)
        if candidate:
            return InferredEmail(
                email=candidate,
                pattern=detected.pattern,
                supporting_examples=detected.supporting_examples,
                is_generic=False,
            )

    if allow_generic:
        candidate = format_email_by_pattern(person_name, domain, "first.last")
        if candidate:
            return InferredEmail(
                email=candidate,
                pattern="first.last",
                supporting_examples=[],
                is_generic=True,
            )

    return None
