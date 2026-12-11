"""Pydantic schemas and domain enums for HR Email Finder."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class VerificationStatus(StrEnum):
    PUBLICLY_FOUND = "Publicly Found"
    PATTERN_INFERRED = "Pattern Inferred"
    DOMAIN_VALID = "Domain Valid"
    CATCH_ALL_UNCERTAIN = "Catch-all / Uncertain"
    INVALID = "Invalid"
    NOT_FOUND = "Not Found"


class EmailType(StrEnum):
    PUBLIC_OFFICIAL = "public_official"
    PUBLIC_EXTERNAL = "public_external"
    ROLE_INBOX = "role_inbox"
    PATTERN_INFERRED = "pattern_inferred"
    NOT_FOUND = "not_found"


class OutreachStatus(StrEnum):
    NOT_CONTACTED = "Not Contacted"
    CONTACTED = "Contacted"
    REPLIED = "Replied"
    FOLLOW_UP = "Follow Up"
    ARCHIVED = "Archived"


class SearchMode(StrEnum):
    PERSON = "person"
    COMPANY = "company"


class CompanyRecord(BaseModel):
    id: int
    name: str
    normalized_name: str
    website: str | None = None
    domain: str | None = None
    location: str | None = None
    evidence_json: str | None = None
    created_at: str


class SourceRecord(BaseModel):
    id: int | None = None
    contact_id: int | None = None
    source_url: str
    source_title: str = ""
    evidence_snippet: str = ""
    discovery_method: str
    discovered_at: str | None = None


class SavedContactInfo(BaseModel):
    id: int
    contact_id: int
    notes: str = ""
    outreach_status: OutreachStatus = OutreachStatus.NOT_CONTACTED
    follow_up_date: str | None = None
    updated_at: str


class ContactRecord(BaseModel):
    id: int
    company_id: int
    company_name: str = ""
    company_domain: str | None = None
    company_website: str | None = None
    name: str
    designation: str = ""
    department: str = ""
    location: str = ""
    profile_url: str | None = None
    email: str | None = None
    email_type: EmailType = EmailType.NOT_FOUND
    verification_status: VerificationStatus = VerificationStatus.NOT_FOUND
    confidence_score: int = Field(default=0, ge=0, le=100)
    confidence_reason: str = ""
    validation_metadata: dict[str, Any] = Field(default_factory=dict)
    is_demo: bool = False
    is_saved: bool = False
    saved_info: SavedContactInfo | None = None
    sources: list[SourceRecord] = Field(default_factory=list)
    created_at: str
    updated_at: str


class SearchPersonRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=160)
    person_name: str = Field(min_length=1, max_length=160)
    company_domain: str | None = Field(default=None, max_length=255)
    location: str = Field(default="India", max_length=120)
    department: str | None = Field(default=None, max_length=120)

    @field_validator("company_name", "person_name", "location")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned

    @field_validator("company_domain")
    @classmethod
    def normalize_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = (
            value.strip()
            .lower()
            .removeprefix("https://")
            .removeprefix("http://")
            .split("/")[0]
        )
        return cleaned or None


class SearchCompanyRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=160)
    company_domain: str | None = Field(default=None, max_length=255)
    location: str = Field(default="India", max_length=120)
    department: str | None = Field(default=None, max_length=120)
    max_results: int | None = Field(default=None, ge=1, le=50)

    @field_validator("company_name", "location")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned

    @field_validator("company_domain")
    @classmethod
    def normalize_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = (
            value.strip()
            .lower()
            .removeprefix("https://")
            .removeprefix("http://")
            .split("/")[0]
        )
        return cleaned or None


class SaveContactRequest(BaseModel):
    notes: str = Field(default="", max_length=4000)
    outreach_status: OutreachStatus = OutreachStatus.NOT_CONTACTED
    follow_up_date: str | None = Field(default=None, max_length=40)


class PatchContactRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=4000)
    outreach_status: OutreachStatus | None = None
    follow_up_date: str | None = Field(default=None, max_length=40)
    designation: str | None = Field(default=None, max_length=200)
    department: str | None = Field(default=None, max_length=120)


class SettingsPayload(BaseModel):
    freellmapi_base_url: str = Field(default="http://127.0.0.1:3001", max_length=500)
    freellmapi_api_key: str | None = Field(default=None, max_length=500)
    freellmapi_model: str = Field(default="gemini-2.5-flash", max_length=120)
    search_engine: str = Field(default="auto", max_length=120)
    max_results_per_query: int = Field(default=8, ge=1, le=25)
    cache_enabled: bool = True
    cache_ttl_hours: int = Field(default=24, ge=1, le=720)
    default_location: str = Field(default="India", max_length=120)
    enable_llm_extraction: bool = True
    enable_grounding_fallback: bool = False


class PublicSettingsResponse(BaseModel):
    freellmapi_base_url: str
    has_api_key: bool
    api_key_preview: str
    freellmapi_model: str
    search_engine: str
    max_results_per_query: int
    cache_enabled: bool
    cache_ttl_hours: int
    default_location: str
    enable_llm_extraction: bool
    enable_grounding_fallback: bool


class SearchHistoryRecord(BaseModel):
    id: int
    company_name: str
    person_name: str | None = None
    search_mode: SearchMode
    search_parameters: dict[str, Any] = Field(default_factory=dict)
    results_count: int = 0
    status: str = "completed"
    error_message: str | None = None
    searched_at: str


class ProviderEngineInfo(BaseModel):
    id: str
    name: str
    provider: str
    available: bool


class ProviderStatusResponse(BaseModel):
    provider: str
    configured: bool
    reachable: bool
    healthy: bool
    base_url: str
    model: str
    selected_engine: str
    engines: list[ProviderEngineInfo] = Field(default_factory=list)
    available_models: list[str] = Field(default_factory=list)
    message: str = ""
    checked_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class DiscoveryStageEvent(BaseModel):
    stage: str
    label: str
    status: str = "in_progress"  # in_progress | completed | warning | error
    detail: str = ""


class SearchExecutionResponse(BaseModel):
    search_history_id: int
    company: CompanyRecord
    contacts: list[ContactRecord]
    warnings: list[str] = Field(default_factory=list)
    provider_status: str = "ok"
    cached_hits: int = 0
    live_requests: int = 0


class ErrorResponse(BaseModel):
    error: str
    detail: str | None = None
    code: str | None = None
