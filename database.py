"""
database.py — SQLite schema, data loading, and M&A handling.

Tables:
    institutions   — one row per bank (CERT, name, city, assets, etc.)
    financials_raw — one row per bank-quarter (raw FDIC fields)
    bank_quarters  — tidy panel with engineered ratios (populated by ratios.py)

M&A handling:
    Banks that disappear from the panel mid-stream (merged, acquired, or
    charter changed) are flagged. Their last observation gets a status of
    'ceased' and a 'successor_cert' field if we can identify the absorbing
    institution. For peer benchmarking, ceased banks are excluded from the
    quarter they disappear onward, but their historical data is preserved.
"""

import logging
import sqlite3
from pathlib import Path

import config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
-- Bank master table
CREATE TABLE IF NOT EXISTS institutions (
    CERT        INTEGER PRIMARY KEY,
    NAME        TEXT,
    CITY        TEXT,
    STATE       TEXT,
    ASSET       REAL,       -- most recent total assets (thousands $)
    OFFICES     INTEGER,
    ESTYMD      TEXT,       -- establishment date (YYYY-MM-DD or similar)
    STATUS      TEXT DEFAULT 'active'   -- 'active' or 'ceased'
);

-- Raw quarterly financials from FDIC
CREATE TABLE IF NOT EXISTS financials_raw (
    CERT        INTEGER,
    REPDATE     TEXT,       -- report date (quarter-end, YYYY-MM-DD)
    ASSET       REAL,
    LNLS        REAL,      -- gross loans & leases
    LNLSNET     REAL,      -- net loans & leases
    LNATRES     REAL,      -- allowance / reserve
    DEP         REAL,      -- total deposits
    EQ          REAL,      -- total equity
    LNCI        REAL,      -- C&I loans
    LNRE        REAL,      -- real estate loans
    LNCON       REAL,      -- consumer loans
    LNAGR       REAL,      -- agricultural loans
    ROA         REAL,
    ROE         REAL,
    NIMY        REAL,      -- net interest margin
    EEFFR       REAL,      -- efficiency ratio
    PRIMARY KEY (CERT, REPDATE)
);

-- Tidy bank-quarter panel with engineered ratios (populated by ratios.py)
CREATE TABLE IF NOT EXISTS bank_quarters (
    CERT                INTEGER,
    REPDATE             TEXT,
    -- Raw passthrough
    ASSET               REAL,
    LNLS                REAL,
    LNLSNET             REAL,
    LNATRES             REAL,
    DEP                 REAL,
    EQ                  REAL,
    LNCI                REAL,
    LNRE                REAL,
    LNCON               REAL,
    LNAGR               REAL,
    ROA                 REAL,
    ROE                 REAL,
    NIMY                REAL,
    EEFFR               REAL,
    -- Engineered ratios
    RESERVE_RATIO       REAL,    -- LNATRES / LNLS (reserve / gross loans)
    LOAN_CONC_RE        REAL,    -- LNRE / LNLS
    LOAN_CONC_CI        REAL,    -- LNCI / LNLS
    LOAN_CONC_CON       REAL,    -- LNCON / LNLS
    LOAN_CONC_AG        REAL,    -- LNAGR / LNLS
    EQUITY_TO_ASSETS    REAL,    -- EQ / ASSET
    LOAN_TO_DEPOSIT      REAL,    -- LNLS / DEP
    ROA_ROE_SPREAD      REAL,    -- ROA - ROE (leverage effect indicator)
    NIM_TREND           REAL,    -- 4-quarter change in NIMY
    EFFICIENCY_TREND    REAL,    -- 4-quarter change in EEFFR
    -- Status
    BANK_STATUS         TEXT DEFAULT 'active',  -- 'active' or 'ceased'
    SUCCESSOR_CERT      INTEGER,               -- if merged, the absorbing CERT
    PRIMARY KEY (CERT, REPDATE)
);

-- Index for fast peer lookups
CREATE INDEX IF NOT EXISTS idx_bq_repdate ON bank_quarters(REPDATE);
CREATE INDEX IF NOT EXISTS idx_bq_cert ON bank_quarters(CERT);
"""


def init_db(db_path: str = config.DB_PATH) -> sqlite3.Connection:
    """Create the SQLite database and tables if they don't exist."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    logger.info("Database initialized at %s", db_path)
    return conn


# ---------------------------------------------------------------------------
# Load institutions
# ---------------------------------------------------------------------------
def load_institutions(conn: sqlite3.Connection, institutions: list[dict]):
    """
    Insert or replace institution records.
    """
    cur = conn.cursor()
    rows = []
    for inst in institutions:
        rows.append(
            (
                int(inst["CERT"]),
                inst.get("NAME", ""),
                inst.get("CITY", ""),
                inst.get("STALP", "IA"),
                _safe_float(inst.get("ASSET")),
                _safe_int(inst.get("OFFICES")),
                inst.get("ESTYMD", ""),
            )
        )

    cur.executemany(
        """INSERT OR REPLACE INTO institutions
           (CERT, NAME, CITY, STATE, ASSET, OFFICES, ESTYMD, STATUS)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
        rows,
    )
    conn.commit()
    logger.info("Loaded %d institutions into database.", len(rows))


# ---------------------------------------------------------------------------
# Load financials
# ---------------------------------------------------------------------------
def load_financials(
    conn: sqlite3.Connection, financials_by_cert: dict[int, list[dict]]
):
    """
    Insert raw quarterly financial data for all banks.
    """
    cur = conn.cursor()
    total_rows = 0

    for cert, quarters in financials_by_cert.items():
        rows = []
        for q in quarters:
            repdate = _normalize_date(q.get("REPDTE", ""))
            if not repdate:
                continue
            rows.append(
                (
                    cert,
                    repdate,
                    _safe_float(q.get("ASSET")),
                    _safe_float(q.get("LNLS")),
                    _safe_float(q.get("LNLSNET")),
                    _safe_float(q.get("LNATRES")),
                    _safe_float(q.get("DEP")),
                    _safe_float(q.get("EQ")),
                    _safe_float(q.get("LNCI")),
                    _safe_float(q.get("LNRE")),
                    _safe_float(q.get("LNCON")),
                    _safe_float(q.get("LNAGR")),
                    _safe_float(q.get("ROA")),
                    _safe_float(q.get("ROE")),
                    _safe_float(q.get("NIMY")),
                    _safe_float(q.get("EEFFR")),
                )
            )

        if rows:
            cur.executemany(
                """INSERT OR REPLACE INTO financials_raw
                   (CERT, REPDATE, ASSET, LNLS, LNLSNET, LNATRES, DEP, EQ,
                    LNCI, LNRE, LNCON, LNAGR, ROA, ROE, NIMY, EEFFR)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
            total_rows += len(rows)

    conn.commit()
    logger.info("Loaded %d bank-quarter observations into financials_raw.", total_rows)
    return total_rows


# ---------------------------------------------------------------------------
# M&A detection
# ---------------------------------------------------------------------------
def detect_mergers(conn: sqlite3.Connection):
    """
    Flag banks that disappear from the panel.

    A bank is flagged as 'ceased' if:
      - It has observations in the raw data
      - Its most recent REPDATE is more than 2 quarters before the latest
        REPDATE in the entire dataset

    This is a heuristic. A bank that merged or was acquired will stop
    reporting independently. We mark its last observation and all prior
    observations with BANK_STATUS = 'ceased'.

    For a more rigorous approach, one could cross-reference the FDIC's
    failed-bank and merger lists, but that data is not available through
    the simple financials endpoint.
    """
    cur = conn.cursor()

    # Find the latest REPDATE across all banks
    cur.execute("SELECT MAX(REPDATE) FROM financials_raw")
    latest_date = cur.fetchone()[0]

    if not latest_date:
        logger.warning("No data in financials_raw; skipping M&A detection.")
        return

    # For each CERT, find the most recent REPDATE
    cur.execute("""
        SELECT CERT, MAX(REPDATE) as last_date
        FROM financials_raw
        GROUP BY CERT
    """)
    cert_last_dates = cur.fetchall()

    # A bank is "ceased" if its last observation is > 2 quarters (180 days)
    # before the global latest date.
    from datetime import datetime, timedelta

    latest_dt = datetime.strptime(latest_date, "%Y-%m-%d")
    cutoff_dt = latest_dt - timedelta(days=270)  # ~3 quarters of slack

    ceased_certs = []
    for cert, last_date in cert_last_dates:
        last_dt = datetime.strptime(last_date, "%Y-%m-%d")
        if last_dt < cutoff_dt:
            ceased_certs.append(cert)

    if ceased_certs:
        placeholders = ",".join("?" * len(ceased_certs))
        # Update institutions table
        cur.execute(
            f"UPDATE institutions SET STATUS = 'ceased' WHERE CERT IN ({placeholders})",
            ceased_certs,
        )
        # Update bank_quarters if it exists (may not yet be populated)
        try:
            cur.execute(
                f"UPDATE bank_quarters SET BANK_STATUS = 'ceased' WHERE CERT IN ({placeholders})",
                ceased_certs,
            )
        except sqlite3.OperationalError:
            pass  # table may not exist yet

        conn.commit()
        logger.info(
            "M&A detection: flagged %d banks as 'ceased' (last report before %s).",
            len(ceased_certs),
            cutoff_dt.strftime("%Y-%m-%d"),
        )
    else:
        logger.info("M&A detection: no ceased banks identified.")

    return ceased_certs


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------
def _safe_float(val) -> float | None:
    """Convert to float, returning None for empty/invalid values."""
    if val is None or val == "" or val == "null":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _safe_int(val) -> int | None:
    if val is None or val == "" or val == "null":
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _normalize_date(val: str) -> str:
    """
    Normalize FDIC date formats to YYYY-MM-DD.
    FDIC typically returns dates as 'YYYY-MM-DD' or 'YYYYMMDD' or epoch ms.
    """
    if not val:
        return ""
    val = str(val).strip()
    # Already YYYY-MM-DD
    if len(val) == 10 and val[4] == "-":
        return val
    # YYYYMMDD
    if len(val) == 8 and val.isdigit():
        return f"{val[:4]}-{val[4:6]}-{val[6:8]}"
    # Epoch milliseconds
    if val.isdigit() and len(val) > 8:
        from datetime import datetime

        return datetime.utcfromtimestamp(int(val) / 1000).strftime("%Y-%m-%d")
    return val


# ---------------------------------------------------------------------------
# Quick query helpers
# ---------------------------------------------------------------------------
def get_latest_quarter(conn: sqlite3.Connection) -> str:
    """Return the most recent REPDATE in the raw data."""
    cur = conn.cursor()
    cur.execute("SELECT MAX(REPDATE) FROM financials_raw")
    return cur.fetchone()[0] or ""


def get_all_certs(conn: sqlite3.Connection) -> list[int]:
    """Return all CERT numbers in the raw data."""
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT CERT FROM financials_raw ORDER BY CERT")
    return [row[0] for row in cur.fetchall()]


def get_bank_name(conn: sqlite3.Connection, cert: int) -> str:
    cur = conn.cursor()
    cur.execute("SELECT NAME FROM institutions WHERE CERT = ?", (cert,))
    row = cur.fetchone()
    return row[0] if row else f"CERT_{cert}"
