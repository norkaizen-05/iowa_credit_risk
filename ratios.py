"""
ratios.py — Engineer credit-risk and profitability ratios from raw FDIC data.

Reads from `financials_raw`, computes ratios, and writes to `bank_quarters`.

Ratios computed:
    RESERVE_RATIO       — LNATRES / LNLS
                          Reserve as a share of gross loans.
                          Higher = more conservative reserving.

    LOAN_CONC_RE        — LNRE / LNLS   (real estate concentration)
    LOAN_CONC_CI        — LNCI / LNLS   (commercial & industrial)
    LOAN_CONC_CON       — LNCON / LNLS  (consumer)
    LOAN_CONC_AG        — LNAGR / LNLS  (agricultural)

    EQUITY_TO_ASSETS    — EQ / ASSET
                          Capital adequacy. Higher = better capitalized.

    LOAN_TO_DEPOSIT      — LNLS / DEP
                          Loan-to-deposit ratio. Above 1.0 = lending more
                          than deposited; liquidity risk signal.

    ROA_ROE_SPREAD      — ROA - ROE
                          Negative values indicate leverage amplifying returns.

    NIM_TREND           — 4-quarter change in NIMY
                          Positive = improving net interest margin.

    EFFICIENCY_TREND    — 4-quarter change in EEFFR
                          Negative = improving efficiency (lower cost per $ revenue).

NOTE: The FDIC BankFind Suite API (free tier) does not expose non-performing
loan data (NPTLA). NPL ratio and Texas ratio cannot be computed from this
data source alone. For Phase 2, consider supplementing with FDIC Call Report
structured downloads from https://cdr.ffiec.gov/ which include Schedule SC
asset quality fields.
"""

import logging
import sqlite3

import config

logger = logging.getLogger(__name__)


def _safe_div(numerator, denominator):
    """Division that returns None when either operand is None or denominator is 0."""
    if numerator is None or denominator is None:
        return None
    if denominator == 0:
        return None
    return numerator / denominator


def compute_ratios(conn: sqlite3.Connection):
    """
    Read all rows from financials_raw, compute engineered ratios, and
    insert into bank_quarters.

    This replaces any existing data in bank_quarters (INSERT OR REPLACE).
    """
    cur = conn.cursor()

    # Pull all raw data, ordered by CERT then date ascending for trend calcs
    cur.execute("""
        SELECT CERT, REPDATE, ASSET, LNLS, LNLSNET, LNATRES, DEP, EQ,
               LNCI, LNRE, LNCON, LNAGR, ROA, ROE, NIMY, EEFFR
        FROM financials_raw
        ORDER BY CERT, REPDATE ASC
    """)
    rows = cur.fetchall()

    if not rows:
        logger.warning("No data in financials_raw. Nothing to compute.")
        return 0

    # Track previous values per CERT for trend calculations
    prev_nimy = {}  # cert -> list of recent NIMY values
    prev_eeffr = {}  # cert -> list of recent EEFFR values

    output_rows = []

    for row in rows:
        (
            cert,
            repdate,
            asset,
            lnls,
            lnlsnet,
            lnatres,
            dep,
            eq,
            lnci,
            lnre,
            lncon,
            lnagr,
            roa,
            roe,
            nimy,
            eeffr,
        ) = row

        # Use LNLS (gross loans) if available, else fall back to net + reserve
        gross_loans = lnls if lnls is not None else ((lnlsnet or 0) + (lnatres or 0))

        # --- Reserve ratio ---
        reserve_ratio = _safe_div(lnatres, gross_loans)

        # --- Loan concentration ratios (share of gross loans) ---
        loan_conc_re = _safe_div(lnre, gross_loans)
        loan_conc_ci = _safe_div(lnci, gross_loans)
        loan_conc_con = _safe_div(lncon, gross_loans)
        loan_conc_ag = _safe_div(lnagr, gross_loans)

        # --- Equity to assets ---
        equity_to_assets = _safe_div(eq, asset)

        # --- Loan to deposit ---
        loan_to_deposit = _safe_div(gross_loans, dep)

        # --- ROA-ROE spread ---
        roa_roe_spread = None
        if roa is not None and roe is not None:
            roa_roe_spread = roa - roe

        # --- NIM trend (4-quarter change) ---
        nim_trend = None
        if cert not in prev_nimy:
            prev_nimy[cert] = []
        prev_nimy[cert].append(nimy)
        if (
            len(prev_nimy[cert]) >= 5
            and nimy is not None
            and prev_nimy[cert][-5] is not None
        ):
            nim_trend = nimy - prev_nimy[cert][-5]

        # --- Efficiency trend (4-quarter change) ---
        eff_trend = None
        if cert not in prev_eeffr:
            prev_eeffr[cert] = []
        prev_eeffr[cert].append(eeffr)
        if (
            len(prev_eeffr[cert]) >= 5
            and eeffr is not None
            and prev_eeffr[cert][-5] is not None
        ):
            eff_trend = eeffr - prev_eeffr[cert][-5]

        output_rows.append(
            (
                cert,
                repdate,
                asset,
                lnls,
                lnlsnet,
                lnatres,
                dep,
                eq,
                lnci,
                lnre,
                lncon,
                lnagr,
                roa,
                roe,
                nimy,
                eeffr,
                reserve_ratio,
                loan_conc_re,
                loan_conc_ci,
                loan_conc_con,
                loan_conc_ag,
                equity_to_assets,
                loan_to_deposit,
                roa_roe_spread,
                nim_trend,
                eff_trend,
                "active",  # BANK_STATUS
                None,  # SUCCESSOR_CERT
            )
        )

    # Insert into bank_quarters
    cur.executemany(
        """INSERT OR REPLACE INTO bank_quarters
           (CERT, REPDATE, ASSET, LNLS, LNLSNET, LNATRES, DEP, EQ,
            LNCI, LNRE, LNCON, LNAGR, ROA, ROE, NIMY, EEFFR,
            RESERVE_RATIO,
            LOAN_CONC_RE, LOAN_CONC_CI, LOAN_CONC_CON, LOAN_CONC_AG,
            EQUITY_TO_ASSETS, LOAN_TO_DEPOSIT, ROA_ROE_SPREAD,
            NIM_TREND, EFFICIENCY_TREND,
            BANK_STATUS, SUCCESSOR_CERT)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                   ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        output_rows,
    )
    conn.commit()

    logger.info("Computed ratios for %d bank-quarter observations.", len(output_rows))
    return len(output_rows)


def print_ratio_summary(conn: sqlite3.Connection, cert: int, last_n: int = 8):
    """
    Print a summary of the most recent N quarters for a given bank.
    Useful for debugging and sanity-checking the pipeline.

    Note on units:
      - Engineered ratios (RESERVE_RATIO, LOAN_CONC_*, EQUITY_TO_ASSETS,
        LOAN_TO_DEPOSIT) are stored as decimals (0.05 = 5%).
      - ALL FDIC passthrough fields (NIMY, EEFFR, ROA, ROE) are already in
        percent (e.g. NIMY=3.29 means 3.29%).
      - NIM_TREND and EFFICIENCY_TREND are differences of percent-scale values,
        so they are also on the percent scale (e.g. 0.50 means +0.50 pp).
    """
    import database as db

    bank_name = db.get_bank_name(conn, cert)

    cur = conn.cursor()
    cur.execute(
        """
        SELECT REPDATE, RESERVE_RATIO, LOAN_TO_DEPOSIT, EQUITY_TO_ASSETS,
               NIM_TREND, EFFICIENCY_TREND, EEFFR, ROA, ROE, NIMY
        FROM bank_quarters
        WHERE CERT = ?
        ORDER BY REPDATE DESC
        LIMIT ?
    """,
        (cert, last_n),
    )

    rows = cur.fetchall()
    print(f"\n{'=' * 85}")
    print(f"  {bank_name} (CERT {cert}) — Last {len(rows)} quarters")
    print(f"{'=' * 85}")
    print(
        f"  {'Date':<12} {'Res%':>7} {'LTD':>7} {'Eq/A%':>7} "
        f"{'NIM tr':>7} {'Eff tr':>7} {'NIM%':>7} {'Eff%':>7} {'ROA%':>7} {'ROE%':>7}"
    )
    print(
        f"  {'-' * 12} {'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7} {'-' * 7}"
    )

    def pct_dec(v):
        """Format a decimal ratio as percent (0.05 -> '5.00')."""
        return f"{v * 100:.2f}" if v is not None else "  --"

    def pct_raw(v):
        """Format a value already on percent scale (1.37 -> '1.37')."""
        return f"{v:.2f}" if v is not None else "  --"

    def ppt_dec(v):
        """Format a decimal diff as percentage points (0.005 -> '+0.50')."""
        if v is None:
            return "  --"
        sign = "+" if v >= 0 else ""
        return f"{sign}{v * 100:.2f}"

    for r in rows:
        repdate, res, ltd, eqa, nimt, eft, eff, roa, roe, nimy = r
        # Engineered ratios are decimals; FDIC fields and trends are %-scale
        print(
            f"  {repdate:<12} {pct_dec(res):>7} {pct_dec(ltd):>7} {pct_dec(eqa):>7} "
            f"{pct_raw(nimt):>7} {pct_raw(eft):>7} {pct_raw(nimy):>7} {pct_raw(eff):>7} "
            f"{pct_raw(roa):>7} {pct_raw(roe):>7}"
        )
    print()
