"""
db_queries.py — Helper functions for the Streamlit dashboard to query the SQLite database.

All functions return pandas DataFrames for easy use in Streamlit charts and tables.
"""

import sqlite3
from pathlib import Path

import pandas as pd

import config


def get_connection() -> sqlite3.Connection:
    """Get a database connection."""
    db_path = Path(config.DB_PATH)
    if not db_path.exists():
        raise FileNotFoundError(
            f"Database not found at {db_path}. Run Phase 1 first: python pipeline.py"
        )
    return sqlite3.connect(str(db_path))


def get_bank_list() -> pd.DataFrame:
    """
    Get list of all active banks with their latest composite risk score.

    Returns DataFrame with columns: CERT, NAME, CITY, SCORE
    """
    conn = get_connection()
    query = """
        SELECT i.CERT, i.NAME, i.CITY, cs.SCORE
        FROM institutions i
        LEFT JOIN composite_scores cs
            ON i.CERT = cs.CERT
            AND cs.REPDATE = (SELECT MAX(REPDATE) FROM composite_scores)
        WHERE i.STATUS = 'active'
        ORDER BY i.NAME
    """
    df = pd.read_sql_query(query, conn)
    conn.close()
    return df


def get_bank_details(cert: int) -> dict:
    """
    Get basic info for a specific bank.

    Returns dict with keys: CERT, NAME, CITY, ASSET, OFFICES, ESTYMD
    """
    conn = get_connection()
    query = """
        SELECT CERT, NAME, CITY, ASSET, OFFICES, ESTYMD
        FROM institutions
        WHERE CERT = ?
    """
    df = pd.read_sql_query(query, conn, params=(cert,))
    conn.close()

    if df.empty:
        return {}
    return df.iloc[0].to_dict()


def get_bank_ratios(cert: int, last_n_quarters: int = 20) -> pd.DataFrame:
    """
    Get time-series of key ratios for a bank.

    Returns DataFrame with columns: REPDATE, and all ratio columns
    """
    conn = get_connection()
    query = """
        SELECT REPDATE, RESERVE_RATIO, EQUITY_TO_ASSETS, LOAN_TO_DEPOSIT,
               EEFFR, NIMY, ROA, ROE, NIM_TREND, EFFICIENCY_TREND,
               LOAN_CONC_RE, LOAN_CONC_CI, LOAN_CONC_CON, LOAN_CONC_AG
        FROM bank_quarters
        WHERE CERT = ?
        ORDER BY REPDATE DESC
        LIMIT ?
    """
    df = pd.read_sql_query(query, conn, params=(cert, last_n_quarters))
    conn.close()

    # Reverse to chronological order
    df = df.iloc[::-1].reset_index(drop=True)
    return df


def get_peer_group(cert: int) -> pd.DataFrame:
    """
    Get the peer group for a bank with similarity scores.

    Returns DataFrame with columns: PEER_CERT, NAME, CITY, SIMILARITY
    """
    conn = get_connection()
    query = """
        SELECT pg.PEER_CERT, i.NAME, i.CITY, pg.SIMILARITY
        FROM peer_groups pg
        JOIN institutions i ON pg.PEER_CERT = i.CERT
        WHERE pg.CERT = ?
        ORDER BY pg.SIMILARITY DESC
    """
    df = pd.read_sql_query(query, conn, params=(cert,))
    conn.close()
    return df


def get_peer_median_band(
    cert: int, ratio: str, last_n_quarters: int = 20
) -> pd.DataFrame:
    """
    Get the median and interquartile range for a ratio within the bank's peer group.

    Returns DataFrame with columns: REPDATE, MEDIAN, Q25, Q75, TARGET_VALUE
    """
    conn = get_connection()

    # Get peer CERTs
    peer_query = "SELECT PEER_CERT FROM peer_groups WHERE CERT = ?"
    peer_df = pd.read_sql_query(peer_query, conn, params=(cert,))
    conn.close()

    if peer_df.empty:
        return pd.DataFrame()

    peer_certs = peer_df["PEER_CERT"].tolist()
    peer_certs.append(cert)  # Include the target bank

    # Get ratio data for all peers
    conn = get_connection()
    placeholders = ",".join("?" * len(peer_certs))
    query = f"""
        SELECT CERT, REPDATE, {ratio}
        FROM bank_quarters
        WHERE CERT IN ({placeholders})
        ORDER BY REPDATE
    """
    df = pd.read_sql_query(query, conn, params=peer_certs)
    conn.close()

    if df.empty:
        return pd.DataFrame()

    # Group by quarter and compute median + IQR
    grouped = df.groupby("REPDATE")[ratio].agg(
        ["median", lambda x: x.quantile(0.25), lambda x: x.quantile(0.75)]
    )
    grouped.columns = ["MEDIAN", "Q25", "Q75"]
    grouped = grouped.reset_index()

    # Get target bank's values
    target_query = f"""
        SELECT REPDATE, {ratio}
        FROM bank_quarters
        WHERE CERT = ?
        ORDER BY REPDATE DESC
        LIMIT ?
    """
    conn = get_connection()
    target_df = pd.read_sql_query(target_query, conn, params=(cert, last_n_quarters))
    conn.close()

    target_df = target_df.iloc[::-1].reset_index(drop=True)
    target_df.columns = ["REPDATE", "TARGET_VALUE"]

    # Merge
    result = grouped.merge(target_df, on="REPDATE", how="left")
    result = result.tail(last_n_quarters).reset_index(drop=True)

    return result


def get_top_risk_banks(n: int = 15) -> pd.DataFrame:
    """
    Get the N highest-risk banks based on latest composite score.

    Returns DataFrame with columns: CERT, NAME, CITY, SCORE, REPDATE
    """
    conn = get_connection()
    query = """
        SELECT cs.CERT, i.NAME, i.CITY, cs.SCORE, cs.REPDATE
        FROM composite_scores cs
        JOIN institutions i ON cs.CERT = i.CERT
        WHERE cs.REPDATE = (SELECT MAX(REPDATE) FROM composite_scores)
        ORDER BY cs.SCORE DESC
        LIMIT ?
    """
    df = pd.read_sql_query(query, conn, params=(n,))
    conn.close()
    return df


def get_trend_flags(cert: int) -> list[str]:
    """
    Get trend flags for a bank.

    Returns list of flag descriptions.
    """
    conn = get_connection()
    query = "SELECT FLAG FROM trend_flags WHERE CERT = ?"
    df = pd.read_sql_query(query, conn, params=(cert,))
    conn.close()
    return df["FLAG"].tolist() if not df.empty else []


def get_percentile_ranks(cert: int, repdate: str = None) -> pd.DataFrame:
    """
    Get percentile ranks for a bank on the latest (or specified) quarter.

    Returns DataFrame with columns: ratio_name, percentile_rank
    """
    conn = get_connection()

    if repdate is None:
        repdate_query = "SELECT MAX(REPDATE) FROM percentile_ranks WHERE CERT = ?"
        repdate_df = pd.read_sql_query(repdate_query, conn, params=(cert,))
        if repdate_df.empty or repdate_df.iloc[0, 0] is None:
            conn.close()
            return pd.DataFrame()
        repdate = repdate_df.iloc[0, 0]

    query = """
        SELECT RESERVE_RATIO, EQUITY_TO_ASSETS, LOAN_TO_DEPOSIT,
               EEFFR, NIM_TREND, LOAN_CONC_RE
        FROM percentile_ranks
        WHERE CERT = ? AND REPDATE = ?
    """
    df = pd.read_sql_query(query, conn, params=(cert, repdate))
    conn.close()

    if df.empty:
        return pd.DataFrame()

    # Melt to long format
    df = df.melt(var_name="RATIO", value_name="PERCENTILE")
    return df


def get_latest_quarter() -> str:
    """Get the most recent quarter in the database."""
    conn = get_connection()
    query = "SELECT MAX(REPDATE) FROM bank_quarters"
    df = pd.read_sql_query(query, conn)
    conn.close()
    return df.iloc[0, 0] if not df.empty else ""
