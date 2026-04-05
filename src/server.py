"""
MCP Server for Healthcare CPT Code Analysis.

Exposes tools for querying CPT codes, analyzing claims, comparing payer
reimbursement rates, and detecting pricing anomalies. Designed to connect
to Claude Desktop so an analyst can have natural-language conversations
about healthcare billing data.

Architecture:
  Claude Desktop <-- JSON-RPC over stdio --> This server <--> SQLite DB
"""

import json
import os
import sqlite3
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from src.database import get_connection, init_schema

mcp = FastMCP(
    "cpt-analysis",
    instructions=(
        "Healthcare CPT code analysis server. Provides tools for looking up "
        "CPT codes, querying claims data, analyzing reimbursement rates across "
        "payers, detecting pricing anomalies, and investigating denial patterns."
    ),
)


# ---------------------------------------------------------------------------
# Helper to run queries safely
# ---------------------------------------------------------------------------

def _query(sql: str, params: tuple = ()) -> list[dict]:
    conn = get_connection()
    try:
        cursor = conn.execute(sql, params)
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        conn.close()


def _query_single(sql: str, params: tuple = ()) -> dict | None:
    rows = _query(sql, params)
    return rows[0] if rows else None


# ===========================================================================
# TOOLS — Functions Claude can call to interact with the data
# ===========================================================================

@mcp.tool()
def lookup_cpt_code(code: str) -> str:
    """
    Look up a CPT code and return its details including description,
    category, Medicare rate, average commercial rate, and RVU breakdown.

    Use this when someone asks about a specific CPT code or wants to
    know what a procedure is and how much it costs.

    Args:
        code: The 5-digit CPT code (e.g. "99213", "27447")
    """
    row = _query_single(
        """SELECT c.*,
                  (SELECT COUNT(*) FROM claims WHERE cpt_code = c.code) as total_claims,
                  (SELECT COUNT(*) FROM claims WHERE cpt_code = c.code AND status = 'denied') as denied_claims
           FROM cpt_codes c WHERE c.code = ?""",
        (code,),
    )

    if not row:
        return f"CPT code {code} not found in the database."

    denial_rate = (row["denied_claims"] / row["total_claims"] * 100) if row["total_claims"] > 0 else 0

    payer_rates = _query(
        """SELECT p.payer_name, pr.contracted_rate
           FROM payer_rates pr JOIN payers p ON pr.payer_id = p.payer_id
           WHERE pr.cpt_code = ?
           ORDER BY pr.contracted_rate DESC""",
        (code,),
    )

    rates_text = "\n".join(
        f"  {r['payer_name']}: ${r['contracted_rate']:,.2f}"
        for r in payer_rates
    )

    return (
        f"CPT {row['code']}: {row['description']}\n"
        f"Category: {row['category']} / {row['subcategory']}\n"
        f"Status: {row['status']}\n\n"
        f"Rates:\n"
        f"  Medicare Rate: ${row['medicare_rate']:,.2f}\n"
        f"  Avg Commercial: ${row['avg_commercial_rate']:,.2f}\n\n"
        f"RVU Breakdown:\n"
        f"  Work: {row['rvu_work']}\n"
        f"  Practice Expense: {row['rvu_practice']}\n"
        f"  Malpractice: {row['rvu_malpractice']}\n\n"
        f"Payer Contracted Rates:\n{rates_text}\n\n"
        f"Claims Summary: {row['total_claims']} total, "
        f"{row['denied_claims']} denied ({denial_rate:.1f}% denial rate)"
    )


@mcp.tool()
def query_claims(
    status: str | None = None,
    payer: str | None = None,
    cpt_code: str | None = None,
    category: str | None = None,
    min_amount: float | None = None,
    max_amount: float | None = None,
    limit: int = 25,
) -> str:
    """
    Query and filter claims data with flexible criteria.

    Use this to find specific claims, get a sample of data, or investigate
    particular patterns in the claims.

    Args:
        status: Filter by claim status ("denied", "paid", "partial_paid", "pending")
        payer: Filter by payer ID ("AETNA", "UHC", "CIGNA", "BCBS", "HUMANA", "MEDICARE", "MEDICAID")
        cpt_code: Filter by specific CPT code
        category: Filter by CPT category ("evaluation_management", "surgery", "radiology", "pathology", "medicine")
        min_amount: Minimum billed amount
        max_amount: Maximum billed amount
        limit: Max number of results to return (default 25, max 100)
    """
    limit = min(limit, 100)
    conditions = []
    params = []

    if status:
        conditions.append("cl.status = ?")
        params.append(status)
    if payer:
        conditions.append("cl.payer_id = ?")
        params.append(payer.upper())
    if cpt_code:
        conditions.append("cl.cpt_code = ?")
        params.append(cpt_code)
    if category:
        conditions.append("c.category = ?")
        params.append(category)
    if min_amount is not None:
        conditions.append("cl.billed_amount >= ?")
        params.append(min_amount)
    if max_amount is not None:
        conditions.append("cl.billed_amount <= ?")
        params.append(max_amount)

    where = " AND ".join(conditions) if conditions else "1=1"
    params.append(limit)

    rows = _query(
        f"""SELECT cl.claim_id, cl.payer_id, cl.cpt_code, c.description as procedure_name,
                   cl.diagnosis_code, cl.billed_amount, cl.allowed_amount, cl.paid_amount,
                   cl.status, cl.service_date, cl.provider_specialty
            FROM claims cl
            JOIN cpt_codes c ON cl.cpt_code = c.code
            WHERE {where}
            ORDER BY cl.service_date DESC
            LIMIT ?""",
        tuple(params),
    )

    if not rows:
        return "No claims found matching the specified criteria."

    total = _query_single(
        f"""SELECT COUNT(*) as cnt FROM claims cl
            JOIN cpt_codes c ON cl.cpt_code = c.code
            WHERE {where}""",
        tuple(params[:-1]),
    )

    lines = [f"Found {total['cnt']} matching claims (showing {len(rows)}):\n"]
    for r in rows:
        lines.append(
            f"  {r['claim_id']} | {r['payer_id']} | CPT {r['cpt_code']} ({r['procedure_name']}) | "
            f"Billed: ${r['billed_amount']:,.2f} | Allowed: ${r['allowed_amount']:,.2f} | "
            f"Paid: ${r['paid_amount']:,.2f} | Status: {r['status']} | "
            f"Date: {r['service_date']}"
        )

    return "\n".join(lines)


@mcp.tool()
def analyze_reimbursement(
    category: str | None = None,
    cpt_code: str | None = None,
) -> str:
    """
    Analyze reimbursement rates across all payers for a CPT category or code.
    Shows how each payer's rates compare to Medicare as a benchmark.

    Use this to understand pricing patterns, identify underpaying payers,
    or compare commercial rates to government rates.

    Args:
        category: CPT category ("evaluation_management", "surgery", "radiology", "pathology", "medicine")
        cpt_code: Specific CPT code (overrides category if both provided)
    """
    if cpt_code:
        filter_clause = "WHERE c.code = ?"
        params = (cpt_code,)
        scope = f"CPT {cpt_code}"
    elif category:
        filter_clause = "WHERE c.category = ?"
        params = (category,)
        scope = f"category '{category}'"
    else:
        filter_clause = ""
        params = ()
        scope = "all CPT codes"

    rows = _query(
        f"""SELECT p.payer_name, p.payer_type,
                   ROUND(AVG(pr.contracted_rate), 2) as avg_rate,
                   ROUND(MIN(pr.contracted_rate), 2) as min_rate,
                   ROUND(MAX(pr.contracted_rate), 2) as max_rate,
                   COUNT(pr.cpt_code) as n_codes,
                   ROUND(AVG(pr.contracted_rate / c.medicare_rate) * 100, 1) as pct_of_medicare
            FROM payer_rates pr
            JOIN payers p ON pr.payer_id = p.payer_id
            JOIN cpt_codes c ON pr.cpt_code = c.code
            {filter_clause}
            GROUP BY p.payer_name, p.payer_type
            ORDER BY avg_rate DESC""",
        params,
    )

    if not rows:
        return "No reimbursement data found for the specified criteria."

    lines = [f"Reimbursement Analysis for {scope}:\n"]
    lines.append(f"{'Payer':<25} {'Type':<12} {'Avg Rate':>10} {'Min':>10} {'Max':>10} {'% of Medicare':>14}")
    lines.append("-" * 85)

    for r in rows:
        lines.append(
            f"{r['payer_name']:<25} {r['payer_type']:<12} "
            f"${r['avg_rate']:>8,.2f} ${r['min_rate']:>8,.2f} "
            f"${r['max_rate']:>8,.2f} {r['pct_of_medicare']:>12.1f}%"
        )

    medicare_row = next((r for r in rows if r["payer_name"] == "Medicare"), None)
    if medicare_row:
        lines.append(f"\nMedicare benchmark avg: ${medicare_row['avg_rate']:,.2f}")
        above = [r for r in rows if r["pct_of_medicare"] > 100 and r["payer_name"] != "Medicare"]
        below = [r for r in rows if r["pct_of_medicare"] < 100 and r["payer_name"] != "Medicare"]
        if above:
            lines.append(f"Payers above Medicare: {', '.join(r['payer_name'] for r in above)}")
        if below:
            lines.append(f"Payers below Medicare: {', '.join(r['payer_name'] for r in below)}")

    return "\n".join(lines)


@mcp.tool()
def detect_anomalies(
    threshold_multiplier: float = 2.0,
    min_claims: int = 5,
) -> str:
    """
    Find pricing anomalies where billed amounts significantly exceed allowed
    amounts or where denial rates are abnormally high for specific CPT/payer
    combinations.

    Use this to identify billing issues, potential fraud, or negotiation
    opportunities with payers.

    Args:
        threshold_multiplier: Flag claims where billed/allowed ratio exceeds this (default 2.0)
        min_claims: Minimum claims for a CPT/payer combo to be analyzed (default 5)
    """
    pricing_anomalies = _query(
        """SELECT cl.cpt_code, c.description, cl.payer_id,
                  COUNT(*) as n_claims,
                  ROUND(AVG(cl.billed_amount), 2) as avg_billed,
                  ROUND(AVG(cl.allowed_amount), 2) as avg_allowed,
                  ROUND(AVG(cl.billed_amount / NULLIF(cl.allowed_amount, 0)), 2) as avg_ratio,
                  ROUND(AVG(CASE WHEN cl.status = 'denied' THEN 1.0 ELSE 0.0 END) * 100, 1) as denial_pct
           FROM claims cl
           JOIN cpt_codes c ON cl.cpt_code = c.code
           WHERE cl.allowed_amount > 0
           GROUP BY cl.cpt_code, cl.payer_id
           HAVING COUNT(*) >= ?
              AND AVG(cl.billed_amount / cl.allowed_amount) > ?
           ORDER BY avg_ratio DESC
           LIMIT 20""",
        (min_claims, threshold_multiplier),
    )

    high_denial = _query(
        """SELECT cl.cpt_code, c.description, c.category, cl.payer_id,
                  COUNT(*) as n_claims,
                  SUM(CASE WHEN cl.status = 'denied' THEN 1 ELSE 0 END) as denied,
                  ROUND(AVG(CASE WHEN cl.status = 'denied' THEN 1.0 ELSE 0.0 END) * 100, 1) as denial_rate,
                  ROUND(SUM(CASE WHEN cl.status = 'denied' THEN cl.billed_amount ELSE 0 END), 2) as lost_revenue
           FROM claims cl
           JOIN cpt_codes c ON cl.cpt_code = c.code
           GROUP BY cl.cpt_code, cl.payer_id
           HAVING COUNT(*) >= ? AND denial_rate > 30
           ORDER BY denial_rate DESC
           LIMIT 15""",
        (min_claims,),
    )

    lines = ["PRICING ANOMALIES", "=" * 70]
    lines.append(f"(Billed/Allowed ratio > {threshold_multiplier}x, minimum {min_claims} claims)\n")

    if pricing_anomalies:
        lines.append(f"{'CPT':<8} {'Description':<40} {'Payer':<10} {'Claims':>6} {'Avg Billed':>12} {'Avg Allowed':>12} {'Ratio':>6}")
        lines.append("-" * 98)
        for r in pricing_anomalies:
            desc = r["description"][:38]
            lines.append(
                f"{r['cpt_code']:<8} {desc:<40} {r['payer_id']:<10} "
                f"{r['n_claims']:>6} ${r['avg_billed']:>10,.2f} "
                f"${r['avg_allowed']:>10,.2f} {r['avg_ratio']:>5.1f}x"
            )
    else:
        lines.append("No pricing anomalies found above the threshold.")

    lines.append(f"\n\nHIGH DENIAL RATE COMBINATIONS")
    lines.append("=" * 70)
    lines.append("(Denial rate > 30%, minimum {min_claims} claims)\n")

    if high_denial:
        lines.append(f"{'CPT':<8} {'Description':<35} {'Payer':<10} {'Claims':>6} {'Denied':>7} {'Rate':>6} {'Lost Revenue':>14}")
        lines.append("-" * 98)
        for r in high_denial:
            desc = r["description"][:33]
            lines.append(
                f"{r['cpt_code']:<8} {desc:<35} {r['payer_id']:<10} "
                f"{r['n_claims']:>6} {r['denied']:>7} "
                f"{r['denial_rate']:>5.1f}% ${r['lost_revenue']:>12,.2f}"
            )
    else:
        lines.append("No high-denial combinations found.")

    return "\n".join(lines)


@mcp.tool()
def denial_analysis(
    payer: str | None = None,
    category: str | None = None,
    top_n: int = 10,
) -> str:
    """
    Analyze denial patterns: top denial reasons, denial rates by CPT code,
    and financial impact of denials.

    Use this when investigating why claims are being denied, which procedures
    have the highest denial rates, or how much revenue is lost to denials.

    Args:
        payer: Filter by payer ID (optional)
        category: Filter by CPT category (optional)
        top_n: Number of top results to return (default 10)
    """
    conditions = []
    params = []

    if payer:
        conditions.append("cl.payer_id = ?")
        params.append(payer.upper())
    if category:
        conditions.append("c.category = ?")
        params.append(category)

    where = " AND ".join(conditions) if conditions else "1=1"

    reason_rows = _query(
        f"""SELECT dr.reason_code, dr.reason_description, dr.category as reason_category,
                   COUNT(*) as occurrences,
                   ROUND(SUM(cl.billed_amount), 2) as total_billed_impact
            FROM denial_reasons dr
            JOIN claims cl ON dr.claim_id = cl.claim_id
            JOIN cpt_codes c ON cl.cpt_code = c.code
            WHERE {where}
            GROUP BY dr.reason_code
            ORDER BY occurrences DESC
            LIMIT ?""",
        tuple(params + [top_n]),
    )

    cpt_denial_rows = _query(
        f"""SELECT cl.cpt_code, c.description, c.category,
                   COUNT(*) as total_claims,
                   SUM(CASE WHEN cl.status = 'denied' THEN 1 ELSE 0 END) as denied,
                   ROUND(AVG(CASE WHEN cl.status = 'denied' THEN 1.0 ELSE 0.0 END) * 100, 1) as denial_rate,
                   ROUND(SUM(CASE WHEN cl.status = 'denied' THEN cl.billed_amount ELSE 0 END), 2) as revenue_at_risk
            FROM claims cl
            JOIN cpt_codes c ON cl.cpt_code = c.code
            WHERE {where}
            GROUP BY cl.cpt_code
            HAVING total_claims >= 5
            ORDER BY denial_rate DESC
            LIMIT ?""",
        tuple(params + [top_n]),
    )

    overall = _query_single(
        f"""SELECT COUNT(*) as total,
                   SUM(CASE WHEN cl.status = 'denied' THEN 1 ELSE 0 END) as denied,
                   ROUND(SUM(CASE WHEN cl.status = 'denied' THEN cl.billed_amount ELSE 0 END), 2) as total_denied_amount,
                   ROUND(SUM(cl.billed_amount), 2) as total_billed
            FROM claims cl
            JOIN cpt_codes c ON cl.cpt_code = c.code
            WHERE {where}""",
        tuple(params),
    )

    scope = []
    if payer:
        scope.append(f"payer={payer.upper()}")
    if category:
        scope.append(f"category={category}")
    scope_text = f" ({', '.join(scope)})" if scope else ""

    lines = [f"DENIAL ANALYSIS{scope_text}", "=" * 70]

    if overall:
        denial_pct = (overall["denied"] / overall["total"] * 100) if overall["total"] > 0 else 0
        lines.append(f"Total Claims: {overall['total']:,}")
        lines.append(f"Denied: {overall['denied']:,} ({denial_pct:.1f}%)")
        lines.append(f"Total Billed: ${overall['total_billed']:,.2f}")
        lines.append(f"Revenue Lost to Denials: ${overall['total_denied_amount']:,.2f}")

    lines.append(f"\n\nTOP DENIAL REASONS:")
    lines.append("-" * 70)
    if reason_rows:
        for r in reason_rows:
            lines.append(
                f"  {r['reason_code']:<10} {r['reason_description'][:55]:<55} "
                f"x{r['occurrences']:>4}  ${r['total_billed_impact']:>12,.2f}"
            )

    lines.append(f"\n\nHIGHEST DENIAL RATE CPT CODES:")
    lines.append("-" * 70)
    if cpt_denial_rows:
        for r in cpt_denial_rows:
            desc = r["description"][:40]
            lines.append(
                f"  CPT {r['cpt_code']} {desc:<40} "
                f"{r['denied']}/{r['total_claims']} = {r['denial_rate']}%  "
                f"${r['revenue_at_risk']:>10,.2f} at risk"
            )

    return "\n".join(lines)


@mcp.tool()
def compare_payers(
    cpt_code: str | None = None,
    category: str | None = None,
) -> str:
    """
    Compare payer performance side by side: reimbursement rates, denial rates,
    payment speed, and total volume.

    Use this when evaluating which payers are best/worst for specific procedures,
    or when preparing for contract negotiations.

    Args:
        cpt_code: Compare for a specific CPT code
        category: Compare for a CPT category ("surgery", "radiology", etc.)
    """
    conditions = []
    params = []

    if cpt_code:
        conditions.append("cl.cpt_code = ?")
        params.append(cpt_code)
    if category:
        conditions.append("c.category = ?")
        params.append(category)

    where = " AND ".join(conditions) if conditions else "1=1"

    scope = cpt_code or category or "all procedures"

    rows = _query(
        f"""SELECT p.payer_name, p.payer_type,
                   COUNT(*) as total_claims,
                   ROUND(AVG(cl.billed_amount), 2) as avg_billed,
                   ROUND(AVG(cl.allowed_amount), 2) as avg_allowed,
                   ROUND(AVG(cl.paid_amount), 2) as avg_paid,
                   ROUND(AVG(CASE WHEN cl.status = 'denied' THEN 1.0 ELSE 0.0 END) * 100, 1) as denial_rate,
                   ROUND(AVG(CASE WHEN cl.status != 'denied' THEN cl.paid_amount / NULLIF(cl.allowed_amount, 0) ELSE NULL END) * 100, 1) as payment_rate,
                   ROUND(AVG(julianday(cl.adjudication_date) - julianday(cl.submission_date)), 1) as avg_days_to_adjudicate,
                   ROUND(SUM(cl.paid_amount), 2) as total_paid,
                   ROUND(SUM(CASE WHEN cl.status = 'denied' THEN cl.billed_amount ELSE 0 END), 2) as denied_revenue
            FROM claims cl
            JOIN payers p ON cl.payer_id = p.payer_id
            JOIN cpt_codes c ON cl.cpt_code = c.code
            WHERE {where}
            GROUP BY p.payer_name
            ORDER BY avg_paid DESC""",
        tuple(params),
    )

    if not rows:
        return f"No claims data found for {scope}."

    lines = [f"PAYER COMPARISON for {scope}", "=" * 100]
    lines.append(
        f"{'Payer':<22} {'Type':<11} {'Claims':>6} {'Avg Paid':>10} "
        f"{'Denial%':>8} {'Pay Rate':>9} {'Avg Days':>9} {'Total Paid':>14}"
    )
    lines.append("-" * 100)

    for r in rows:
        pay_rate = f"{r['payment_rate']}%" if r["payment_rate"] else "N/A"
        lines.append(
            f"{r['payer_name']:<22} {r['payer_type']:<11} "
            f"{r['total_claims']:>6} ${r['avg_paid']:>8,.2f} "
            f"{r['denial_rate']:>7.1f}% {pay_rate:>9} "
            f"{r['avg_days_to_adjudicate']:>8.1f}d ${r['total_paid']:>12,.2f}"
        )

    best_payer = max(rows, key=lambda r: r["avg_paid"])
    worst_payer = min(rows, key=lambda r: r["avg_paid"])
    fastest = min(rows, key=lambda r: r["avg_days_to_adjudicate"])
    lowest_denial = min(rows, key=lambda r: r["denial_rate"])

    lines.append(f"\nKey Findings:")
    lines.append(f"  Highest avg payment: {best_payer['payer_name']} (${best_payer['avg_paid']:,.2f})")
    lines.append(f"  Lowest avg payment:  {worst_payer['payer_name']} (${worst_payer['avg_paid']:,.2f})")
    lines.append(f"  Fastest adjudication: {fastest['payer_name']} ({fastest['avg_days_to_adjudicate']:.1f} days)")
    lines.append(f"  Lowest denial rate:  {lowest_denial['payer_name']} ({lowest_denial['denial_rate']:.1f}%)")

    return "\n".join(lines)


@mcp.tool()
def financial_summary(
    group_by: str = "payer",
    time_period: str | None = None,
) -> str:
    """
    Get a financial summary of claims data grouped by payer, category,
    or month. Shows total billed, allowed, paid, and write-off amounts.

    Use this for high-level financial reporting or to understand revenue
    patterns across different dimensions.

    Args:
        group_by: How to group the results ("payer", "category", "month", "specialty")
        time_period: Filter to specific quarter like "2024-Q1", "2024-Q2", etc. (optional)
    """
    time_filter = ""
    time_params = []
    if time_period:
        parts = time_period.split("-Q")
        if len(parts) == 2:
            year = parts[0]
            quarter = int(parts[1])
            start_month = (quarter - 1) * 3 + 1
            end_month = start_month + 2
            time_filter = "AND cl.service_date >= ? AND cl.service_date < ?"
            time_params = [
                f"{year}-{start_month:02d}-01",
                f"{year}-{end_month + 1:02d}-01" if end_month < 12 else f"{int(year) + 1}-01-01",
            ]

    group_configs = {
        "payer": ("p.payer_name", "JOIN payers p ON cl.payer_id = p.payer_id"),
        "category": ("c.category", ""),
        "month": ("strftime('%Y-%m', cl.service_date)", ""),
        "specialty": ("cl.provider_specialty", ""),
    }

    if group_by not in group_configs:
        return f"Invalid group_by. Choose from: {', '.join(group_configs.keys())}"

    group_col, extra_join = group_configs[group_by]

    rows = _query(
        f"""SELECT {group_col} as group_label,
                   COUNT(*) as total_claims,
                   ROUND(SUM(cl.billed_amount), 2) as total_billed,
                   ROUND(SUM(cl.allowed_amount), 2) as total_allowed,
                   ROUND(SUM(cl.paid_amount), 2) as total_paid,
                   ROUND(SUM(cl.billed_amount) - SUM(cl.paid_amount), 2) as total_writeoff,
                   ROUND(AVG(CASE WHEN cl.status = 'denied' THEN 1.0 ELSE 0.0 END) * 100, 1) as denial_rate,
                   ROUND(SUM(cl.paid_amount) / NULLIF(SUM(cl.billed_amount), 0) * 100, 1) as collection_rate
            FROM claims cl
            JOIN cpt_codes c ON cl.cpt_code = c.code
            {extra_join}
            WHERE 1=1 {time_filter}
            GROUP BY {group_col}
            ORDER BY total_paid DESC""",
        tuple(time_params),
    )

    if not rows:
        return "No data found for the specified criteria."

    period_label = f" ({time_period})" if time_period else ""
    lines = [f"FINANCIAL SUMMARY by {group_by}{period_label}", "=" * 110]
    lines.append(
        f"{'Group':<25} {'Claims':>7} {'Billed':>14} {'Allowed':>14} "
        f"{'Paid':>14} {'Write-off':>14} {'Denial%':>8} {'Collect%':>9}"
    )
    lines.append("-" * 110)

    for r in rows:
        label = str(r["group_label"] or "Unknown")[:23]
        lines.append(
            f"{label:<25} {r['total_claims']:>7} "
            f"${r['total_billed']:>12,.2f} ${r['total_allowed']:>12,.2f} "
            f"${r['total_paid']:>12,.2f} ${r['total_writeoff']:>12,.2f} "
            f"{r['denial_rate']:>7.1f}% {r['collection_rate']:>8.1f}%"
        )

    grand = _query_single(
        f"""SELECT COUNT(*) as total,
                   ROUND(SUM(billed_amount), 2) as billed,
                   ROUND(SUM(paid_amount), 2) as paid
            FROM claims cl WHERE 1=1 {time_filter}""",
        tuple(time_params),
    )
    if grand:
        lines.append(f"\nGrand Total: {grand['total']:,} claims, "
                      f"${grand['billed']:,.2f} billed, ${grand['paid']:,.2f} collected")

    return "\n".join(lines)


# ===========================================================================
# RESOURCES — Static context Claude can read to understand the data
# ===========================================================================

@mcp.resource("schema://claims-database")
def get_database_schema() -> str:
    """
    Complete database schema showing all tables, columns, and relationships.
    Read this to understand the data model before writing queries.
    """
    return """
Healthcare CPT Analysis Database Schema
========================================

TABLE: cpt_codes
  code              TEXT PRIMARY KEY    -- 5-digit CPT code (e.g. "99213")
  description       TEXT                -- Human-readable procedure description
  category          TEXT                -- High-level category: evaluation_management, surgery, radiology, pathology, medicine
  subcategory       TEXT                -- More specific: office_visit, orthopedic, cardiac, diagnostic, lab, etc.
  medicare_rate     REAL                -- 2024 Medicare national rate in USD
  avg_commercial_rate REAL              -- Average commercial payer rate
  rvu_work          REAL                -- Work RVU component
  rvu_practice      REAL                -- Practice expense RVU component
  rvu_malpractice   REAL                -- Malpractice RVU component
  status            TEXT                -- 'active' or 'inactive'

TABLE: payers
  payer_id          TEXT PRIMARY KEY    -- Short ID: AETNA, UHC, CIGNA, BCBS, HUMANA, MEDICARE, MEDICAID
  payer_name        TEXT                -- Full name
  payer_type        TEXT                -- 'commercial' or 'government'
  fee_schedule_multiplier REAL          -- Rate relative to Medicare (1.0 = Medicare, >1 = above)
  network_size      INTEGER             -- Number of providers in network
  region            TEXT                -- Coverage region

TABLE: payer_rates
  payer_id          TEXT FK->payers     -- Which payer
  cpt_code          TEXT FK->cpt_codes  -- Which procedure
  contracted_rate   REAL                -- What the payer actually pays for this CPT
  effective_date    TEXT                -- Rate effective from
  expiration_date   TEXT                -- Rate expires on
  rate_type         TEXT                -- 'fee_schedule', 'case_rate', 'per_diem'

TABLE: claims
  claim_id          TEXT PRIMARY KEY    -- Format: CLM-2024-NNNNNN
  member_id         TEXT                -- Patient ID
  provider_npi      TEXT                -- Provider National Provider Identifier
  payer_id          TEXT FK->payers     -- Insurance payer
  cpt_code          TEXT FK->cpt_codes  -- Procedure performed
  diagnosis_code    TEXT                -- ICD-10 diagnosis code
  place_of_service  TEXT                -- POS code (11=Office, 21=Inpatient, 23=ER, etc.)
  service_date      TEXT                -- When service was performed
  submission_date   TEXT                -- When claim was submitted
  billed_amount     REAL                -- What the provider charged
  allowed_amount    REAL                -- What the payer says is allowable
  paid_amount       REAL                -- What was actually paid
  member_liability  REAL                -- Patient's share (deductible + coinsurance)
  status            TEXT                -- 'paid', 'denied', 'partial_paid', 'pending'
  adjudication_date TEXT                -- When the claim was processed
  provider_specialty TEXT               -- Provider's medical specialty

TABLE: denial_reasons
  claim_id          TEXT FK->claims     -- Which claim was denied
  reason_code       TEXT                -- CARC code (e.g. "CO-50", "CO-197")
  reason_description TEXT               -- Human-readable denial reason
  category          TEXT                -- Grouped: coding, documentation, eligibility, medical_necessity, etc.

KEY RELATIONSHIPS:
  claims.cpt_code -> cpt_codes.code
  claims.payer_id -> payers.payer_id
  payer_rates.payer_id -> payers.payer_id
  payer_rates.cpt_code -> cpt_codes.code
  denial_reasons.claim_id -> claims.claim_id
"""


@mcp.resource("schema://cpt-categories")
def get_cpt_categories() -> str:
    """Reference guide for CPT code categories and what they cover."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT category, subcategory, COUNT(*) as n_codes,
                      ROUND(AVG(medicare_rate), 2) as avg_rate,
                      ROUND(MIN(medicare_rate), 2) as min_rate,
                      ROUND(MAX(medicare_rate), 2) as max_rate
               FROM cpt_codes GROUP BY category, subcategory ORDER BY category, subcategory"""
        ).fetchall()

        lines = ["CPT Code Categories in Database:\n"]
        current_cat = None
        for r in rows:
            if r[0] != current_cat:
                current_cat = r[0]
                lines.append(f"\n{current_cat.upper()}")
                lines.append("-" * 40)
            lines.append(
                f"  {r[1] or 'general':<25} {r[2]} codes  "
                f"(${r[4]:,.2f} - ${r[5]:,.2f}, avg ${r[3]:,.2f})"
            )
        return "\n".join(lines)
    finally:
        conn.close()


@mcp.resource("data://summary-stats")
def get_summary_stats() -> str:
    """Quick overview statistics of the entire claims dataset."""
    conn = get_connection()
    try:
        stats = conn.execute(
            """SELECT COUNT(*) as total_claims,
                      SUM(CASE WHEN status = 'denied' THEN 1 ELSE 0 END) as denied,
                      SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) as paid,
                      ROUND(SUM(billed_amount), 2) as total_billed,
                      ROUND(SUM(paid_amount), 2) as total_paid,
                      ROUND(AVG(billed_amount), 2) as avg_billed,
                      ROUND(MIN(service_date)) as earliest_date,
                      ROUND(MAX(service_date)) as latest_date,
                      COUNT(DISTINCT cpt_code) as unique_cpts,
                      COUNT(DISTINCT payer_id) as unique_payers,
                      COUNT(DISTINCT provider_npi) as unique_providers,
                      COUNT(DISTINCT member_id) as unique_members
               FROM claims"""
        ).fetchone()

        denial_rate = stats[1] / stats[0] * 100 if stats[0] > 0 else 0

        return (
            f"Dataset Overview:\n"
            f"  Total Claims: {stats[0]:,}\n"
            f"  Paid: {stats[2]:,} | Denied: {stats[1]:,} ({denial_rate:.1f}%)\n"
            f"  Total Billed: ${stats[3]:,.2f}\n"
            f"  Total Paid: ${stats[4]:,.2f}\n"
            f"  Avg Billed per Claim: ${stats[5]:,.2f}\n"
            f"  Date Range: {stats[6]} to {stats[7]}\n"
            f"  Unique CPT Codes: {stats[8]}\n"
            f"  Unique Payers: {stats[9]}\n"
            f"  Unique Providers: {stats[10]:,}\n"
            f"  Unique Members: {stats[11]:,}"
        )
    finally:
        conn.close()


# ===========================================================================
# PROMPTS — Structured prompt templates for common analysis patterns
# ===========================================================================

@mcp.prompt()
def analyze_claim(claim_id: str) -> str:
    """
    Structured analysis of a specific claim: what happened, why it was
    denied (if applicable), and recommended next steps.
    """
    return (
        f"Please analyze claim {claim_id} using the available tools.\n\n"
        f"1. First, use query_claims to find the claim details\n"
        f"2. Use lookup_cpt_code to understand the procedure and its typical rates\n"
        f"3. If denied, check the denial reasons and compare with the payer's "
        f"typical behavior using denial_analysis\n"
        f"4. Compare what this payer pays for this CPT code vs others using "
        f"compare_payers or analyze_reimbursement\n\n"
        f"Provide:\n"
        f"- Claim summary (procedure, payer, amounts)\n"
        f"- Whether the billed amount is reasonable vs the payer's contracted rate\n"
        f"- If denied: root cause and whether it's appealable\n"
        f"- Recommended actions"
    )


@mcp.prompt()
def rate_review(payer: str, category: str) -> str:
    """
    Comprehensive rate review for a payer/category combination.
    Used when preparing for contract renegotiations.
    """
    return (
        f"Conduct a comprehensive rate review for {payer} in the {category} "
        f"category.\n\n"
        f"Steps:\n"
        f"1. Use analyze_reimbursement to see how {payer}'s rates compare to "
        f"Medicare and other commercial payers for {category}\n"
        f"2. Use compare_payers to see {payer}'s overall performance metrics "
        f"(denial rate, payment speed, volume)\n"
        f"3. Use detect_anomalies to find any pricing issues specific to {payer}\n"
        f"4. Use denial_analysis filtered to {payer} and {category} to understand "
        f"denial patterns\n"
        f"5. Use financial_summary to quantify the total financial relationship\n\n"
        f"Deliverable: A negotiation brief with:\n"
        f"- Current rate positioning vs market\n"
        f"- Specific CPT codes where rates are below benchmark\n"
        f"- Denial-related revenue leakage\n"
        f"- Recommended rate adjustments with dollar impact estimates"
    )


# ===========================================================================
# Server entry point
# ===========================================================================

def main():
    db_path = Path(
        os.getenv("CPT_DB_PATH", str(Path(__file__).parent.parent / "cpt_analysis.db"))
    )

    if not db_path.exists():
        print("Database not found. Running seed script...")
        from src.seed_data import seed_all
        seed_all()

    mcp.run()


if __name__ == "__main__":
    main()
