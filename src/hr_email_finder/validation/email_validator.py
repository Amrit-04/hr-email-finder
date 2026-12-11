"""Deterministic email syntax, disposable domain, and DNS/MX validation."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import dns.exception
import dns.resolver

from hr_email_finder.models import EmailType, VerificationStatus

_SYNTAX_RE = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
)

DISPOSABLE_DOMAINS = frozenset(
    {
        "mailinator.com",
        "tempmail.com",
        "temp-mail.org",
        "guerrillamail.com",
        "10minutemail.com",
        "yopmail.com",
        "trashmail.com",
        "sharklasers.com",
        "throwawaymail.com",
        "dispostable.com",
        "getnada.com",
    }
)


@dataclass
class DnsDomainReport:
    domain: str
    domain_exists: bool
    has_mx: bool
    mx_hosts: list[str] = field(default_factory=list)
    catch_all_uncertain: bool = False
    error: str | None = None


@dataclass
class EmailValidationResult:
    email: str
    syntax_valid: bool
    domain: str
    domain_exists: bool
    has_mx: bool
    mx_hosts: list[str]
    is_disposable: bool
    catch_all_uncertain: bool
    verification_status: VerificationStatus
    checked_at: str
    details: str

    def to_metadata(self) -> dict[str, object]:
        return {
            "syntax_valid": self.syntax_valid,
            "domain": self.domain,
            "domain_exists": self.domain_exists,
            "has_mx": self.has_mx,
            "mx_hosts": self.mx_hosts,
            "is_disposable": self.is_disposable,
            "catch_all_uncertain": self.catch_all_uncertain,
            "checked_at": self.checked_at,
            "details": self.details,
        }


def check_syntax(email: str) -> bool:
    if not email or len(email) > 254 or ".." in email:
        return False
    local, _, domain = email.partition("@")
    if not local or len(local) > 64 or not domain or "." not in domain:
        return False
    return bool(_SYNTAX_RE.match(email))


def _default_dns_lookup(domain: str) -> DnsDomainReport:
    resolver = dns.resolver.Resolver(configure=True)
    resolver.timeout = 2.5
    resolver.lifetime = 3.5

    mx_hosts: list[str] = []
    has_mx = False
    domain_exists = False
    error: str | None = None

    try:
        mx_answers = resolver.resolve(domain, "MX")
        mx_records = sorted(
            ((int(r.preference), str(r.exchange).rstrip(".").lower()) for r in mx_answers),
            key=lambda x: x[0],
        )
        mx_hosts = [host for _, host in mx_records if host]
        has_mx = len(mx_hosts) > 0
        domain_exists = True
    except dns.resolver.NXDOMAIN:
        return DnsDomainReport(
            domain=domain, domain_exists=False, has_mx=False, error="NXDOMAIN"
        )
    except (dns.resolver.NoAnswer, dns.resolver.NoNameservers, dns.exception.Timeout) as exc:
        error = str(exc)

    if not domain_exists:
        for rtype in ("A", "AAAA"):
            try:
                ans = resolver.resolve(domain, rtype)
                if len(ans) > 0:
                    domain_exists = True
                    break
            except dns.resolver.NXDOMAIN:
                return DnsDomainReport(
                    domain=domain, domain_exists=False, has_mx=False, error="NXDOMAIN"
                )
            except Exception:
                continue

    return DnsDomainReport(
        domain=domain,
        domain_exists=domain_exists,
        has_mx=has_mx,
        mx_hosts=mx_hosts,
        catch_all_uncertain=False,
        error=error,
    )


class EmailValidator:
    """Validates email syntax, disposable status, and domain/MX records without sending mail."""

    def __init__(self, dns_lookup: Callable[[str], DnsDomainReport] | None = None) -> None:
        self._dns_lookup = dns_lookup or _default_dns_lookup
        self._domain_cache: dict[str, DnsDomainReport] = {}

    async def check_domain(self, domain: str) -> DnsDomainReport:
        clean = domain.strip().lower()
        if clean in self._domain_cache:
            return self._domain_cache[clean]
        report = await asyncio.to_thread(self._dns_lookup, clean)
        self._domain_cache[clean] = report
        return report

    async def validate(
        self,
        email: str | None,
        *,
        email_type: EmailType = EmailType.PUBLIC_EXTERNAL,
        is_generic_pattern: bool = False,
    ) -> EmailValidationResult:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not email or not email.strip():
            return EmailValidationResult(
                email="",
                syntax_valid=False,
                domain="",
                domain_exists=False,
                has_mx=False,
                mx_hosts=[],
                is_disposable=False,
                catch_all_uncertain=False,
                verification_status=VerificationStatus.NOT_FOUND,
                checked_at=now,
                details="No email address discovered.",
            )

        clean_email = email.strip().lower()
        syntax_ok = check_syntax(clean_email)
        domain = clean_email.split("@", 1)[1] if "@" in clean_email else ""
        disposable = domain in DISPOSABLE_DOMAINS

        if not syntax_ok or disposable:
            reason = "Disposable email domain." if disposable else "Invalid email syntax."
            return EmailValidationResult(
                email=clean_email,
                syntax_valid=syntax_ok,
                domain=domain,
                domain_exists=False,
                has_mx=False,
                mx_hosts=[],
                is_disposable=disposable,
                catch_all_uncertain=False,
                verification_status=VerificationStatus.INVALID,
                checked_at=now,
                details=reason,
            )

        dns_report = await self.check_domain(domain)

        if not dns_report.domain_exists and dns_report.error == "NXDOMAIN":
            return EmailValidationResult(
                email=clean_email,
                syntax_valid=True,
                domain=domain,
                domain_exists=False,
                has_mx=False,
                mx_hosts=[],
                is_disposable=False,
                catch_all_uncertain=False,
                verification_status=VerificationStatus.INVALID,
                checked_at=now,
                details="Domain does not exist (NXDOMAIN).",
            )

        if dns_report.domain_exists and not dns_report.has_mx:
            # Domain exists but no MX record (cannot reliably accept mail)
            status = (
                VerificationStatus.PATTERN_INFERRED
                if email_type == EmailType.PATTERN_INFERRED
                else VerificationStatus.INVALID
            )
            return EmailValidationResult(
                email=clean_email,
                syntax_valid=True,
                domain=domain,
                domain_exists=True,
                has_mx=False,
                mx_hosts=[],
                is_disposable=False,
                catch_all_uncertain=True,
                verification_status=status,
                checked_at=now,
                details="Domain resolves, but no DNS MX record was found.",
            )

        # Determine final verification status honoring provenance
        if email_type in (
            EmailType.PUBLIC_OFFICIAL,
            EmailType.PUBLIC_EXTERNAL,
            EmailType.ROLE_INBOX,
        ):
            status = VerificationStatus.PUBLICLY_FOUND
            details = (
                f"Publicly listed address; DNS MX verified ({dns_report.mx_hosts[0]})."
                if dns_report.has_mx
                else "Publicly listed address; DNS check inconclusive."
            )
        elif email_type == EmailType.PATTERN_INFERRED:
            if dns_report.catch_all_uncertain or is_generic_pattern:
                status = (
                    VerificationStatus.CATCH_ALL_UNCERTAIN
                    if dns_report.catch_all_uncertain
                    else VerificationStatus.PATTERN_INFERRED
                )
            else:
                status = VerificationStatus.PATTERN_INFERRED
            details = (
                f"Pattern-inferred candidate; domain MX verified ({dns_report.mx_hosts[0]}), "
                "mailbox not probed."
                if dns_report.has_mx
                else "Pattern-inferred candidate; DNS check inconclusive."
            )
        else:
            status = (
                VerificationStatus.DOMAIN_VALID
                if dns_report.has_mx
                else VerificationStatus.NOT_FOUND
            )
            details = "Domain MX verified." if dns_report.has_mx else "No email found."

        return EmailValidationResult(
            email=clean_email,
            syntax_valid=True,
            domain=domain,
            domain_exists=dns_report.domain_exists,
            has_mx=dns_report.has_mx,
            mx_hosts=dns_report.mx_hosts,
            is_disposable=False,
            catch_all_uncertain=dns_report.catch_all_uncertain,
            verification_status=status,
            checked_at=now,
            details=details,
        )
