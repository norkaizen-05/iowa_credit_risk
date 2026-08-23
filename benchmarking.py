"""
benchmarking.py — Phase 2: Peer Benchmarking and Risk Scoring

This module implements:
1. Peer matching: For each bank, find the 10 most similar Iowa banks using
   asset size decile AND loan-mix cosine similarity.

2. Percentile ranking: Within each peer group, rank every bank on every
   ratio for every quarter.

3. Composite early-warning score: Weighted combination of percentile ranks
   across key risk indicators. Higher score = higher risk.

4. Trend detection: Flag banks whose ratios have deteriorated for 3+
   consecutive quarters.

Weight Justification (for README and interviews):
- Reserve ratio (20%): Direct measure of loan-loss provisioning. Banks with
  low reserves relative to peers are either underestimating risk or taking
  on excessive credit quality.

- Equity-to-assets (20%): Capital adequacy. Thin capitalization means less
  buffer against losses. Regulatory concern (CAMELS 'C' component).

- Loan-to-deposit (15%): Liquidity risk. Banks lending more than they take
  in deposits rely on wholesale funding, which can dry up in stress.

- Efficiency ratio (15%): Operational risk. High or rising costs relative
  to revenue signal management problems or scale disadvantages.

- NIM trend (15%): Earnings trajectory. Declining margins compress the
  ability to absorb losses through earnings.

- Loan concentration (15%): Diversification. Banks heavily concentrated in
  one loan category (especially RE) are more vulnerable to sector shocks.
"""

import logging
import sqlite3
from collections import defaultdict

import numpy as np

import config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1. Peer Matching
# ---------------------------------------------------------------------------
def compute_loan_mix_vector(row: dict) -> np.ndarray:
    """
    Convert loan category shares into a normalized vector for cosine similarity.

    Args:
        row: dict with keys LOAN_CONC_RE, LOAN_CONC_CI, LOAN_CONC_CON, LOAN_CONC_AG

    Returns:
        numpy array of shape (4,) normalized to unit length, or zeros if no data
    """
    components = [
        row.get("LOAN_CONC_RE") or 0.0,
        row.get("LOAN_CONC_CI") or 0.0,
        row.get("LOAN_CONC_CON") or 0.0,
        row.get("LOAN_CONC_AG") or 0.0,
    ]
    vec = np.array(components, dtype=float)
    norm = np.linalg.norm(vec)
    if norm > 0:
        vec = vec / norm
    return vec


def cosine_similarity(v1: np.ndarray, v2: np.ndarray) -> float:
    """Compute cosine similarity between two vectors. Returns 0 if either is zero vector."""
    dot = np.dot(v1, v2)
    norm1 = np.linalg.norm(v1)
    norm2 = np.linalg.norm(v2)
    if norm1 == 0 or norm2 == 0:
        return 0.0
    return float(dot / (norm1 * norm2))


def assign_asset_decile(assets: list[float]) -> dict[float, int]:
    """
    Assign each bank to an asset-size decile (1-10) based on the most recent
    quarter's total assets.

    Args:
        assets: list of (CERT, ASSET) tuples

    Returns:
        dict mapping CERT -> decile (1-10)
    """
    # Sort by asset size
    sorted_assets = sorted(assets, key=lambda x: x[1])
    n = len(sorted_assets)
    decile_map = {}

    for i, (cert, asset) in enumerate(sorted_assets):
        decile = min(int(i / n * 10) + 1, 10)
        decile_map[cert] = decile

    return decile_map


def find_peers_for_bank(
    target_cert: int,
    target_decile: int,
    target_loan_mix: np.ndarray,
    all_banks: dict[int, dict],
    decile_map: dict[int, int],
    peer_group_size: int = config.PEER_GROUP_SIZE,
) -> list[tuple[int, float]]:
    """
    Find the N most similar banks to the target bank.

    Matching criteria:
    1. Same or adjacent asset decile (±1) — ensures size comparability
    2. Highest cosine similarity on loan mix — ensures business similarity

    Args:
        target_cert: CERT number of the target bank
        target_decile: asset decile of target (1-10)
        target_loan_mix: normalized loan mix vector of target
        all_banks: dict mapping CERT -> {loan_mix_vector, decile, name}
        decile_map: dict mapping CERT -> decile
        peer_group_size: number of peers to return (default 10)

    Returns:
        list of (CERT, similarity_score) tuples, sorted by similarity descending
    """
    candidates = []

    for cert, info in all_banks.items():
        if cert == target_cert:
            continue

        # Filter by asset decile: same or adjacent (±1)
        bank_decile = info["decile"]
        if abs(bank_decile - target_decile) > 1:
            continue

        # Compute cosine similarity on loan mix
        sim = cosine_similarity(target_loan_mix, info["loan_mix_vector"])
        candidates.append((cert, sim))

    # Sort by similarity descending, take top N
    candidates.sort(key=lambda x: x[1], reverse=True)
    return candidates[:peer_group_size]


def build_all_peer_groups(
    conn: sqlite3.Connection,
) -> dict[int, list[tuple[int, float]]]:
    """
    Build peer groups for all active banks.

    Returns:
        dict mapping CERT -> list of (peer_CERT, similarity) tuples
    """
    cur = conn.cursor()

    # Get latest quarter's data for each bank
    cur.execute("""
        SELECT CERT, ASSET, LOAN_CONC_RE, LOAN_CONC_CI, LOAN_CONC_CON, LOAN_CONC_AG
        FROM bank_quarters
        WHERE REPDATE = (SELECT MAX(REPDATE) FROM bank_quarters)
          AND BANK_STATUS = 'active'
    """)
    rows = cur.fetchall()

    if not rows:
        logger.warning("No active banks found for peer matching.")
        return {}

    # Build asset decile map
    assets = [(row[0], row[1]) for row in rows]
    decile_map = assign_asset_decile(assets)

    # Build bank info dict with loan mix vectors
    all_banks = {}
    for cert, asset, re, ci, con, ag in rows:
        loan_mix = compute_loan_mix_vector(
            {
                "LOAN_CONC_RE": re,
                "LOAN_CONC_CI": ci,
                "LOAN_CONC_CON": con,
                "LOAN_CONC_AG": ag,
            }
        )
        all_banks[cert] = {
            "loan_mix_vector": loan_mix,
            "decile": decile_map.get(cert, 5),
        }

    # Find peers for each bank
    peer_groups = {}
    for cert in all_banks:
        target_decile = all_banks[cert]["decile"]
        target_loan_mix = all_banks[cert]["loan_mix_vector"]
        peers = find_peers_for_bank(
            cert, target_decile, target_loan_mix, all_banks, decile_map
        )
        peer_groups[cert] = peers

    logger.info("Built peer groups for %d banks.", len(peer_groups))
    return peer_groups


# ---------------------------------------------------------------------------
# 2. Percentile Ranking
# ---------------------------------------------------------------------------
def compute_percentile_ranks(
    conn: sqlite3.Connection, peer_groups: dict[int, list[tuple[int, float]]]
):
    """
    For each bank, compute its percentile rank within its peer group on every
    ratio, for every quarter.

    Percentile rank = (number of peers with worse value) / (total peers) * 100
    For risk indicators, higher = worse, so a bank at the 90th percentile is
    riskier than 90% of its peers.

    Ratios ranked (direction matters):
    - RESERVE_RATIO: lower = riskier (invert for ranking)
    - EQUITY_TO_ASSETS: lower = riskier (invert)
    - LOAN_TO_DEPOSIT: higher = riskier
    - EEFFR: higher = riskier (less efficient)
    - NIM_TREND: lower = riskier (invert)
    - LOAN_CONC_RE: higher = more concentrated = riskier

    Returns:
        dict mapping (CERT, REPDATE) -> dict of ratio_name -> percentile_rank
    """
    cur = conn.cursor()

    # Get all bank-quarter data
    cur.execute("""
        SELECT CERT, REPDATE, RESERVE_RATIO, EQUITY_TO_ASSETS, LOAN_TO_DEPOSIT,
               EEFFR, NIM_TREND, LOAN_CONC_RE
        FROM bank_quarters
        WHERE BANK_STATUS = 'active'
        ORDER BY REPDATE, CERT
    """)
    rows = cur.fetchall()

    if not rows:
        logger.warning("No data for percentile ranking.")
        return {}

    # Group by quarter
    by_quarter = defaultdict(list)
    for row in rows:
        cert, repdate, res, eqa, ltd, eff, nimt, conc_re = row
        by_quarter[repdate].append(
            {
                "CERT": cert,
                "RESERVE_RATIO": res,
                "EQUITY_TO_ASSETS": eqa,
                "LOAN_TO_DEPOSIT": ltd,
                "EEFFR": eff,
                "NIM_TREND": nimt,
                "LOAN_CONC_RE": conc_re,
            }
        )

    # For each quarter, compute percentile ranks within peer groups
    percentile_ranks = {}

    for repdate, quarter_data in by_quarter.items():
        # Build lookup for this quarter
        quarter_lookup = {d["CERT"]: d for d in quarter_data}

        for target_cert, peers in peer_groups.items():
            if target_cert not in quarter_lookup:
                continue

            target_data = quarter_lookup[target_cert]

            # Collect peer values for each ratio
            peer_values = {
                "RESERVE_RATIO": [],
                "EQUITY_TO_ASSETS": [],
                "LOAN_TO_DEPOSIT": [],
                "EEFFR": [],
                "NIM_TREND": [],
                "LOAN_CONC_RE": [],
            }

            for peer_cert, _ in peers:
                if peer_cert in quarter_lookup:
                    peer_data = quarter_lookup[peer_cert]
                    for ratio in peer_values:
                        val = peer_data.get(ratio)
                        if val is not None:
                            peer_values[ratio].append(val)

            # Compute percentile rank for each ratio
            ranks = {}
            for ratio, values in peer_values.items():
                if not values:
                    ranks[ratio] = None
                    continue

                target_val = target_data.get(ratio)
                if target_val is None:
                    ranks[ratio] = None
                    continue

                # For RESERVE_RATIO and EQUITY_TO_ASSETS, lower = riskier
                # so we invert: rank = % of peers with HIGHER value
                if ratio in ["RESERVE_RATIO", "EQUITY_TO_ASSETS", "NIM_TREND"]:
                    worse_count = sum(1 for v in values if v > target_val)
                else:
                    # For LOAN_TO_DEPOSIT, EEFFR, LOAN_CONC_RE, higher = riskier
                    # rank = % of peers with LOWER value
                    worse_count = sum(1 for v in values if v < target_val)

                percentile = (worse_count / len(values)) * 100 if values else 50
                ranks[ratio] = percentile

            percentile_ranks[(target_cert, repdate)] = ranks

    logger.info(
        "Computed percentile ranks for %d bank-quarter observations.",
        len(percentile_ranks),
    )
    return percentile_ranks


# ---------------------------------------------------------------------------
# 3. Composite Early-Warning Score
# ---------------------------------------------------------------------------
def compute_composite_scores(
    percentile_ranks: dict[tuple[int, str], dict[str, float]],
    weights: dict[str, float] = None,
) -> dict[tuple[int, str], float]:
    """
    Compute a composite early-warning score from percentile ranks.

    The score is a weighted average of percentile ranks across key ratios.
    Higher score = higher risk (0-100 scale).

    Args:
        percentile_ranks: dict mapping (CERT, REPDATE) -> {ratio: percentile}
        weights: dict mapping ratio_name -> weight (must sum to 1.0)

    Returns:
        dict mapping (CERT, REPDATE) -> composite_score
    """
    if weights is None:
        weights = {
            "RESERVE_RATIO": 0.20,
            "EQUITY_TO_ASSETS": 0.20,
            "LOAN_TO_DEPOSIT": 0.15,
            "EEFFR": 0.15,
            "NIM_TREND": 0.15,
            "LOAN_CONC_RE": 0.15,
        }

    composite_scores = {}

    for (cert, repdate), ranks in percentile_ranks.items():
        weighted_sum = 0.0
        total_weight = 0.0

        for ratio, weight in weights.items():
            rank = ranks.get(ratio)
            if rank is not None:
                weighted_sum += rank * weight
                total_weight += weight

        if total_weight > 0:
            # Normalize to 0-100 scale
            score = weighted_sum / total_weight
            composite_scores[(cert, repdate)] = score
        else:
            composite_scores[(cert, repdate)] = None

    logger.info(
        "Computed composite scores for %d bank-quarter observations.",
        len(composite_scores),
    )
    return composite_scores


# ---------------------------------------------------------------------------
# 4. Trend Detection
# ---------------------------------------------------------------------------
def detect_trends(
    conn: sqlite3.Connection, consecutive_quarters: int = 3
) -> dict[int, list[str]]:
    """
    Flag banks whose key ratios have deteriorated for N+ consecutive quarters.

    Deterioration defined as:
    - RESERVE_RATIO: declining (lower reserves = worse)
    - EQUITY_TO_ASSETS: declining (thinner capital = worse)
    - LOAN_TO_DEPOSIT: rising (more liquidity risk = worse)
    - EEFFR: rising (less efficient = worse)

    Args:
        conn: database connection
        consecutive_quarters: number of consecutive quarters of deterioration to flag

    Returns:
        dict mapping CERT -> list of flag descriptions
    """
    cur = conn.cursor()

    # Get all bank data ordered by date
    cur.execute("""
        SELECT CERT, REPDATE, RESERVE_RATIO, EQUITY_TO_ASSETS,
               LOAN_TO_DEPOSIT, EEFFR
        FROM bank_quarters
        WHERE BANK_STATUS = 'active'
        ORDER BY CERT, REPDATE ASC
    """)
    rows = cur.fetchall()

    if not rows:
        return {}

    # Group by CERT
    by_cert = defaultdict(list)
    for cert, repdate, res, eqa, ltd, eff in rows:
        by_cert[cert].append(
            {
                "REPDATE": repdate,
                "RESERVE_RATIO": res,
                "EQUITY_TO_ASSETS": eqa,
                "LOAN_TO_DEPOSIT": ltd,
                "EEFFR": eff,
            }
        )

    trend_flags = {}

    for cert, quarters in by_cert.items():
        flags = []

        # Check each ratio for consecutive deterioration
        for ratio, direction in [
            ("RESERVE_RATIO", "declining"),
            ("EQUITY_TO_ASSETS", "declining"),
            ("LOAN_TO_DEPOSIT", "rising"),
            ("EEFFR", "rising"),
        ]:
            consecutive = 0
            prev_val = None

            for q in quarters:
                val = q.get(ratio)
                if val is None or prev_val is None:
                    prev_val = val
                    consecutive = 0
                    continue

                # Check if deteriorating
                if direction == "declining" and val < prev_val:
                    consecutive += 1
                elif direction == "rising" and val > prev_val:
                    consecutive += 1
                else:
                    consecutive = 0

                prev_val = val

            if consecutive >= consecutive_quarters:
                flags.append(f"{ratio} {direction} for {consecutive}+ quarters")

        if flags:
            trend_flags[cert] = flags

    logger.info("Detected trend flags for %d banks.", len(trend_flags))
    return trend_flags


# ---------------------------------------------------------------------------
# 5. Save to Database
# ---------------------------------------------------------------------------
def save_phase2_results(
    conn: sqlite3.Connection,
    peer_groups: dict[int, list[tuple[int, float]]],
    percentile_ranks: dict[tuple[int, str], dict[str, float]],
    composite_scores: dict[tuple[int, str], float],
    trend_flags: dict[int, list[str]],
):
    """
    Save Phase 2 results to database tables.
    """
    cur = conn.cursor()

    # Create tables if they don't exist
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS peer_groups (
            CERT            INTEGER,
            PEER_CERT       INTEGER,
            SIMILARITY      REAL,
            PRIMARY KEY (CERT, PEER_CERT)
        );

        CREATE TABLE IF NOT EXISTS percentile_ranks (
            CERT            INTEGER,
            REPDATE         TEXT,
            RESERVE_RATIO   REAL,
            EQUITY_TO_ASSETS REAL,
            LOAN_TO_DEPOSIT REAL,
            EEFFR           REAL,
            NIM_TREND       REAL,
            LOAN_CONC_RE    REAL,
            PRIMARY KEY (CERT, REPDATE)
        );

        CREATE TABLE IF NOT EXISTS composite_scores (
            CERT            INTEGER,
            REPDATE         TEXT,
            SCORE           REAL,
            PRIMARY KEY (CERT, REPDATE)
        );

        CREATE TABLE IF NOT EXISTS trend_flags (
            CERT            INTEGER,
            FLAG            TEXT,
            PRIMARY KEY (CERT, FLAG)
        );
    """)

    # Save peer groups
    peer_rows = []
    for cert, peers in peer_groups.items():
        for peer_cert, sim in peers:
            peer_rows.append((cert, peer_cert, sim))
    cur.executemany(
        "INSERT OR REPLACE INTO peer_groups (CERT, PEER_CERT, SIMILARITY) VALUES (?, ?, ?)",
        peer_rows,
    )

    # Save percentile ranks
    rank_rows = []
    for (cert, repdate), ranks in percentile_ranks.items():
        rank_rows.append(
            (
                cert,
                repdate,
                ranks.get("RESERVE_RATIO"),
                ranks.get("EQUITY_TO_ASSETS"),
                ranks.get("LOAN_TO_DEPOSIT"),
                ranks.get("EEFFR"),
                ranks.get("NIM_TREND"),
                ranks.get("LOAN_CONC_RE"),
            )
        )
    cur.executemany(
        """INSERT OR REPLACE INTO percentile_ranks
           (CERT, REPDATE, RESERVE_RATIO, EQUITY_TO_ASSETS, LOAN_TO_DEPOSIT,
            EEFFR, NIM_TREND, LOAN_CONC_RE)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        rank_rows,
    )

    # Save composite scores
    score_rows = []
    for (cert, repdate), score in composite_scores.items():
        score_rows.append((cert, repdate, score))
    cur.executemany(
        "INSERT OR REPLACE INTO composite_scores (CERT, REPDATE, SCORE) VALUES (?, ?, ?)",
        score_rows,
    )

    # Save trend flags
    flag_rows = []
    for cert, flags in trend_flags.items():
        for flag in flags:
            flag_rows.append((cert, flag))
    cur.executemany(
        "INSERT OR REPLACE INTO trend_flags (CERT, FLAG) VALUES (?, ?)",
        flag_rows,
    )

    conn.commit()
    logger.info("Saved Phase 2 results to database.")


# ---------------------------------------------------------------------------
# 6. Reporting Functions
# ---------------------------------------------------------------------------
def print_top_risk_banks(conn: sqlite3.Connection, n: int = 15):
    """
    Print the N highest-risk banks based on the most recent composite score.
    """
    import database as db

    cur = conn.cursor()
    cur.execute(
        """
        SELECT cs.CERT, cs.REPDATE, cs.SCORE, i.NAME, i.CITY
        FROM composite_scores cs
        JOIN institutions i ON cs.CERT = i.CERT
        WHERE cs.REPDATE = (SELECT MAX(REPDATE) FROM composite_scores)
        ORDER BY cs.SCORE DESC
        LIMIT ?
    """,
        (n,),
    )

    rows = cur.fetchall()
    print(f"\n{'=' * 80}")
    print(f"  TOP {n} HIGHEST-RISK IOWA BANKS (Latest Quarter)")
    print(f"{'=' * 80}")
    print(f"  {'Rank':<5} {'CERT':<7} {'Score':>7} {'Bank Name':<35} {'City':<15}")
    print(f"  {'-' * 5} {'-' * 7} {'-' * 7} {'-' * 35} {'-' * 15}")

    for i, (cert, repdate, score, name, city) in enumerate(rows, 1):
        print(f"  {i:<5} {cert:<7} {score:>7.1f} {name:<35} {city:<15}")
    print()


def print_bank_detail(conn: sqlite3.Connection, cert: int):
    """
    Print detailed analysis for a specific bank: peer group, percentile ranks,
    composite score trend, and trend flags.
    """
    import database as db

    bank_name = db.get_bank_name(conn, cert)
    cur = conn.cursor()

    print(f"\n{'=' * 80}")
    print(f"  DETAILED ANALYSIS: {bank_name} (CERT {cert})")
    print(f"{'=' * 80}")

    # Peer group
    cur.execute(
        """
        SELECT pg.PEER_CERT, pg.SIMILARITY, i.NAME, i.CITY
        FROM peer_groups pg
        JOIN institutions i ON pg.PEER_CERT = i.CERT
        WHERE pg.CERT = ?
        ORDER BY pg.SIMILARITY DESC
    """,
        (cert,),
    )
    peers = cur.fetchall()

    print(f"\n  Peer Group ({len(peers)} similar banks):")
    print(f"  {'CERT':<7} {'Similarity':>10} {'Bank Name':<35} {'City':<15}")
    print(f"  {'-' * 7} {'-' * 10} {'-' * 35} {'-' * 15}")
    for peer_cert, sim, name, city in peers:
        print(f"  {peer_cert:<7} {sim:>10.3f} {name:<35} {city:<15}")

    # Composite score trend (last 8 quarters)
    cur.execute(
        """
        SELECT REPDATE, SCORE
        FROM composite_scores
        WHERE CERT = ?
        ORDER BY REPDATE DESC
        LIMIT 8
    """,
        (cert,),
    )
    scores = cur.fetchall()

    print(f"\n  Composite Risk Score (last 8 quarters, higher = riskier):")
    print(f"  {'Date':<12} {'Score':>7}")
    print(f"  {'-' * 12} {'-' * 7}")
    for repdate, score in scores:
        if score is not None:
            print(f"  {repdate:<12} {score:>7.1f}")
        else:
            print(f"  {repdate:<12} {'--':>7}")

    # Trend flags
    cur.execute("SELECT FLAG FROM trend_flags WHERE CERT = ?", (cert,))
    flags = cur.fetchall()

    if flags:
        print(f"\n  Trend Flags:")
        for (flag,) in flags:
            print(f"    - {flag}")
    else:
        print(f"\n  No trend flags detected.")

    print()
