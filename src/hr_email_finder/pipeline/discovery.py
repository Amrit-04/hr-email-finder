"""Multi-stage contact discovery pipeline."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from hr_email_finder.config import AppConfig, get_config
from hr_email_finder.db.repositories import (
    Repository,
    normalize_company_name,
    normalize_person_name,
)
from hr_email_finder.extraction.contact_parser import (
    ParsedContactCandidate,
    _mentions_company,
    classify_hr_relevance,
    detect_india_location,
    is_plausible_person_name,
    parse_search_hit_for_contacts,
)
from hr_email_finder.extraction.email_extractor import (
    domains_match,
    extract_domain,
    extract_emails,
    is_non_person_functional_email,
    is_placeholder_email,
    is_role_inbox,
)
from hr_email_finder.extraction.pattern_engine import (
    format_email_by_pattern,
    infer_email_for_person,
)
from hr_email_finder.models import (
    CompanyRecord,
    ContactRecord,
    DiscoveryStageEvent,
    EmailType,
    SearchCompanyRequest,
    SearchExecutionResponse,
    SearchMode,
    SearchPersonRequest,
    SourceRecord,
    VerificationStatus,
)
from hr_email_finder.providers.base import ProviderError, SearchHit, SearchProvider
from hr_email_finder.providers.public_http import PublicWebFetcher
from hr_email_finder.scoring.confidence import compute_confidence
from hr_email_finder.validation.email_validator import EmailValidator

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[DiscoveryStageEvent], Awaitable[None]]

_AGGREGATOR_HOSTS = frozenset(
    {
        "linkedin.com",
        "glassdoor.com",
        "glassdoor.co.in",
        "indeed.com",
        "ambitionbox.com",
        "naukri.com",
        "wikipedia.org",
        "crunchbase.com",
        "zoominfo.com",
        "rocketreach.co",
        "apollo.io",
        "lusha.com",
        "signalhire.com",
        "contactout.com",
        "tavily.com",
        "tracxn.com",
        "growjo.com",
        "leadiq.com",
        "skrap.ai",
        "aeroleads.com",
        "emailchaser.com",
        "mailsfinder.com",
        "himalayas.app",
        "humantic.ai",
        "theantijobboard.com",
        "the-inroad.com",
        "ownyourcareer.in",
        "landed.jobs",
        "insiderone.in",
        "gullyhire.in",
        "careersat.tech",
        "expertia.ai",
        "facebook.com",
        "instagram.com",
        "youtube.com",
        "x.com",
        "twitter.com",
    }
)


@dataclass
class _IdentifiedCompany:
    website: str | None
    domain: str | None
    location: str
    evidence: dict[str, Any]


@dataclass
class _WorkingCandidate:
    name: str
    designation: str = ""
    department: str = ""
    location: str = ""
    profile_url: str | None = None
    email: str | None = None
    email_type: EmailType = EmailType.NOT_FOUND
    hr_priority: int = 0
    india_match: bool = False
    company_match: bool = True
    sources: list[SourceRecord] = field(default_factory=list)
    pattern_example_count: int = 0
    is_generic_pattern: bool = False


class DiscoveryPipeline:
    """Orchestrates company resolution, recruiter search, extraction, validation, and scoring."""

    def __init__(
        self,
        repo: Repository,
        provider: SearchProvider,
        *,
        fetcher: PublicWebFetcher | None = None,
        validator: EmailValidator | None = None,
        base_config: AppConfig | None = None,
    ) -> None:
        self.repo = repo
        self.provider = provider
        self.fetcher = fetcher or PublicWebFetcher()
        self.validator = validator or EmailValidator()
        self.base_config = base_config or get_config()

    async def _emit(
        self,
        callback: ProgressCallback | None,
        stage: str,
        label: str,
        status: str = "in_progress",
        detail: str = "",
    ) -> None:
        if callback is not None:
            await callback(
                DiscoveryStageEvent(stage=stage, label=label, status=status, detail=detail)
            )

    async def find_person(
        self,
        req: SearchPersonRequest,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> SearchExecutionResponse:
        return await self._run_pipeline(
            mode=SearchMode.PERSON,
            company_name=req.company_name,
            person_name=req.person_name,
            company_domain=req.company_domain,
            location=req.location,
            department=req.department,
            max_results=None,
            on_progress=on_progress,
        )

    async def find_company_recruiters(
        self,
        req: SearchCompanyRequest,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> SearchExecutionResponse:
        return await self._run_pipeline(
            mode=SearchMode.COMPANY,
            company_name=req.company_name,
            person_name=None,
            company_domain=req.company_domain,
            location=req.location,
            department=req.department,
            max_results=req.max_results,
            on_progress=on_progress,
        )

    async def _run_pipeline(
        self,
        *,
        mode: SearchMode,
        company_name: str,
        person_name: str | None,
        company_domain: str | None,
        location: str,
        department: str | None,
        max_results: int | None,
        on_progress: ProgressCallback | None,
    ) -> SearchExecutionResponse:
        settings = self.repo.get_effective_settings(self.base_config)
        per_query = max_results or settings.max_results_per_query
        warnings: list[str] = []
        cached_hits = 0
        live_requests = 0

        if "," in company_name:
            parts = [p.strip() for p in company_name.split(",") if p.strip()]
            if len(parts) > 1:
                company_name = parts[0]
                warnings.append(
                    f"Detected multiple comma-separated companies; searching '{company_name}' "
                    "first. Enter one company per search for best results."
                )

        async def _safe_search(query: str, limit: int | None = None) -> list[SearchHit]:
            nonlocal cached_hits, live_requests
            try:
                res = await self.provider.search(
                    query,
                    max_results=limit or per_query,
                    engine=settings.search_engine,
                )
                if res.cached:
                    cached_hits += 1
                else:
                    live_requests += 1
                return res.results
            except ProviderError as exc:
                msg = exc.message
                if exc.code in {"unavailable", "unconfigured", "auth_error", "rate_limited"}:
                    grounded = await self.provider.grounded_search(query)
                    if grounded and grounded.results:
                        live_requests += 0 if grounded.cached else 1
                        if grounded.cached:
                            cached_hits += 1
                        return grounded.results
                if msg not in warnings:
                    warnings.append(msg)
                return []

        # ── Stage 1: Company Identification ─────────────────────────────────
        await self._emit(
            on_progress,
            "company_id",
            "Identifying company.",
            detail=f"Resolving official domain for {company_name}",
        )
        company_info = await self._identify_company(
            company_name=company_name,
            supplied_domain=company_domain,
            location=location,
            search_fn=_safe_search,
        )
        company = self.repo.upsert_company(
            name=company_name,
            website=company_info.website,
            domain=company_info.domain,
            location=company_info.location or location,
            evidence=company_info.evidence,
        )
        resolved_domain = company.domain

        # ── Stage 2: Recruiter Discovery ──────────────────────────────────────
        await self._emit(
            on_progress,
            "recruiter_discovery",
            "Discovering relevant professionals.",
            detail=f"Searching public HR/TA profiles for {company.name}",
        )
        queries = self._build_discovery_queries(
            mode=mode,
            company_name=company.name,
            person_name=person_name,
            company_domain=resolved_domain,
            location=location,
            department=department,
        )
        all_hits: list[SearchHit] = []
        seen_urls: set[str] = set()
        for q in queries:
            # Avoid burning requests if provider already failed fatally
            if any(
                "authentication failed" in w.lower() or "unreachable" in w.lower()
                for w in warnings
            ):
                break
            hits = await _safe_search(q, per_query)
            for h in hits:
                if h.url not in seen_urls:
                    seen_urls.add(h.url)
                    all_hits.append(h)

        # ── Stage 3: Public Contact & Official Website Extraction ─────────────
        await self._emit(
            on_progress,
            "public_search",
            "Searching public contact information.",
            detail=f"Inspecting {len(all_hits)} public search hits and official pages",
        )

        # Fetch official company pages respectfully (careers, contact, and top official hits)
        official_urls = self._pick_official_urls(company, all_hits)
        fetched_pages = []
        for u in official_urls:
            page = await self.fetcher.fetch(u)
            if page and page.allowed_by_robots and (page.text or page.mailto_emails):
                fetched_pages.append(page)

        # Always run targeted corporate email search when domain is known
        if (
            resolved_domain
            and not any(
                "unreachable" in w.lower() or "authentication failed" in w.lower()
                for w in warnings
            )
        ):
            email_q = (
                f'"{person_name}" "@{resolved_domain}"'
                if person_name
                else (
                    f'site:{resolved_domain} '
                    f'"careers@" OR "jobs@" OR "hr@" OR "@{resolved_domain}"'
                )
            )
            extra_hits = await _safe_search(email_q, min(5, per_query))
            for h in extra_hits:
                if h.url not in seen_urls:
                    seen_urls.add(h.url)
                    all_hits.append(h)

            if not any(
                extract_emails(f"{h.title} {h.content}") for h in extra_hits
            ):
                fmt_hits = await _safe_search(f'"{resolved_domain}" "email format"', 4)
                for h in fmt_hits:
                    if h.url not in seen_urls:
                        seen_urls.add(h.url)
                        all_hits.append(h)

        await self._emit(
            on_progress,
            "email_extraction",
            "Extracting email addresses.",
            detail="Extracting deterministic emails and checking corporate patterns",
        )

        candidates_map: dict[str, _WorkingCandidate] = {}
        observed_domain_examples: list[tuple[str, str | None]] = []

        # 3a. Extract from official website pages first (highest provenance)
        for page in fetched_pages:
            page_emails = list(
                dict.fromkeys(
                    page.mailto_emails
                    + extract_emails(page.text, include_obfuscated=True, exclude_personal=True)
                )
            )
            for email in page_emails:
                if is_placeholder_email(email):
                    continue
                ed = extract_domain(email)
                if resolved_domain and not domains_match(ed, resolved_domain):
                    continue
                if is_role_inbox(email):
                    self._merge_candidate(
                        candidates_map,
                        ParsedContactCandidate(
                            name=f"{company.name} Recruiting Inbox",
                            designation="General Recruiting / HR Contact",
                            department="Talent Acquisition",
                            location=detect_india_location(page.text) or location,
                            emails=[email],
                            hr_priority=7,
                            india_match=bool(detect_india_location(page.text)),
                            company_match=True,
                            source_url=page.final_url,
                            source_title=page.title or company.name,
                            evidence_snippet=f"Published on official page {page.final_url}",
                        ),
                        email_type=EmailType.ROLE_INBOX,
                        discovery_method="official_website",
                    )
                else:
                    if not is_non_person_functional_email(email):
                        observed_domain_examples.append((email, None))
                    # Check if target person's name appears near email on official page
                    if person_name and all(
                        t.lower() in page.text.lower() for t in person_name.split() if len(t) >= 2
                    ):
                        self._merge_candidate(
                            candidates_map,
                            ParsedContactCandidate(
                                name=person_name,
                                designation=classify_hr_relevance(page.text)[0],
                                department=classify_hr_relevance(page.text)[1],
                                location=detect_india_location(page.text),
                                emails=[email],
                                hr_priority=9,
                                india_match=bool(detect_india_location(page.text)),
                                company_match=True,
                                source_url=page.final_url,
                                source_title=page.title or company.name,
                                evidence_snippet=page.text[:400],
                            ),
                            email_type=EmailType.PUBLIC_OFFICIAL,
                            discovery_method="official_website",
                        )

        # 3b. Deterministic parsing of search hits
        for hit in all_hits:
            parsed_list = parse_search_hit_for_contacts(
                url=hit.url,
                title=hit.title,
                content=hit.content,
                company_name=company.name,
                company_domain=resolved_domain,
                target_person=person_name,
            )
            hit_domain = extract_domain(hit.url)
            is_official_hit = bool(
                resolved_domain and domains_match(hit_domain, resolved_domain)
            )
            for cand in parsed_list:
                cand.emails = [
                    em
                    for em in cand.emails
                    if not is_placeholder_email(em)
                    and not is_non_person_functional_email(em)
                    and (not resolved_domain or domains_match(extract_domain(em), resolved_domain))
                ]
                for em in cand.emails:
                    if not is_role_inbox(em):
                        observed_domain_examples.append((em, cand.name))
                e_type = EmailType.NOT_FOUND
                if cand.emails:
                    if is_role_inbox(cand.emails[0]):
                        e_type = EmailType.ROLE_INBOX
                    elif is_official_hit:
                        e_type = EmailType.PUBLIC_OFFICIAL
                    else:
                        e_type = EmailType.PUBLIC_EXTERNAL
                self._merge_candidate(
                    candidates_map,
                    cand,
                    email_type=e_type,
                    discovery_method="official_website" if is_official_hit else "public_search",
                )

            # Also harvest real non-role corporate emails in hits for pattern learning
            for em in extract_emails(f"{hit.title} {hit.content}"):
                if (
                    not is_role_inbox(em)
                    and not is_placeholder_email(em)
                    and not is_non_person_functional_email(em)
                    and resolved_domain
                    and domains_match(extract_domain(em), resolved_domain)
                ):
                    observed_domain_examples.append((em, None))

        # 3c. Optional LLM-assisted structured extraction (strictly verified against snippet text)
        if settings.enable_llm_extraction and all_hits:
            llm_blocks = [
                {"url": h.url, "title": h.title, "content": h.content} for h in all_hits[:10]
            ]
            llm_contacts = await self.provider.extract_contacts_llm(
                llm_blocks, target_company=company.name, target_person=person_name
            )
            if llm_contacts:
                self._merge_llm_contacts(
                    llm_contacts, all_hits, company, resolved_domain, candidates_map
                )

        # 3d. If Person mode yielded no hit candidate but user asked for a specific person,
        # keep a placeholder only if we have supporting pattern examples or sources
        if mode == SearchMode.PERSON and person_name:
            norm_target = normalize_person_name(person_name)
            if (
                not any(
                    normalize_person_name(c.name) == norm_target
                    for c in candidates_map.values()
                )
                and resolved_domain
                and observed_domain_examples
            ):
                inferred = infer_email_for_person(
                    person_name,
                    resolved_domain,
                    observed_domain_examples,
                    allow_generic=False,
                )
                if inferred:
                    candidates_map[f"person:{norm_target}"] = _WorkingCandidate(
                        name=person_name,
                        designation="Requested Contact",
                        location=location,
                        email=inferred.email,
                        email_type=EmailType.PATTERN_INFERRED,
                        hr_priority=5,
                        india_match=location.lower() == "india",
                        company_match=True,
                        sources=[
                            SourceRecord(
                                source_url=company.website or f"https://{resolved_domain}",
                                source_title=f"{company.name} Email Pattern Inference",
                                evidence_snippet=(
                                    f"Inferred pattern '{inferred.pattern}' from examples: "
                                    + ", ".join(inferred.supporting_examples[:3])
                                ),
                                discovery_method="pattern_inference",
                            )
                        ],
                        pattern_example_count=len(inferred.supporting_examples),
                        is_generic_pattern=inferred.is_generic,
                    )

        # 3e. Apply pattern inference to discovered person candidates lacking a public email
        if resolved_domain:
            consensus_pattern, consensus_urls = self._extract_format_consensus(
                all_hits, resolved_domain
            )
            for wc in candidates_map.values():
                if wc.email is not None or "Recruiting Inbox" in wc.name:
                    continue
                if observed_domain_examples:
                    inferred = infer_email_for_person(
                        wc.name, resolved_domain, observed_domain_examples, allow_generic=False
                    )
                    if inferred:
                        wc.email = inferred.email
                        wc.email_type = EmailType.PATTERN_INFERRED
                        wc.pattern_example_count = len(inferred.supporting_examples)
                        wc.is_generic_pattern = inferred.is_generic
                        wc.sources.append(
                            SourceRecord(
                                source_url=company.website or f"https://{resolved_domain}",
                                source_title=f"{company.name} Email Pattern Inference",
                                evidence_snippet=(
                                    f"Inferred pattern '{inferred.pattern}' from examples: "
                                    + ", ".join(inferred.supporting_examples[:3])
                                ),
                                discovery_method="pattern_inference",
                            )
                        )
                elif consensus_pattern and len(consensus_urls) >= 2:
                    cand_addr = format_email_by_pattern(
                        wc.name, resolved_domain, consensus_pattern
                    )
                    if cand_addr:
                        wc.email = cand_addr
                        wc.email_type = EmailType.PATTERN_INFERRED
                        wc.pattern_example_count = 0
                        wc.is_generic_pattern = True
                        wc.sources.append(
                            SourceRecord(
                                source_url=consensus_urls[0],
                                source_title=f"{company.name} Public Format Consensus",
                                evidence_snippet=(
                                    f"Directory consensus reports '{consensus_pattern}' format "
                                    f"for {resolved_domain}; mailbox not directly confirmed."
                                ),
                                discovery_method="pattern_inference",
                            )
                        )

        # ── Stage 4: Validation & Deterministic Scoring ───────────────────────
        await self._emit(
            on_progress,
            "domain_validation",
            "Checking email domains.",
            detail="Running syntax, disposable-domain, and DNS MX checks",
        )
        persisted_contacts: list[ContactRecord] = []
        ranked_items: list[tuple[tuple[int, int, int, int], ContactRecord]] = []

        await self._emit(
            on_progress,
            "ranking",
            "Ranking results.",
            detail="Computing deterministic evidence-based confidence scores",
        )

        for wc in candidates_map.values():
            validation = await self.validator.validate(
                wc.email,
                email_type=wc.email_type,
                is_generic_pattern=wc.is_generic_pattern,
            )
            # If no email on contact, verify company domain separately for metadata
            if wc.email is None and resolved_domain:
                dom_report = await self.validator.check_domain(resolved_domain)
                meta: dict[str, object] = {
                    "company_domain": resolved_domain,
                    "company_domain_exists": dom_report.domain_exists,
                    "company_has_mx": dom_report.has_mx,
                    "company_mx_hosts": dom_report.mx_hosts,
                }
            else:
                meta = validation.to_metadata()

            person_matched = bool(
                wc.name and "Recruiting Inbox" not in wc.name and (
                    person_name is None
                    or normalize_person_name(person_name) == normalize_person_name(wc.name)
                )
            )
            score, reason = compute_confidence(
                email=wc.email,
                email_type=wc.email_type,
                company_domain=resolved_domain,
                sources=wc.sources,
                validation=validation,
                person_name_matched=person_matched,
                company_matched=wc.company_match,
                hr_role_matched=wc.hr_priority > 0,
                pattern_example_count=wc.pattern_example_count,
                is_generic_pattern=wc.is_generic_pattern,
            )

            saved = self.repo.upsert_contact(
                company_id=company.id,
                name=wc.name,
                designation=wc.designation,
                department=wc.department,
                location=wc.location,
                profile_url=wc.profile_url,
                email=wc.email,
                email_type=wc.email_type,
                verification_status=validation.verification_status,
                confidence_score=score,
                confidence_reason=reason,
                validation_metadata=meta,
                sources=wc.sources,
                is_demo=False,
            )
            rank_key = (
                1 if validation.verification_status == VerificationStatus.PUBLICLY_FOUND else 0,
                1 if wc.india_match else 0,
                wc.hr_priority,
                score,
            )
            ranked_items.append((rank_key, saved))

        ranked_items.sort(key=lambda item: item[0], reverse=True)
        persisted_contacts = [item[1] for item in ranked_items]

        if not persisted_contacts and not warnings:
            warnings.append(
                "No publicly listed HR contacts or emails matched the search criteria."
            )

        history = self.repo.create_search_history(
            company_name=company.name,
            person_name=person_name,
            search_mode=mode,
            search_parameters={
                "company_domain": resolved_domain,
                "location": location,
                "department": department,
                "max_results": per_query,
            },
            results_count=len(persisted_contacts),
            status="warning" if warnings and not persisted_contacts else "completed",
            error_message="; ".join(warnings) if warnings else None,
            contact_ids=[c.id for c in persisted_contacts],
        )

        return SearchExecutionResponse(
            search_history_id=history.id,
            company=company,
            contacts=persisted_contacts,
            warnings=warnings,
            provider_status="degraded" if warnings else "ok",
            cached_hits=cached_hits,
            live_requests=live_requests,
        )

    async def _identify_company(
        self,
        *,
        company_name: str,
        supplied_domain: str | None,
        location: str,
        search_fn: Callable[[str, int | None], Awaitable[list[SearchHit]]],
    ) -> _IdentifiedCompany:
        if supplied_domain:
            clean = supplied_domain.lower().removeprefix("www.")
            return _IdentifiedCompany(
                website=f"https://{clean}",
                domain=clean,
                location=location,
                evidence={"source": "user_supplied", "domain": clean},
            )

        hits = await search_fn(f'"{company_name}" official website', 5)
        norm_comp = normalize_company_name(company_name).replace(" ", "")
        comp_tokens = [t for t in normalize_company_name(company_name).split() if len(t) >= 2]

        best_url: str | None = None
        best_domain: str | None = None
        best_score = -1
        best_title = ""

        for idx, hit in enumerate(hits):
            host = extract_domain(hit.url)
            if not host or any(agg in host for agg in _AGGREGATOR_HOSTS):
                continue
            score = max(0, 4 - idx)
            host_flat = host.replace(".", "").replace("-", "")
            if norm_comp and norm_comp in host_flat:
                score += 10
            elif any(tok in host_flat for tok in comp_tokens):
                score += 4
            if company_name.lower() in hit.title.lower():
                score += 2
            if detect_india_location(f"{hit.title} {hit.content}"):
                score += 1
            parsed = urlparse(hit.url)
            if parsed.path in ("", "/"):
                score += 2
            if score > best_score:
                best_score = score
                best_domain = host
                best_url = f"{parsed.scheme}://{parsed.netloc}"
                best_title = hit.title

        detected_loc = ""
        for hit in hits:
            loc = detect_india_location(f"{hit.title} {hit.content}")
            if loc:
                detected_loc = loc
                break

        return _IdentifiedCompany(
            website=best_url,
            domain=best_domain,
            location=detected_loc or location,
            evidence={
                "source_url": best_url,
                "source_title": best_title,
                "matched_score": best_score,
            },
        )

    @staticmethod
    def _build_discovery_queries(
        *,
        mode: SearchMode,
        company_name: str,
        person_name: str | None,
        company_domain: str | None,
        location: str,
        department: str | None,
    ) -> list[str]:
        loc_clause = location.strip() or "India"
        dept_clause = f' "{department.strip()}"' if department and department.strip() else ""
        if mode == SearchMode.PERSON and person_name:
            queries = [
                f'"{person_name}" "{company_name}" {loc_clause}',
                f'"{person_name}" "{company_name}" recruiter OR "Talent Acquisition" OR HR',
            ]
            if company_domain:
                queries.append(f'"{person_name}" "{company_domain}" email')
            return queries

        queries = [
            f'"{company_name}" "Talent Acquisition" {loc_clause}{dept_clause}',
            f'"{company_name}" "Technical Recruiter" OR "HR Manager" {loc_clause}',
            f'"{company_name}" "Talent Acquisition Partner" OR "HR Business Partner" {loc_clause}',
            f'"{company_name}" recruiter email OR "careers@" {loc_clause}',
        ]
        if department and "engineer" in department.lower():
            queries.insert(
                1, f'"{company_name}" "hiring manager" engineering {loc_clause}'
            )
        return queries

    @staticmethod
    def _pick_official_urls(company: CompanyRecord, hits: list[SearchHit]) -> list[str]:
        urls: list[str] = []
        if company.domain:
            for hit in hits:
                if domains_match(extract_domain(hit.url), company.domain) and hit.url not in urls:
                    urls.append(hit.url)
                    if len(urls) >= 2:
                        break
            base = f"https://{company.domain}"
            for suffix in ("/careers", "/contact", "/contact-us", ""):
                cand = f"{base}{suffix}"
                if cand not in urls:
                    urls.append(cand)
                if len(urls) >= 4:
                    break
        elif company.website and company.website not in urls:
            urls.append(company.website)
        return urls[:4]

    @staticmethod
    def _extract_format_consensus(
        hits: list[SearchHit], domain: str
    ) -> tuple[str | None, list[str]]:
        """Check if multiple public format pages agree on first.last for a domain."""
        first_last_urls: list[str] = []
        for hit in hits:
            text = f"{hit.title} {hit.content}".lower()
            if domain.lower() not in text and domain.lower() not in hit.url.lower():
                continue
            if (
                any(
                    marker in text
                    for marker in (
                        "first.last@",
                        "[first].[last]",
                        "jane.doe@",
                        "john.doe@",
                        "firstname.lastname@",
                    )
                )
                and hit.url not in first_last_urls
            ):
                first_last_urls.append(hit.url)
        if len(first_last_urls) >= 2:
            return "first.last", first_last_urls
        return None, []

    @staticmethod
    def _merge_candidate(
        candidates_map: dict[str, _WorkingCandidate],
        cand: ParsedContactCandidate,
        *,
        email_type: EmailType,
        discovery_method: str,
    ) -> None:
        primary_email = cand.emails[0] if cand.emails else None
        if primary_email and is_role_inbox(primary_email):
            key = f"role:{primary_email}"
        elif primary_email:
            key = f"person:{normalize_person_name(cand.name)}:{primary_email}"
        else:
            key = f"person:{normalize_person_name(cand.name)}"

        src = SourceRecord(
            source_url=cand.source_url,
            source_title=cand.source_title,
            evidence_snippet=cand.evidence_snippet,
            discovery_method=discovery_method,
        )

        existing = candidates_map.get(key)
        if existing is None:
            candidates_map[key] = _WorkingCandidate(
                name=cand.name,
                designation=cand.designation,
                department=cand.department,
                location=cand.location,
                profile_url=cand.profile_url,
                email=primary_email,
                email_type=email_type if primary_email else EmailType.NOT_FOUND,
                hr_priority=cand.hr_priority,
                india_match=cand.india_match,
                company_match=cand.company_match,
                sources=[src],
            )
            return

        if not existing.designation and cand.designation:
            existing.designation = cand.designation
        if not existing.department and cand.department:
            existing.department = cand.department
        if not existing.location and cand.location:
            existing.location = cand.location
        if not existing.profile_url and cand.profile_url:
            existing.profile_url = cand.profile_url
        if primary_email and (
            existing.email is None or existing.email_type == EmailType.PATTERN_INFERRED
        ):
            existing.email = primary_email
            existing.email_type = email_type
        existing.hr_priority = max(existing.hr_priority, cand.hr_priority)
        existing.india_match = existing.india_match or cand.india_match
        if all(s.source_url != src.source_url for s in existing.sources):
            existing.sources.append(src)

    def _merge_llm_contacts(
        self,
        llm_contacts: list[dict[str, object]],
        hits: list[SearchHit],
        company: CompanyRecord,
        resolved_domain: str | None,
        candidates_map: dict[str, _WorkingCandidate],
    ) -> None:
        all_snippet_text = "\n".join(f"{h.title} {h.content} {h.url}" for h in hits).lower()
        for item in llm_contacts:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not is_plausible_person_name(name, company.name):
                continue
            idx_raw = item.get("source_index")
            idx = int(idx_raw) if isinstance(idx_raw, int) and 0 <= idx_raw < len(hits) else 0
            hit = hits[idx]
            if not _mentions_company(f"{hit.title} {hit.content}", company.name, resolved_domain):
                continue

            # Strict verification: only accept email/profile_url if verbatim present in snippets
            raw_email = item.get("email")
            verified_email: str | None = None
            if isinstance(raw_email, str) and "@" in raw_email:
                cand_email = raw_email.strip().lower()
                if (
                    cand_email in all_snippet_text
                    and not is_placeholder_email(cand_email)
                    and not re.search(r"@(gmail|yahoo|hotmail|outlook)\.com$", cand_email)
                ):
                    verified_email = cand_email

            raw_profile = item.get("profile_url")
            verified_profile: str | None = None
            if isinstance(raw_profile, str) and raw_profile.strip().lower() in all_snippet_text:
                verified_profile = raw_profile.strip()

            designation = str(item.get("designation") or "").strip()
            department = str(item.get("department") or "").strip()
            loc = str(item.get("location") or "").strip()
            _, inferred_dept, prio = classify_hr_relevance(f"{designation} {department}")

            e_type = EmailType.NOT_FOUND
            if verified_email:
                if is_role_inbox(verified_email):
                    e_type = EmailType.ROLE_INBOX
                elif resolved_domain and domains_match(
                    extract_domain(hit.url), resolved_domain
                ):
                    e_type = EmailType.PUBLIC_OFFICIAL
                else:
                    e_type = EmailType.PUBLIC_EXTERNAL

            self._merge_candidate(
                candidates_map,
                ParsedContactCandidate(
                    name=name,
                    designation=designation,
                    department=department or inferred_dept,
                    location=loc or detect_india_location(hit.content),
                    profile_url=verified_profile,
                    emails=[verified_email] if verified_email else [],
                    hr_priority=prio,
                    india_match=bool(detect_india_location(f"{loc} {hit.content}")),
                    company_match=True,
                    source_url=hit.url,
                    source_title=hit.title[:240],
                    evidence_snippet=hit.content[:500],
                ),
                email_type=e_type,
                discovery_method="llm_assisted_verified",
            )
