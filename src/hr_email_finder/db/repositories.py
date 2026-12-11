"""Repository layer for companies, contacts, sources, history, cache, and settings."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from hr_email_finder.config import AppConfig, mask_secret
from hr_email_finder.db.connection import Database
from hr_email_finder.models import (
    CompanyRecord,
    ContactRecord,
    EmailType,
    OutreachStatus,
    PublicSettingsResponse,
    SavedContactInfo,
    SearchHistoryRecord,
    SearchMode,
    SettingsPayload,
    SourceRecord,
    VerificationStatus,
)

_COMPANY_SUFFIX_RE = re.compile(
    r"\b(inc|incorporated|ltd|limited|llc|llp|pvt|private|corp|corporation|co|plc|gmbh|sa|sas)\b\.?",
    re.IGNORECASE,
)


def normalize_company_name(name: str) -> str:
    cleaned = _COMPANY_SUFFIX_RE.sub("", name.strip().lower())
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned).strip()
    return cleaned or name.strip().lower()


def normalize_person_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", name.strip().lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_profile_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip().rstrip("/").lower()
    cleaned = re.sub(r"^https?://(www\.)?", "", cleaned)
    return cleaned.split("?")[0] or None


def names_compatible(a: str, b: str) -> bool:
    """Check whether two normalized person names refer plausibly to the same person."""
    na = normalize_person_name(a)
    nb = normalize_person_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    tokens_a = na.split()
    tokens_b = nb.split()
    # Require matching last name and matching first name or initial
    if len(tokens_a) >= 2 and len(tokens_b) >= 2 and tokens_a[-1] == tokens_b[-1]:
        return tokens_a[0] == tokens_b[0] or (
            len(tokens_a[0]) == 1 and tokens_b[0].startswith(tokens_a[0])
        ) or (len(tokens_b[0]) == 1 and tokens_a[0].startswith(tokens_b[0]))
    return False


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


class Repository:
    """Data-access repository backed by SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ── Companies ──────────────────────────────────────────────────────────

    def upsert_company(
        self,
        *,
        name: str,
        website: str | None = None,
        domain: str | None = None,
        location: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> CompanyRecord:
        norm_name = normalize_company_name(name)
        clean_domain = domain.strip().lower() if domain else None
        evidence_json = json.dumps(evidence) if evidence is not None else None

        with self.db.transaction() as conn:
            existing: sqlite3.Row | None = None
            if clean_domain:
                existing = conn.execute(
                    "SELECT * FROM companies WHERE lower(domain) = ? LIMIT 1;",
                    (clean_domain,),
                ).fetchone()
            if existing is None:
                candidate = conn.execute(
                    "SELECT * FROM companies WHERE normalized_name = ? LIMIT 1;",
                    (norm_name,),
                ).fetchone()
                if candidate is not None:
                    cand_domain = (candidate["domain"] or "").lower()
                    # Avoid conflating distinct companies with similar names if domains differ
                    if not clean_domain or not cand_domain or cand_domain == clean_domain:
                        existing = candidate

            if existing is not None:
                new_website = website or existing["website"]
                new_domain = clean_domain or existing["domain"]
                new_location = location or existing["location"]
                new_evidence = evidence_json or existing["evidence_json"]
                conn.execute(
                    """
                    UPDATE companies
                       SET website = ?, domain = ?, location = ?, evidence_json = ?
                     WHERE id = ?;
                    """,
                    (new_website, new_domain, new_location, new_evidence, existing["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM companies WHERE id = ?;", (existing["id"],)
                ).fetchone()
            else:
                cur = conn.execute(
                    """
                    INSERT INTO companies (
                        name, normalized_name, website, domain, location, evidence_json
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (name.strip(), norm_name, website, clean_domain, location, evidence_json),
                )
                row = conn.execute(
                    "SELECT * FROM companies WHERE id = ?;", (cur.lastrowid,)
                ).fetchone()

        assert row is not None
        return self._row_to_company(row)

    def get_company(self, company_id: int) -> CompanyRecord | None:
        row = self.db.fetchone("SELECT * FROM companies WHERE id = ?;", (company_id,))
        return self._row_to_company(row) if row else None

    @staticmethod
    def _row_to_company(row: sqlite3.Row) -> CompanyRecord:
        return CompanyRecord(
            id=int(row["id"]),
            name=str(row["name"]),
            normalized_name=str(row["normalized_name"]),
            website=row["website"],
            domain=row["domain"],
            location=row["location"],
            evidence_json=row["evidence_json"],
            created_at=str(row["created_at"]),
        )

    # ── Contacts & Sources ─────────────────────────────────────────────────

    def upsert_contact(
        self,
        *,
        company_id: int,
        name: str,
        designation: str = "",
        department: str = "",
        location: str = "",
        profile_url: str | None = None,
        email: str | None = None,
        email_type: EmailType = EmailType.NOT_FOUND,
        verification_status: VerificationStatus = VerificationStatus.NOT_FOUND,
        confidence_score: int = 0,
        confidence_reason: str = "",
        validation_metadata: dict[str, Any] | None = None,
        sources: list[SourceRecord] | None = None,
        is_demo: bool = False,
    ) -> ContactRecord:
        clean_name = name.strip()
        norm_name = normalize_person_name(clean_name)
        clean_email = email.strip().lower() if email and email.strip() else None
        norm_profile = normalize_profile_url(profile_url)
        meta_json = json.dumps(validation_metadata or {})
        now = _now_iso()

        with self.db.transaction() as conn:
            existing = self._find_matching_contact(
                conn,
                company_id=company_id,
                norm_name=norm_name,
                clean_email=clean_email,
                email_type=email_type,
                norm_profile=norm_profile,
            )

            if existing is not None:
                contact_id = int(existing["id"])
                existing_score = int(existing["confidence_score"])
                existing_email = existing["email"]
                # Prefer real publicly found emails over inferred/empty
                should_replace_email = (
                    clean_email is not None
                    and (
                        existing_email is None
                        or (
                            existing["email_type"] == EmailType.PATTERN_INFERRED.value
                            and email_type != EmailType.PATTERN_INFERRED
                        )
                        or confidence_score >= existing_score
                    )
                )
                new_email = clean_email if should_replace_email else existing_email
                new_email_type = (
                    email_type.value if should_replace_email else existing["email_type"]
                )
                new_status = (
                    verification_status.value
                    if should_replace_email
                    else existing["verification_status"]
                )
                new_score = (
                    max(confidence_score, existing_score)
                    if should_replace_email
                    else existing_score
                )
                new_reason = (
                    confidence_reason
                    if (should_replace_email and confidence_reason)
                    else existing["confidence_reason"]
                )
                new_designation = designation.strip() or existing["designation"]
                new_department = department.strip() or existing["department"]
                new_location = location.strip() or existing["location"]
                new_profile = profile_url or existing["profile_url"]
                new_meta = (
                    meta_json if should_replace_email else existing["validation_metadata_json"]
                )

                conn.execute(
                    """
                    UPDATE contacts
                       SET designation = ?,
                           department = ?,
                           location = ?,
                           profile_url = ?,
                           email = ?,
                           email_type = ?,
                           verification_status = ?,
                           confidence_score = ?,
                           confidence_reason = ?,
                           validation_metadata_json = ?,
                           last_checked_at = ?,
                           updated_at = ?
                     WHERE id = ?;
                    """,
                    (
                        new_designation,
                        new_department,
                        new_location,
                        new_profile,
                        new_email,
                        new_email_type,
                        new_status,
                        new_score,
                        new_reason,
                        new_meta,
                        now,
                        now,
                        contact_id,
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO contacts (
                        company_id, name, normalized_name, designation, department,
                        location, profile_url, email, email_type, verification_status,
                        confidence_score, confidence_reason, validation_metadata_json,
                        is_demo, last_checked_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        company_id,
                        clean_name,
                        norm_name,
                        designation.strip(),
                        department.strip(),
                        location.strip(),
                        profile_url,
                        clean_email,
                        email_type.value,
                        verification_status.value,
                        confidence_score,
                        confidence_reason,
                        meta_json,
                        1 if is_demo else 0,
                        now,
                        now,
                        now,
                    ),
                )
                assert cur.lastrowid is not None
                contact_id = int(cur.lastrowid)

            if sources:
                for src in sources:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO sources (
                            contact_id, source_url, source_title, evidence_snippet, discovery_method
                        ) VALUES (?, ?, ?, ?, ?);
                        """,
                        (
                            contact_id,
                            src.source_url,
                            src.source_title[:300],
                            src.evidence_snippet[:1000],
                            src.discovery_method,
                        ),
                    )

        record = self.get_contact(contact_id)
        assert record is not None
        return record

    def _find_matching_contact(
        self,
        conn: sqlite3.Connection,
        *,
        company_id: int,
        norm_name: str,
        clean_email: str | None,
        email_type: EmailType,
        norm_profile: str | None,
    ) -> sqlite3.Row | None:
        # 1. Exact email match within same company (check name compatibility unless role inbox)
        if clean_email:
            rows = conn.execute(
                "SELECT * FROM contacts WHERE company_id = ? AND lower(email) = ?;",
                (company_id, clean_email),
            ).fetchall()
            for r in rows:
                if (
                    email_type == EmailType.ROLE_INBOX
                    or r["email_type"] == EmailType.ROLE_INBOX.value
                ):
                    return cast(sqlite3.Row, r)
                if names_compatible(str(r["normalized_name"]), norm_name):
                    return cast(sqlite3.Row, r)

        # 2. Exact profile URL match within same company with compatible name
        if norm_profile:
            rows = conn.execute(
                "SELECT * FROM contacts WHERE company_id = ? AND profile_url IS NOT NULL;",
                (company_id,),
            ).fetchall()
            for r in rows:
                if normalize_profile_url(r["profile_url"]) == norm_profile and (
                    names_compatible(str(r["normalized_name"]), norm_name)
                ):
                    return cast(sqlite3.Row, r)

        # 3. Exact normalized full name match (>=2 tokens) when email isn't conflicting
        if len(norm_name.split()) >= 2:
            rows = conn.execute(
                "SELECT * FROM contacts WHERE company_id = ? AND normalized_name = ?;",
                (company_id, norm_name),
            ).fetchall()
            for r in rows:
                existing_email = (r["email"] or "").lower() or None
                if existing_email is None or clean_email is None or existing_email == clean_email:
                    return cast(sqlite3.Row, r)
        return None

    def get_contact(self, contact_id: int) -> ContactRecord | None:
        row = self.db.fetchone(
            """
            SELECT c.*, co.name AS company_name, co.domain AS company_domain,
                   co.website AS company_website,
                   sc.id AS saved_id, sc.notes AS saved_notes,
                   sc.outreach_status AS saved_outreach_status,
                   sc.follow_up_date AS saved_follow_up_date,
                   sc.updated_at AS saved_updated_at
              FROM contacts c
              JOIN companies co ON co.id = c.company_id
         LEFT JOIN saved_contacts sc ON sc.contact_id = c.id
             WHERE c.id = ?;
            """,
            (contact_id,),
        )
        if row is None:
            return None
        sources = self._get_sources_for_contacts([contact_id]).get(contact_id, [])
        return self._row_to_contact(row, sources)

    def list_contacts(
        self,
        *,
        company: str | None = None,
        status: str | None = None,
        email_type: str | None = None,
        saved_only: bool = False,
        include_demo: bool = True,
        search_query: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ContactRecord]:
        clauses: list[str] = []
        params: list[object] = []

        if not include_demo:
            clauses.append("c.is_demo = 0")
        if company:
            clauses.append("(lower(co.name) LIKE ? OR lower(COALESCE(co.domain, '')) LIKE ?)")
            like = f"%{company.strip().lower()}%"
            params.extend([like, like])
        if status:
            clauses.append("c.verification_status = ?")
            params.append(status)
        if email_type:
            clauses.append("c.email_type = ?")
            params.append(email_type)
        if saved_only:
            clauses.append("sc.id IS NOT NULL")
        if search_query:
            q = f"%{search_query.strip().lower()}%"
            clauses.append(
                "(lower(c.name) LIKE ? OR lower(c.designation) LIKE ? "
                "OR lower(COALESCE(c.email, '')) LIKE ? OR lower(co.name) LIKE ?)"
            )
            params.extend([q, q, q, q])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT c.*, co.name AS company_name, co.domain AS company_domain,
                   co.website AS company_website,
                   sc.id AS saved_id, sc.notes AS saved_notes,
                   sc.outreach_status AS saved_outreach_status,
                   sc.follow_up_date AS saved_follow_up_date,
                   sc.updated_at AS saved_updated_at
              FROM contacts c
              JOIN companies co ON co.id = c.company_id
         LEFT JOIN saved_contacts sc ON sc.contact_id = c.id
             {where_sql}
          ORDER BY c.confidence_score DESC, c.updated_at DESC, c.id DESC
             LIMIT ? OFFSET ?;
        """
        params.extend([limit, offset])
        rows = self.db.fetchall(sql, tuple(params))
        ids = [int(r["id"]) for r in rows]
        sources_map = self._get_sources_for_contacts(ids)
        return [self._row_to_contact(r, sources_map.get(int(r["id"]), [])) for r in rows]

    def _get_sources_for_contacts(self, contact_ids: list[int]) -> dict[int, list[SourceRecord]]:
        if not contact_ids:
            return {}
        placeholders = ",".join("?" for _ in contact_ids)
        rows = self.db.fetchall(
            f"SELECT * FROM sources WHERE contact_id IN ({placeholders}) ORDER BY id ASC;",
            tuple(contact_ids),
        )
        grouped: dict[int, list[SourceRecord]] = {}
        for r in rows:
            cid = int(r["contact_id"])
            grouped.setdefault(cid, []).append(
                SourceRecord(
                    id=int(r["id"]),
                    contact_id=cid,
                    source_url=str(r["source_url"]),
                    source_title=str(r["source_title"]),
                    evidence_snippet=str(r["evidence_snippet"]),
                    discovery_method=str(r["discovery_method"]),
                    discovered_at=str(r["discovered_at"]),
                )
            )
        return grouped

    @staticmethod
    def _row_to_contact(row: sqlite3.Row, sources: list[SourceRecord]) -> ContactRecord:
        saved_info: SavedContactInfo | None = None
        if row["saved_id"] is not None:
            saved_info = SavedContactInfo(
                id=int(row["saved_id"]),
                contact_id=int(row["id"]),
                notes=str(row["saved_notes"] or ""),
                outreach_status=OutreachStatus(str(row["saved_outreach_status"])),
                follow_up_date=row["saved_follow_up_date"],
                updated_at=str(row["saved_updated_at"]),
            )
        try:
            meta = json.loads(row["validation_metadata_json"] or "{}")
        except json.JSONDecodeError:
            meta = {}

        return ContactRecord(
            id=int(row["id"]),
            company_id=int(row["company_id"]),
            company_name=str(row["company_name"]),
            company_domain=row["company_domain"],
            company_website=row["company_website"],
            name=str(row["name"]),
            designation=str(row["designation"] or ""),
            department=str(row["department"] or ""),
            location=str(row["location"] or ""),
            profile_url=row["profile_url"],
            email=row["email"],
            email_type=EmailType(str(row["email_type"])),
            verification_status=VerificationStatus(str(row["verification_status"])),
            confidence_score=int(row["confidence_score"]),
            confidence_reason=str(row["confidence_reason"] or ""),
            validation_metadata=meta,
            is_demo=bool(row["is_demo"]),
            is_saved=saved_info is not None,
            saved_info=saved_info,
            sources=sources,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    # ── Saved Contacts & Updates ───────────────────────────────────────────

    def save_contact(
        self,
        contact_id: int,
        *,
        notes: str = "",
        outreach_status: OutreachStatus = OutreachStatus.NOT_CONTACTED,
        follow_up_date: str | None = None,
    ) -> ContactRecord | None:
        if self.get_contact(contact_id) is None:
            return None
        now = _now_iso()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM saved_contacts WHERE contact_id = ?;", (contact_id,)
            ).fetchone()
            if existing is not None:
                conn.execute(
                    """
                    UPDATE saved_contacts
                       SET notes = ?, outreach_status = ?, follow_up_date = ?, updated_at = ?
                     WHERE contact_id = ?;
                    """,
                    (notes, outreach_status.value, follow_up_date, now, contact_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO saved_contacts (
                        contact_id, notes, outreach_status, follow_up_date, updated_at
                    ) VALUES (?, ?, ?, ?, ?);
                    """,
                    (contact_id, notes, outreach_status.value, follow_up_date, now),
                )
        return self.get_contact(contact_id)

    def unsave_contact(self, contact_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM saved_contacts WHERE contact_id = ?;", (contact_id,)
            )
            return cur.rowcount > 0

    def update_contact(
        self,
        contact_id: int,
        *,
        notes: str | None = None,
        outreach_status: OutreachStatus | None = None,
        follow_up_date: str | None = None,
        designation: str | None = None,
        department: str | None = None,
    ) -> ContactRecord | None:
        existing = self.get_contact(contact_id)
        if existing is None:
            return None
        now = _now_iso()
        with self.db.transaction() as conn:
            if designation is not None or department is not None:
                conn.execute(
                    """
                    UPDATE contacts
                       SET designation = ?, department = ?, updated_at = ?
                     WHERE id = ?;
                    """,
                    (
                        designation if designation is not None else existing.designation,
                        department if department is not None else existing.department,
                        now,
                        contact_id,
                    ),
                )

            if notes is not None or outreach_status is not None or follow_up_date is not None:
                saved = existing.saved_info
                new_notes = notes if notes is not None else (saved.notes if saved else "")
                new_status = (
                    outreach_status.value
                    if outreach_status is not None
                    else (
                        saved.outreach_status.value
                        if saved
                        else OutreachStatus.NOT_CONTACTED.value
                    )
                )
                new_follow_up = (
                    follow_up_date
                    if follow_up_date is not None
                    else (saved.follow_up_date if saved else None)
                )
                if saved is not None:
                    conn.execute(
                        """
                        UPDATE saved_contacts
                           SET notes = ?, outreach_status = ?, follow_up_date = ?, updated_at = ?
                         WHERE contact_id = ?;
                        """,
                        (new_notes, new_status, new_follow_up, now, contact_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO saved_contacts (
                            contact_id, notes, outreach_status, follow_up_date, updated_at
                        ) VALUES (?, ?, ?, ?, ?);
                        """,
                        (contact_id, new_notes, new_status, new_follow_up, now),
                    )
        return self.get_contact(contact_id)

    # ── Search History ─────────────────────────────────────────────────────

    def create_search_history(
        self,
        *,
        company_name: str,
        person_name: str | None,
        search_mode: SearchMode,
        search_parameters: dict[str, Any],
        results_count: int = 0,
        status: str = "completed",
        error_message: str | None = None,
        contact_ids: list[int] | None = None,
    ) -> SearchHistoryRecord:
        params_json = json.dumps(search_parameters)
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO search_history (
                    company_name, person_name, search_mode, search_parameters,
                    results_count, status, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    company_name,
                    person_name,
                    search_mode.value,
                    params_json,
                    results_count,
                    status,
                    error_message,
                ),
            )
            assert cur.lastrowid is not None
            history_id = int(cur.lastrowid)
            if contact_ids:
                for cid in contact_ids:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO search_run_contacts (search_history_id, contact_id)
                        VALUES (?, ?);
                        """,
                        (history_id, cid),
                    )
            row = conn.execute(
                "SELECT * FROM search_history WHERE id = ?;", (history_id,)
            ).fetchone()
        assert row is not None
        return self._row_to_history(row)

    def list_search_history(self, limit: int = 50) -> list[SearchHistoryRecord]:
        rows = self.db.fetchall(
            "SELECT * FROM search_history ORDER BY searched_at DESC, id DESC LIMIT ?;",
            (limit,),
        )
        return [self._row_to_history(r) for r in rows]

    def get_search_history_contacts(self, history_id: int) -> list[ContactRecord]:
        rows = self.db.fetchall(
            """
            SELECT c.*, co.name AS company_name, co.domain AS company_domain,
                   co.website AS company_website,
                   sc.id AS saved_id, sc.notes AS saved_notes,
                   sc.outreach_status AS saved_outreach_status,
                   sc.follow_up_date AS saved_follow_up_date,
                   sc.updated_at AS saved_updated_at
              FROM search_run_contacts src
              JOIN contacts c ON c.id = src.contact_id
              JOIN companies co ON co.id = c.company_id
         LEFT JOIN saved_contacts sc ON sc.contact_id = c.id
             WHERE src.search_history_id = ?
          ORDER BY c.confidence_score DESC, c.id ASC;
            """,
            (history_id,),
        )
        ids = [int(r["id"]) for r in rows]
        sources_map = self._get_sources_for_contacts(ids)
        return [self._row_to_contact(r, sources_map.get(int(r["id"]), [])) for r in rows]

    def delete_search_history(self, history_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM search_history WHERE id = ?;", (history_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_history(row: sqlite3.Row) -> SearchHistoryRecord:
        try:
            params = json.loads(row["search_parameters"] or "{}")
        except json.JSONDecodeError:
            params = {}
        return SearchHistoryRecord(
            id=int(row["id"]),
            company_name=str(row["company_name"]),
            person_name=row["person_name"],
            search_mode=SearchMode(str(row["search_mode"])),
            search_parameters=params,
            results_count=int(row["results_count"]),
            status=str(row["status"]),
            error_message=row["error_message"],
            searched_at=str(row["searched_at"]),
        )

    # ── Overview Stats ─────────────────────────────────────────────────────

    def get_overview_stats(self) -> dict[str, int]:
        row = self.db.fetchone(
            """
            SELECT
                COUNT(*) AS total_contacts,
                COALESCE(
                    SUM(CASE WHEN verification_status = 'Publicly Found' THEN 1 ELSE 0 END), 0
                ) AS publicly_found_emails,
                COALESCE(
                    SUM(CASE WHEN verification_status = 'Pattern Inferred' THEN 1 ELSE 0 END), 0
                ) AS inferred_emails,
                (SELECT COUNT(*) FROM companies) AS companies_searched,
                (SELECT COUNT(*) FROM saved_contacts) AS saved_contacts,
                (SELECT COUNT(*) FROM search_history) AS total_searches
              FROM contacts;
            """
        )
        assert row is not None
        return {
            "total_contacts": int(row["total_contacts"]),
            "publicly_found_emails": int(row["publicly_found_emails"]),
            "inferred_emails": int(row["inferred_emails"]),
            "companies_searched": int(row["companies_searched"]),
            "saved_contacts": int(row["saved_contacts"]),
            "total_searches": int(row["total_searches"]),
        }

    # ── Cache & Provider Usage ─────────────────────────────────────────────

    def get_cached_search(self, cache_key: str) -> dict[str, Any] | None:
        now = _now_iso()
        row = self.db.fetchone(
            "SELECT response_json, expires_at FROM search_cache WHERE cache_key = ?;",
            (cache_key,),
        )
        if row is None:
            return None
        if str(row["expires_at"]) <= now:
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM search_cache WHERE cache_key = ?;", (cache_key,))
            return None
        try:
            data = json.loads(str(row["response_json"]))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    def set_cached_search(
        self,
        *,
        cache_key: str,
        provider: str,
        query: str,
        response: dict[str, Any],
        ttl_hours: int = 24,
    ) -> None:
        now = datetime.now(UTC)
        expires = now + timedelta(hours=ttl_hours)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO search_cache (
                    cache_key, provider, query, response_json, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    response_json = excluded.response_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at;
                """,
                (
                    cache_key,
                    provider,
                    query,
                    json.dumps(response),
                    now.strftime("%Y-%m-%d %H:%M:%S"),
                    expires.strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )

    def log_provider_usage(
        self,
        *,
        provider: str,
        operation: str,
        request_count: int = 1,
        estimated_credits: float = 0.0,
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO provider_usage (provider, operation, request_count, estimated_credits)
                VALUES (?, ?, ?, ?);
                """,
                (provider, operation, request_count, estimated_credits),
            )

    def get_provider_usage_summary(self) -> dict[str, Any]:
        row = self.db.fetchone(
            """
            SELECT COALESCE(SUM(request_count), 0) AS total_requests,
                   COALESCE(SUM(estimated_credits), 0.0) AS total_credits
              FROM provider_usage;
            """
        )
        assert row is not None
        return {
            "total_requests": int(row["total_requests"]),
            "total_credits": round(float(row["total_credits"]), 2),
        }

    # ── Settings Overlay ───────────────────────────────────────────────────

    def get_effective_settings(self, base_config: AppConfig) -> SettingsPayload:
        rows = self.db.fetchall("SELECT key, value FROM app_settings;")
        stored = {str(r["key"]): str(r["value"]) for r in rows}

        def _bool(key: str, default: bool) -> bool:
            if key not in stored:
                return default
            return stored[key].lower() in {"1", "true", "yes", "on"}

        def _int(key: str, default: int) -> int:
            if key not in stored:
                return default
            try:
                return int(stored[key])
            except ValueError:
                return default

        return SettingsPayload(
            freellmapi_base_url=stored.get("freellmapi_base_url", base_config.freellmapi_base_url),
            freellmapi_api_key=stored.get("freellmapi_api_key", base_config.freellmapi_api_key),
            freellmapi_model=stored.get("freellmapi_model", base_config.freellmapi_model),
            search_engine=stored.get("search_engine", base_config.search_engine),
            max_results_per_query=_int("max_results_per_query", base_config.max_results_per_query),
            cache_enabled=_bool("cache_enabled", base_config.cache_enabled),
            cache_ttl_hours=_int("cache_ttl_hours", base_config.cache_ttl_hours),
            default_location=stored.get("default_location", base_config.default_location),
            enable_llm_extraction=_bool(
                "enable_llm_extraction", base_config.enable_llm_extraction
            ),
            enable_grounding_fallback=_bool(
                "enable_grounding_fallback", base_config.enable_grounding_fallback
            ),
        )

    def get_public_settings(self, base_config: AppConfig) -> PublicSettingsResponse:
        eff = self.get_effective_settings(base_config)
        key = eff.freellmapi_api_key or ""
        return PublicSettingsResponse(
            freellmapi_base_url=eff.freellmapi_base_url,
            has_api_key=bool(key.strip()),
            api_key_preview=mask_secret(key),
            freellmapi_model=eff.freellmapi_model,
            search_engine=eff.search_engine,
            max_results_per_query=eff.max_results_per_query,
            cache_enabled=eff.cache_enabled,
            cache_ttl_hours=eff.cache_ttl_hours,
            default_location=eff.default_location,
            enable_llm_extraction=eff.enable_llm_extraction,
            enable_grounding_fallback=eff.enable_grounding_fallback,
        )

    def save_settings(
        self, payload: SettingsPayload, base_config: AppConfig
    ) -> PublicSettingsResponse:
        existing = self.get_effective_settings(base_config)
        # Keep existing API key if UI sends None or empty sentinel when unchanged
        api_key = (
            payload.freellmapi_api_key
            if payload.freellmapi_api_key is not None
            else (existing.freellmapi_api_key or "")
        )
        pairs = {
            "freellmapi_base_url": payload.freellmapi_base_url.strip().rstrip("/"),
            "freellmapi_api_key": api_key.strip(),
            "freellmapi_model": payload.freellmapi_model.strip(),
            "search_engine": payload.search_engine.strip() or "auto",
            "max_results_per_query": str(payload.max_results_per_query),
            "cache_enabled": "true" if payload.cache_enabled else "false",
            "cache_ttl_hours": str(payload.cache_ttl_hours),
            "default_location": payload.default_location.strip() or "India",
            "enable_llm_extraction": "true" if payload.enable_llm_extraction else "false",
            "enable_grounding_fallback": "true" if payload.enable_grounding_fallback else "false",
        }
        now = _now_iso()
        with self.db.transaction() as conn:
            for k, v in pairs.items():
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at;
                    """,
                    (k, v, now),
                )
        return self.get_public_settings(base_config)
