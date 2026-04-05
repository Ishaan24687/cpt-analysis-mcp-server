"""
Database schema and connection management for the CPT analysis system.

Uses SQLite so the entire thing runs locally with zero setup.
In production this would be Azure SQL or Postgres, but for a demo
SQLite keeps the focus on the MCP integration rather than infra.
"""

import os
import sqlite3
from pathlib import Path

DB_PATH = os.getenv(
    "CPT_DB_PATH",
    str(Path(__file__).parent.parent / "cpt_analysis.db"),
)


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_schema(conn: sqlite3.Connection):
    """Create all tables if they don't exist."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS cpt_codes (
            code           TEXT PRIMARY KEY,
            description    TEXT NOT NULL,
            category       TEXT NOT NULL,
            subcategory    TEXT,
            medicare_rate  REAL NOT NULL,
            avg_commercial_rate REAL,
            rvu_work       REAL,
            rvu_practice   REAL,
            rvu_malpractice REAL,
            status         TEXT DEFAULT 'active'
        );

        CREATE TABLE IF NOT EXISTS payers (
            payer_id       TEXT PRIMARY KEY,
            payer_name     TEXT NOT NULL,
            payer_type     TEXT NOT NULL,
            fee_schedule_multiplier REAL NOT NULL,
            network_size   INTEGER,
            region         TEXT
        );

        CREATE TABLE IF NOT EXISTS payer_rates (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            payer_id       TEXT NOT NULL REFERENCES payers(payer_id),
            cpt_code       TEXT NOT NULL REFERENCES cpt_codes(code),
            contracted_rate REAL NOT NULL,
            effective_date TEXT NOT NULL,
            expiration_date TEXT,
            rate_type      TEXT DEFAULT 'fee_schedule',
            UNIQUE(payer_id, cpt_code, effective_date)
        );

        CREATE TABLE IF NOT EXISTS claims (
            claim_id       TEXT PRIMARY KEY,
            member_id      TEXT NOT NULL,
            provider_npi   TEXT NOT NULL,
            payer_id       TEXT NOT NULL REFERENCES payers(payer_id),
            cpt_code       TEXT NOT NULL REFERENCES cpt_codes(code),
            diagnosis_code TEXT,
            place_of_service TEXT,
            service_date   TEXT NOT NULL,
            submission_date TEXT NOT NULL,
            billed_amount  REAL NOT NULL,
            allowed_amount REAL,
            paid_amount    REAL,
            member_liability REAL,
            status         TEXT NOT NULL DEFAULT 'pending',
            adjudication_date TEXT,
            provider_specialty TEXT
        );

        CREATE TABLE IF NOT EXISTS denial_reasons (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            claim_id       TEXT NOT NULL REFERENCES claims(claim_id),
            reason_code    TEXT NOT NULL,
            reason_description TEXT NOT NULL,
            category       TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_claims_cpt ON claims(cpt_code);
        CREATE INDEX IF NOT EXISTS idx_claims_payer ON claims(payer_id);
        CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(status);
        CREATE INDEX IF NOT EXISTS idx_claims_service_date ON claims(service_date);
        CREATE INDEX IF NOT EXISTS idx_payer_rates_cpt ON payer_rates(cpt_code);
        CREATE INDEX IF NOT EXISTS idx_denial_reasons_claim ON denial_reasons(claim_id);
    """)
    conn.commit()
