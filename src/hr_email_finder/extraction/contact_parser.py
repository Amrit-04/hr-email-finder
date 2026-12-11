"""Deterministic parser for HR profiles, roles, and India locations from search hits."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from hr_email_finder.extraction.email_extractor import extract_emails, is_role_inbox

HR_ROLE_KEYWORDS: tuple[tuple[str, str, int], ...] = (
    ("talent acquisition manager", "Talent Acquisition", 10),
    ("talent acquisition partner", "Talent Acquisition", 10),
    ("talent acquisition specialist", "Talent Acquisition", 10),
    ("talent acquisition lead", "Talent Acquisition", 10),
    ("talent acquisition", "Talent Acquisition", 9),
    ("technical recruiter", "Talent Acquisition", 10),
    ("it recruiter", "Talent Acquisition", 9),
    ("senior recruiter", "Talent Acquisition", 9),
    ("lead recruiter", "Talent Acquisition", 9),
    ("recruitment manager", "Talent Acquisition", 10),
    ("recruiter", "Talent Acquisition", 8),
    ("hr business partner", "Human Resources", 10),
    ("hrbp", "Human Resources", 10),
    ("hr manager", "Human Resources", 9),
    ("human resources manager", "Human Resources", 9),
    ("head of hr", "Human Resources", 9),
    ("people partner", "Human Resources", 8),
    ("people operations", "Human Resources", 7),
    ("campus recruitment", "Campus Recruitment", 9),
    ("university recruiting", "Campus Recruitment", 9),
    ("engineering hiring manager", "Engineering Hiring", 9),
    ("hiring manager", "Hiring Management", 8),
    ("human resources", "Human Resources", 7),
)

INDIA_LOCATIONS = (
    "india",
    "bengaluru",
    "bangalore",
    "hyderabad",
    "pune",
    "mumbai",
    "delhi",
    "new delhi",
    "ncr",
    "gurugram",
    "gurgaon",
    "noida",
    "chennai",
    "kolkata",
    "ahmedabad",
    "kochi",
    "jaipur",
    "chandigarh",
)

_LINKEDIN_PROFILE_RE = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[a-zA-Z0-9\-_%]+/?",
    re.IGNORECASE,
)

_BAD_NAME_WORDS = frozenset(
    {
        "linkedin",
        "profiles",
        "jobs",
        "careers",
        "hiring",
        "india",
        "thales",
        "ibm",
        "company",
        "team",
        "search",
        "view",
        "top",
        "email",
        "format",
    }
)


@dataclass
class ParsedContactCandidate:
    name: str
    designation: str = ""
    department: str = ""
    location: str = ""
    profile_url: str | None = None
    emails: list[str] = field(default_factory=list)
    hr_priority: int = 0
    india_match: bool = False
    company_match: bool = False
    source_url: str = ""
    source_title: str = ""
    evidence_snippet: str = ""


def classify_hr_relevance(text: str) -> tuple[str, str, int]:
    """Return (matched_role_label, department, priority_score) from text."""
    lowered = text.lower()
    for keyword, department, priority in HR_ROLE_KEYWORDS:
        if keyword in lowered:
            return keyword.title(), department, priority
    return "", "", 0


def detect_india_location(text: str) -> str:
    lowered = text.lower()
    matched = [
        loc.title()
        for loc in INDIA_LOCATIONS
        if re.search(rf"\b{re.escape(loc)}\b", lowered)
    ]
    if not matched:
        return ""
    if "India" in matched and len(matched) > 1:
        cities = [m for m in matched if m != "India"]
        return f"{cities[0]}, India"
    return matched[0]


def _clean_person_name(raw: str) -> str:
    cleaned = re.sub(r"\([^)]*\)", "", raw).strip()
    cleaned = re.sub(r"\|.*$", "", cleaned).strip()
    cleaned = cleaned.strip(" -–—|:,.")
    words = cleaned.split()
    if len(words) < 2 or len(words) > 5:
        return ""
    if any(w.lower() in _BAD_NAME_WORDS for w in words):
        return ""
    if not all(re.fullmatch(r"[A-Za-z][A-Za-z.'-]*", w) for w in words):
        return ""
    return " ".join(words)


def _extract_from_title(title: str, company_name: str) -> tuple[str, str]:
    """Parse common profile title patterns: 'Name - Role - Company | LinkedIn'."""
    stripped = re.sub(r"\s*\|\s*LinkedIn.*$", "", title, flags=re.IGNORECASE).strip()
    parts = [p.strip() for p in re.split(r"\s+[-–—|]\s+", stripped) if p.strip()]
    if not parts:
        return "", ""
    name = _clean_person_name(parts[0])
    if not name:
        return "", ""

    designation = ""
    if len(parts) >= 2:
        candidate_role = parts[1]
        if company_name.lower() not in candidate_role.lower():
            designation = candidate_role[:140]
        elif len(parts) >= 3:
            designation = parts[2][:140]
    return name, designation


def _mentions_company(text: str, company_name: str, company_domain: str | None) -> bool:
    lowered = text.lower()
    comp_tokens = [t for t in re.split(r"\W+", company_name.lower()) if len(t) >= 2]
    if comp_tokens and all(re.search(rf"\b{re.escape(t)}\b", lowered) for t in comp_tokens):
        return True
    return bool(company_domain and company_domain.lower() in lowered)


def parse_search_hit_for_contacts(
    *,
    url: str,
    title: str,
    content: str,
    company_name: str,
    company_domain: str | None = None,
    target_person: str | None = None,
) -> list[ParsedContactCandidate]:
    """Deterministically extract candidate contacts and role inboxes from a search hit."""
    combined = f"{title}\n{content}\n{url}"
    company_match = _mentions_company(combined, company_name, company_domain)
    if not company_match:
        return []

    emails = extract_emails(combined, include_obfuscated=True, exclude_personal=True)
    _, department, hr_priority = classify_hr_relevance(combined)
    location = detect_india_location(combined)
    india_match = bool(location)

    profile_match = _LINKEDIN_PROFILE_RE.search(url) or _LINKEDIN_PROFILE_RE.search(content)
    profile_url = profile_match.group(0).rstrip("/") if profile_match else None

    candidates: list[ParsedContactCandidate] = []

    if target_person:
        target_tokens = [t.lower() for t in target_person.split() if len(t) >= 2]
        if target_tokens and all(t in combined.lower() for t in target_tokens):
            _, title_role = _extract_from_title(title, company_name)
            role_label, dept, prio = classify_hr_relevance(combined)
            candidates.append(
                ParsedContactCandidate(
                    name=target_person.strip(),
                    designation=title_role or role_label,
                    department=dept,
                    location=location,
                    profile_url=profile_url,
                    emails=[e for e in emails if not is_role_inbox(e)],
                    hr_priority=prio,
                    india_match=india_match,
                    company_match=True,
                    source_url=url,
                    source_title=title[:240],
                    evidence_snippet=content[:500],
                )
            )
    else:
        person_name, title_role = _extract_from_title(title, company_name)
        if person_name and (hr_priority > 0 or profile_url):
            candidates.append(
                ParsedContactCandidate(
                    name=person_name,
                    designation=title_role or classify_hr_relevance(combined)[0],
                    department=department,
                    location=location,
                    profile_url=profile_url,
                    emails=[e for e in emails if not is_role_inbox(e)],
                    hr_priority=hr_priority,
                    india_match=india_match,
                    company_match=True,
                    source_url=url,
                    source_title=title[:240],
                    evidence_snippet=content[:500],
                )
            )

    # Also capture general recruiting role inboxes (e.g. careers@company.com)
    for role_email in [e for e in emails if is_role_inbox(e)]:
        candidates.append(
            ParsedContactCandidate(
                name=f"{company_name.strip()} Recruiting Inbox",
                designation="General Recruiting / HR Contact",
                department="Talent Acquisition",
                location=location,
                profile_url=None,
                emails=[role_email],
                hr_priority=7,
                india_match=india_match,
                company_match=True,
                source_url=url,
                source_title=title[:240],
                evidence_snippet=content[:500],
            )
        )

    return candidates
