"""Deterministic email extraction and domain filtering."""

from __future__ import annotations

import re

_EMAIL_RE = re.compile(
    r"\b([a-zA-Z0-9][a-zA-Z0-9._%+-]{0,62}@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+)\b"
)
_OBFUSCATED_RE = re.compile(
    r"\b([a-zA-Z0-9][a-zA-Z0-9._%+-]{0,62})\s*(?:\[at\]|\(at\)|\sat\s)\s*"
    r"([a-zA-Z0-9-]+(?:\s*(?:\[dot\]|\(dot\)|\sdot\s)\s*[a-zA-Z0-9-]+|\.[a-zA-Z0-9-]+)+)\b",
    re.IGNORECASE,
)

PERSONAL_WEBMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.co.in",
        "yahoo.in",
        "ymail.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "zoho.com",
        "rediffmail.com",
        "gmx.com",
    }
)

PLACEHOLDER_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "domain.com",
        "company.com",
        "yourcompany.com",
        "email.com",
        "test.com",
        "sentry.io",
        "wixpress.com",
        "schema.org",
    }
)

PLACEHOLDER_LOCAL_PARTS = frozenset(
    {
        "jane.doe",
        "john.doe",
        "j.doe",
        "janedoe",
        "johndoe",
        "jdoe",
        "doej",
        "janed",
        "jane",
        "doe",
        "alex.smith",
        "first.last",
        "firstname.lastname",
        "first_last",
        "firstlast",
        "first.l",
        "flast",
        "firstl",
        "first",
        "last",
        "firstmiddle.last",
        "johnmichael.doe",
        "first.middle",
        "john.michael",
        "lastf",
        "name",
        "yourname",
        "format",
        "used",
        "confirmed",
        "example",
        "sample",
        "demo",
        "test",
    }
)

NON_PERSON_FUNCTIONAL_PREFIXES = frozenset(
    {
        "support",
        "sales",
        "press",
        "media",
        "marketing",
        "info",
        "contact",
        "hello",
        "manager",
        "admin",
        "billing",
        "legal",
        "privacy",
        "security",
        "abuse",
        "postmaster",
        "webmaster",
        "ir",
        "investor",
        "investors",
        "help",
        "care",
        "grievance",
        "cards",
        "operationsclearing",
        "servicesmac",
        "continuedlisting",
        "staffinterpretations",
        "symbol.reservation",
        "market.intelligencedesk",
        "las",
        "or",
    }
)

_ASSET_TLDS = frozenset(
    {"png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "css", "js", "woff", "woff2", "map"}
)

ROLE_INBOX_PREFIXES = frozenset(
    {
        "careers",
        "career",
        "jobs",
        "job",
        "talent",
        "talentacquisition",
        "talent.acquisition",
        "ta",
        "recruiting",
        "recruitment",
        "recruit",
        "recruiters",
        "hr",
        "humanresources",
        "human.resources",
        "people",
        "peopleops",
        "hiring",
        "campus",
        "campuscareers",
        "india.careers",
        "indiacareers",
        "india.hr",
    }
)


def extract_domain(email_or_url: str) -> str:
    text = email_or_url.strip().lower()
    if "@" in text:
        return text.split("@", 1)[1].strip(".")
    text = re.sub(r"^https?://", "", text)
    host = text.split("/", 1)[0].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host.strip(".")


def is_personal_email(email: str) -> bool:
    return extract_domain(email) in PERSONAL_WEBMAIL_DOMAINS


def is_role_inbox(email: str) -> bool:
    local = email.strip().lower().split("@", 1)[0]
    normalized_local = local.replace("_", "").replace("-", "")
    return local in ROLE_INBOX_PREFIXES or normalized_local in {
        p.replace(".", "") for p in ROLE_INBOX_PREFIXES
    }


def domains_match(email_domain: str, company_domain: str | None) -> bool:
    if not company_domain:
        return False
    ed = email_domain.lower().removeprefix("www.")
    cd = company_domain.lower().removeprefix("www.")
    if ed == cd or ed.endswith(f".{cd}") or cd.endswith(f".{ed}"):
        return True
    # Compare core brand label for multi-domain enterprises (e.g. thalesgroup.com vs thales.com)
    ed_parts = ed.split(".")
    cd_parts = cd.split(".")
    if len(ed_parts) >= 2 and len(cd_parts) >= 2:
        ed_root = ed_parts[-2]
        cd_root = cd_parts[-2]
        if len(cd_root) >= 4 and (ed_root.startswith(cd_root) or cd_root.startswith(ed_root)):
            return True
    return False


def is_placeholder_email(email: str) -> bool:
    if "@" not in email:
        return False
    local = email.strip().lower().split("@", 1)[0]
    return local in PLACEHOLDER_LOCAL_PARTS


def is_non_person_functional_email(email: str) -> bool:
    if "@" not in email:
        return False
    local = email.strip().lower().split("@", 1)[0]
    return local in NON_PERSON_FUNCTIONAL_PREFIXES


def _is_valid_extracted_email(email: str, *, exclude_personal: bool) -> bool:
    if "@" not in email or ".." in email:
        return False
    local, domain = email.split("@", 1)
    if not local or len(local) < 2 or not domain or "." not in domain:
        return False
    if domain.startswith("www."):
        return False
    tld = domain.rsplit(".", 1)[-1]
    if tld in _ASSET_TLDS or len(tld) < 2 or len(tld) > 10 or tld.isdigit():
        return False
    if tld.startswith("com") and tld != "com":
        return False
    if domain in PLACEHOLDER_DOMAINS:
        return False
    if exclude_personal and domain in PERSONAL_WEBMAIL_DOMAINS:
        return False
    return not (local.startswith("noreply") or local.startswith("no-reply"))


def extract_emails(
    text: str,
    *,
    include_obfuscated: bool = True,
    exclude_personal: bool = True,
) -> list[str]:
    """Extract unique corporate email addresses deterministically from text."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    for match in _EMAIL_RE.findall(text):
        candidate = match.strip(".,;:!?\"'()[]<>").lower()
        if candidate not in seen and _is_valid_extracted_email(
            candidate, exclude_personal=exclude_personal
        ):
            seen.add(candidate)
            found.append(candidate)

    if include_obfuscated:
        for local, raw_domain in _OBFUSCATED_RE.findall(text):
            cleaned_domain = re.sub(
                r"\s*(?:\[dot\]|\(dot\)|\sdot\s)\s*", ".", raw_domain, flags=re.IGNORECASE
            )
            cleaned_domain = re.sub(r"\s+", "", cleaned_domain).lower().strip(".")
            candidate = f"{local.strip().lower()}@{cleaned_domain}"
            if candidate not in seen and _is_valid_extracted_email(
                candidate, exclude_personal=exclude_personal
            ):
                seen.add(candidate)
                found.append(candidate)

    return found
