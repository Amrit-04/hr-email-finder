"""Email and domain validation utilities."""

from hr_email_finder.validation.email_validator import (
    DnsDomainReport,
    EmailValidationResult,
    EmailValidator,
    check_syntax,
)

__all__ = ["DnsDomainReport", "EmailValidationResult", "EmailValidator", "check_syntax"]
