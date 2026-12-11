"""Versioned SQLite schema migrations."""

from __future__ import annotations

from dataclasses import dataclass

from hr_email_finder.db.connection import Database


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


MIGRATIONS: list[Migration] = [
    Migration(
        version=1,
        name="001_initial_schema",
        sql="""
        CREATE TABLE IF NOT EXISTS companies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            website TEXT,
            domain TEXT,
            location TEXT,
            evidence_json TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            designation TEXT NOT NULL DEFAULT '',
            department TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            profile_url TEXT,
            email TEXT,
            email_type TEXT NOT NULL DEFAULT 'not_found',
            verification_status TEXT NOT NULL DEFAULT 'Not Found',
            confidence_score INTEGER NOT NULL DEFAULT 0,
            confidence_reason TEXT NOT NULL DEFAULT '',
            validation_metadata_json TEXT NOT NULL DEFAULT '{}',
            is_demo INTEGER NOT NULL DEFAULT 0,
            last_checked_at TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
            source_url TEXT NOT NULL,
            source_title TEXT NOT NULL DEFAULT '',
            evidence_snippet TEXT NOT NULL DEFAULT '',
            discovery_method TEXT NOT NULL,
            discovered_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            person_name TEXT,
            search_mode TEXT NOT NULL DEFAULT 'company',
            search_parameters TEXT NOT NULL DEFAULT '{}',
            results_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'completed',
            error_message TEXT,
            searched_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS search_run_contacts (
            search_history_id INTEGER NOT NULL REFERENCES search_history(id) ON DELETE CASCADE,
            contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
            PRIMARY KEY (search_history_id, contact_id)
        );

        CREATE TABLE IF NOT EXISTS saved_contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL UNIQUE REFERENCES contacts(id) ON DELETE CASCADE,
            notes TEXT NOT NULL DEFAULT '',
            outreach_status TEXT NOT NULL DEFAULT 'Not Contacted',
            follow_up_date TEXT,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS provider_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            operation TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 1,
            estimated_credits REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS search_cache (
            cache_key TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            query TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """,
    ),
    Migration(
        version=2,
        name="002_indexes",
        sql="""
        CREATE INDEX IF NOT EXISTS idx_companies_norm_name ON companies(normalized_name);
        CREATE INDEX IF NOT EXISTS idx_companies_domain ON companies(domain);
        CREATE INDEX IF NOT EXISTS idx_contacts_company_id
            ON contacts(company_id);
        CREATE INDEX IF NOT EXISTS idx_contacts_company_email
            ON contacts(company_id, lower(email));
        CREATE INDEX IF NOT EXISTS idx_contacts_company_name
            ON contacts(company_id, normalized_name);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_sources_unique
            ON sources(contact_id, source_url, discovery_method);
        CREATE INDEX IF NOT EXISTS idx_search_history_time ON search_history(searched_at DESC);
        CREATE INDEX IF NOT EXISTS idx_search_cache_expires ON search_cache(expires_at);
        """,
    ),
]

CURRENT_SCHEMA_VERSION = MIGRATIONS[-1].version


def get_schema_version(db: Database) -> int:
    """Return the highest applied migration version, or 0 if uninitialized."""
    row = db.fetchone(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations';"
    )
    if row is None:
        return 0
    ver_row = db.fetchone("SELECT COALESCE(MAX(version), 0) AS ver FROM schema_migrations;")
    return int(ver_row["ver"]) if ver_row else 0


def run_migrations(db: Database) -> list[int]:
    """Apply any pending migrations in version order and return applied versions."""
    applied: list[int] = []
    with db.transaction() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """
        )
        rows = conn.execute("SELECT version FROM schema_migrations;").fetchall()
        existing = {int(r["version"]) for r in rows}

        for migration in MIGRATIONS:
            if migration.version in existing:
                continue
            conn.executescript(migration.sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?, ?);",
                (migration.version, migration.name),
            )
            applied.append(migration.version)
    return applied
