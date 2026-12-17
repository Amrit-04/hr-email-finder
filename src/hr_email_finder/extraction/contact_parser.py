"""Deterministic parser for HR profiles, roles, and India locations from search hits."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from hr_email_finder.extraction.email_extractor import (
    extract_emails,
    is_placeholder_email,
    is_role_inbox,
)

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

_PLATFORM_NOISE = frozenset(
    {
        "linkedin",
        "himalayas",
        "rocketreach",
        "contactout",
        "humantic",
        "humantic ai",
        "indeed",
        "naukri",
        "glassdoor",
        "foundit",
        "ambitionbox",
        "builtin",
    }
)

_BAD_NAME_WORDS = frozenset(
    {
        "linkedin",
        "profiles",
        "profile",
        "jobs",
        "job",
        "careers",
        "career",
        "hiring",
        "india",
        "company",
        "team",
        "search",
        "view",
        "top",
        "email",
        "format",
        "talent",
        "acquisition",
        "partner",
        "manager",
        "recruiter",
        "recruiting",
        "recruitment",
        "department",
        "hr",
        "hrbp",
        "human",
        "resources",
        "temporary",
        "contract",
        "intern",
        "internship",
        "specialist",
        "analyst",
        "director",
        "executive",
        "advisor",
        "associate",
        "coordinator",
        "lead",
        "head",
        "officer",
        "chief",
        "holdings",
        "group",
        "technologies",
        "technology",
        "solutions",
        "services",
        "global",
        "corp",
        "corporation",
        "limited",
        "ltd",
        "inc",
        "llc",
        "staffing",
        "sourcer",
        "people",
        "operations",
        "engineering",
        "marketing",
        "sales",
        "support",
        "resume",
        "apply",
        "remote",
        "hybrid",
        "bengaluru",
        "bangalore",
        "mumbai",
        "hyderabad",
        "pune",
        "delhi",
        "noida",
        "gurugram",
        "chennai",
        "overview",
        "contacts",
        "contact",
    }
)

_TICKER_RE = re.compile(r"\(\s*(?:nasdaq|nyse|nse|bse)\s*:\s*[a-z0-9.]+\s*\)", re.IGNORECASE)
_EXCHANGE_NOISE_RE = re.compile(
    r"\bnasdaq\s+(?:stock\s+market|gemx|ise|mrx|phlx|texas|100|composite|financial-100)\b",
    re.IGNORECASE,
)
_CURRENT_ROLE_RE = re.compile(r"Current role:\s*([^\n\r|]+)", re.IGNORECASE)
_HEADLINE_RE = re.compile(r"Headline:\s*([^\n\r]+)", re.IGNORECASE)
_LOCATION_LINE_RE = re.compile(r"Location:\s*([^\n\r]+)", re.IGNORECASE)
_SNIPPET_PERSON_HDR_RE = re.compile(
    r"(?:^|\n)#\s+([A-Z][A-Za-z.'-]+(?:[ \t]+[A-Za-z.'-]+){1,3})"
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
    loc_match = _LOCATION_LINE_RE.search(text)
    if loc_match and any(loc in loc_match.group(1).lower() for loc in INDIA_LOCATIONS):
        return loc_match.group(1).strip()[:100]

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


def is_plausible_person_name(raw: str, company_name: str = "") -> bool:
    return bool(_clean_person_name(raw, company_name))


def _clean_person_name(raw: str, company_name: str = "") -> str:
    cleaned = re.sub(r"\([^)]*\)", "", raw).strip()
    cleaned = re.sub(r"\|.*$", "", cleaned).strip()
    cleaned = cleaned.strip(" -–—|:,.")
    words = cleaned.split()
    if len(words) < 2 or len(words) > 4:
        return ""
    comp_words = {t.lower() for t in re.split(r"\W+", company_name) if len(t) >= 2}
    if any(w.lower() in _BAD_NAME_WORDS or w.lower() in comp_words for w in words):
        return ""
    if not all(re.fullmatch(r"[A-Za-z][A-Za-z.'-]*", w) for w in words):
        return ""
    # Reject all-initial strings like "A B"
    if all(len(w.rstrip(".")) == 1 for w in words):
        return ""
    return " ".join(words)


def _extract_structured_role(content: str, company_name: str) -> str:
    m = _CURRENT_ROLE_RE.search(content)
    if m:
        role = m.group(1).strip()
        if role and role.lower() not in _PLATFORM_NOISE:
            return role[:140]
    h = _HEADLINE_RE.search(content)
    if h:
        headline = h.group(1).strip()
        # Trim trailing '@Company' if short
        if headline and headline.lower() not in _PLATFORM_NOISE and len(headline) <= 120:
            return headline[:140]
    return ""


def _extract_from_title(title: str, content: str, company_name: str) -> tuple[str, str]:
    """Parse profile title and structured snippet fields."""
    if title.lower().startswith("http"):
        # URL-only title: try heading from markdown snippet (`# First Last`)
        hdr = _SNIPPET_PERSON_HDR_RE.search(content)
        name = _clean_person_name(hdr.group(1), company_name) if hdr else ""
        role = _extract_structured_role(content, company_name)
        return name, role

    stripped = re.sub(
        r"\s*[|·]\s*(?:LinkedIn|Himalayas|Humantic AI|RocketReach|ContactOut).*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    parts = [
        p.strip()
        for p in re.split(r"\s+[-–—|·]\s+", stripped)
        if p.strip() and p.strip().lower() not in _PLATFORM_NOISE
    ]
    if not parts:
        return "", ""

    # Handle "Name, Title at Company"
    first_part = parts[0]
    comma_role = ""
    if "," in first_part:
        left, right = first_part.split(",", 1)
        first_part = left.strip()
        comma_role = right.strip()

    name = _clean_person_name(first_part, company_name)
    if not name:
        return "", ""

    designation = _extract_structured_role(content, company_name)
    if not designation and comma_role and company_name.lower() not in comma_role.lower():
        designation = comma_role[:140]
    if not designation and len(parts) >= 2:
        for part in parts[1:]:
            if part.lower() in _PLATFORM_NOISE:
                continue
            cleaned_part = re.sub(
                rf"\s*(?:at|@)\s*{re.escape(company_name)}.*$",
                "",
                part,
                flags=re.IGNORECASE,
            ).strip()
            if (
                cleaned_part
                and company_name.lower() != cleaned_part.lower()
                and cleaned_part.lower() not in _PLATFORM_NOISE
            ):
                designation = cleaned_part[:140]
                break

    return name, designation


def _mentions_company(text: str, company_name: str, company_domain: str | None) -> bool:
    sanitized = _TICKER_RE.sub(" ", text)
    sanitized = _EXCHANGE_NOISE_RE.sub(" ", sanitized)
    lowered = sanitized.lower()
    comp_tokens = [t for t in re.split(r"\W+", company_name.lower()) if len(t) >= 2]
    if comp_tokens and all(re.search(rf"\b{re.escape(t)}\b", lowered) for t in comp_tokens):
        return True
    return bool(company_domain and company_domain.lower() in lowered)


def _target_person_conflicts_with_page(target_person: str, title: str, content: str) -> bool:
    """Detect when a search hit clearly profiles a different person sharing a first name."""
    target_tokens = [t.lower() for t in target_person.split() if t]
    if not target_tokens:
        return False
    first = target_tokens[0]
    # Check title or markdown heading `# Name`
    candidates: list[str] = []
    hdr = _SNIPPET_PERSON_HDR_RE.search(content)
    if hdr:
        candidates.append(hdr.group(1))
    if not title.lower().startswith("http"):
        candidates.append(re.split(r"\s+[-–—|·]\s+", title)[0])

    for cand in candidates:
        words = [w.lower() for w in cand.split() if w]
        if len(words) >= 2 and words[0] == first and len(words[-1]) >= 3:
            # If target has multi-char last name and it differs, conflict!
            if len(target_tokens[-1]) >= 2 and words[-1] != target_tokens[-1]:
                return True
            # If target has trailing initial(s) like "P V" and candidate has unrelated full surname
            if len(target_tokens[-1]) == 1 and not any(
                words[-1].startswith(t) for t in target_tokens[1:] if len(t) == 1
            ):
                return True
    return False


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
    if not _mentions_company(combined, company_name, company_domain):
        return []

    raw_emails = extract_emails(combined, include_obfuscated=True, exclude_personal=True)
    emails = [
        e
        for e in raw_emails
        if not is_placeholder_email(e)
        and (
            not company_domain
            or "@" not in e
            or e.split("@", 1)[1].endswith(company_domain.lower().removeprefix("www."))
            or company_domain.lower().removeprefix("www.").endswith(e.split("@", 1)[1])
        )
    ]
    _, department, hr_priority = classify_hr_relevance(combined)
    location = detect_india_location(combined)
    india_match = bool(location)

    profile_match = _LINKEDIN_PROFILE_RE.search(url) or _LINKEDIN_PROFILE_RE.search(content)
    profile_url = profile_match.group(0).rstrip("/") if profile_match else None

    candidates: list[ParsedContactCandidate] = []

    if target_person:
        target_tokens = [t.lower() for t in target_person.split() if t]
        all_present = bool(
            target_tokens
            and all(re.search(rf"\b{re.escape(t)}\b", combined.lower()) for t in target_tokens)
        )
        if all_present and not _target_person_conflicts_with_page(target_person, title, content):
            _, title_role = _extract_from_title(title, content, company_name)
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
        person_name, title_role = _extract_from_title(title, content, company_name)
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

    # Also capture general recruiting role inboxes (e.g. careers@company.com, jobs@clearfeed.ai)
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
