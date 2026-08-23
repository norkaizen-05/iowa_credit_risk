#!/usr/bin/env python3
"""
pipeline.py — Main entry point for the Iowa Community Bank Credit Risk
& Peer Benchmarking Engine.

Orchestrates:
  Phase 1 (Data Pipeline):
    1. Fetch all active Iowa bank institutions from FDIC API
    2. Fetch quarterly financials for each bank (with rate limiting + caching)
    3. Load into SQLite database
    4. Detect mergers & acquisitions (ceased banks)
    5. Engineer credit-risk and profitability ratios
    6. Print summary statistics

  Phase 2 (Peer Benchmarking & Risk Scoring):
    7. Build peer groups using asset decile + loan-mix cosine similarity
    8. Compute percentile ranks within peer groups
    9. Calculate composite early-warning scores
   10. Detect trend flags (3+ consecutive quarters of deterioration)
   11. Print top risk banks and detailed analysis

Usage:
    python pipeline.py                    # Run Phase 1 only (uses cache)
    python pipeline.py --phase2           # Run Phase 1 + Phase 2
    python pipeline.py --phase2-only      # Run Phase 2 only (requires Phase 1 data)
    python pipeline.py --refresh          # Force re-fetch from API
    python pipeline.py --refresh-institutions  # Re-fetch institution list only
    python pipeline.py --summary CERT     # Print ratio summary for a bank
    python pipeline.py --detail CERT      # Print detailed Phase 2 analysis for a bank
"""

import argparse
import logging
import sys
import time
from pathlib import Path

# Ensure project root is on the path
sys.path.insert(0, str(Path(__file__).parent))

import config
import fetcher
import database as db
import ratios
import benchmarking


def setup_logging():
    """Configure logging to both console and file."""
    Path(config.LOG_DIR).mkdir(parents=True, exist_ok=True)
    log_file = Path(config.LOG_DIR) / "pipeline.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, mode="a"),
        ],
    )


def run_pipeline(force_refresh: bool = False, refresh_institutions_only: bool = False):
    """Execute the full Phase 1 data pipeline."""
    logger = logging.getLogger("pipeline")
    start = time.monotonic()

    logger.info("=" * 60)
    logger.info("IOWA COMMUNITY BANK CREDIT RISK ENGINE — Phase 1")
    logger.info("=" * 60)

    # ------------------------------------------------------------------
    # Step 1: Fetch institutions
    # ------------------------------------------------------------------
    logger.info("\n--- Step 1: Fetching Iowa bank institutions ---")
    institutions = fetcher.fetch_institutions(force_refresh=force_refresh)
    logger.info("Found %d active Iowa institutions.", len(institutions))

    if not institutions:
        logger.error("No institutions returned. Check API connectivity.")
        return

    # ------------------------------------------------------------------
    # Step 2: Fetch financials
    # ------------------------------------------------------------------
    if refresh_institutions_only:
        logger.info("--refresh-institutions set; skipping financials fetch.")
        financials_by_cert = {}
    else:
        logger.info("\n--- Step 2: Fetching quarterly financials ---")
        financials_by_cert = fetcher.fetch_all_financials(
            institutions,
            force_refresh=force_refresh,
        )

    # ------------------------------------------------------------------
    # Step 3: Initialize DB and load data
    # ------------------------------------------------------------------
    logger.info("\n--- Step 3: Loading data into SQLite ---")
    conn = db.init_db()

    db.load_institutions(conn, institutions)

    if financials_by_cert:
        total_obs = db.load_financials(conn, financials_by_cert)
    else:
        # Count existing observations
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM financials_raw")
        total_obs = cur.fetchone()[0]
        logger.info("Using %d existing observations from database.", total_obs)

    # ------------------------------------------------------------------
    # Step 4: Detect mergers & acquisitions
    # ------------------------------------------------------------------
    logger.info("\n--- Step 4: Detecting mergers & acquisitions ---")
    ceased = db.detect_mergers(conn)

    # ------------------------------------------------------------------
    # Step 5: Engineer ratios
    # ------------------------------------------------------------------
    logger.info("\n--- Step 5: Engineering credit-risk ratios ---")
    n_ratios = ratios.compute_ratios(conn)

    # Re-apply M&A status to bank_quarters (since compute_ratios resets to 'active')
    if ceased:
        cur = conn.cursor()
        placeholders = ",".join("?" * len(ceased))
        cur.execute(
            f"UPDATE bank_quarters SET BANK_STATUS = 'ceased' WHERE CERT IN ({placeholders})",
            ceased,
        )
        conn.commit()

    # ------------------------------------------------------------------
    # Step 6: Summary
    # ------------------------------------------------------------------
    logger.info("\n--- Step 6: Pipeline summary ---")
    latest = db.get_latest_quarter(conn)
    all_certs = db.get_all_certs(conn)
    active_certs = [c for c in all_certs if c not in (ceased or [])]

    logger.info("  Database:              %s", config.DB_PATH)
    logger.info("  Total institutions:    %d", len(institutions))
    logger.info("  Active banks:          %d", len(active_certs))
    logger.info("  Ceased (M&A):          %d", len(ceased or []))
    logger.info("  Bank-quarter obs:      %d", total_obs)
    logger.info("  Latest quarter:        %s", latest)
    logger.info("  Ratios computed:       %d rows", n_ratios)

    elapsed = time.monotonic() - start
    logger.info("  Pipeline elapsed:      %.1f seconds", elapsed)
    logger.info("=" * 60)

    # Print a sample bank for sanity checking
    if active_certs:
        sample_cert = active_certs[0]
        ratios.print_ratio_summary(conn, sample_cert)

    conn.close()
    return conn


def run_phase2():
    """Execute Phase 2: Peer Benchmarking and Risk Scoring."""
    logger = logging.getLogger("pipeline")
    start = time.monotonic()

    logger.info("\n" + "=" * 60)
    logger.info("PHASE 2: PEER BENCHMARKING & RISK SCORING")
    logger.info("=" * 60)

    # Initialize database connection
    conn = db.init_db()

    # Check if Phase 1 data exists
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM bank_quarters")
    count = cur.fetchone()[0]
    if count == 0:
        logger.error("No data in bank_quarters. Run Phase 1 first.")
        conn.close()
        return

    # ------------------------------------------------------------------
    # Step 7: Build peer groups
    # ------------------------------------------------------------------
    logger.info("\n--- Step 7: Building peer groups ---")
    peer_groups = benchmarking.build_all_peer_groups(conn)

    # ------------------------------------------------------------------
    # Step 8: Compute percentile ranks
    # ------------------------------------------------------------------
    logger.info("\n--- Step 8: Computing percentile ranks within peer groups ---")
    percentile_ranks = benchmarking.compute_percentile_ranks(conn, peer_groups)

    # ------------------------------------------------------------------
    # Step 9: Compute composite scores
    # ------------------------------------------------------------------
    logger.info("\n--- Step 9: Computing composite early-warning scores ---")
    composite_scores = benchmarking.compute_composite_scores(percentile_ranks)

    # ------------------------------------------------------------------
    # Step 10: Detect trends
    # ------------------------------------------------------------------
    logger.info("\n--- Step 10: Detecting trend flags ---")
    trend_flags = benchmarking.detect_trends(conn, consecutive_quarters=3)

    # ------------------------------------------------------------------
    # Step 11: Save results and print summary
    # ------------------------------------------------------------------
    logger.info("\n--- Step 11: Saving Phase 2 results ---")
    benchmarking.save_phase2_results(
        conn, peer_groups, percentile_ranks, composite_scores, trend_flags
    )

    # Print top risk banks
    benchmarking.print_top_risk_banks(conn, n=15)

    elapsed = time.monotonic() - start
    logger.info("Phase 2 elapsed: %.1f seconds", elapsed)
    logger.info("=" * 60)

    conn.close()
    return conn


def show_summary(cert: int):
    """Print ratio summary for a specific bank."""
    conn = db.init_db()
    ratios.print_ratio_summary(conn, cert, last_n=12)
    conn.close()


def show_detail(cert: int):
    """Print detailed Phase 2 analysis for a specific bank."""
    conn = db.init_db()
    benchmarking.print_bank_detail(conn, cert)
    conn.close()


def main():
    parser = argparse.ArgumentParser(
        description="Iowa Community Bank Credit Risk Engine — Pipeline"
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force re-fetch all data from the FDIC API (ignore cache)",
    )
    parser.add_argument(
        "--refresh-institutions",
        action="store_true",
        help="Re-fetch only the institution list from the API",
    )
    parser.add_argument(
        "--phase2",
        action="store_true",
        help="Run Phase 2 (peer benchmarking & risk scoring) after Phase 1",
    )
    parser.add_argument(
        "--phase2-only",
        action="store_true",
        help="Run Phase 2 only (requires Phase 1 data to exist)",
    )
    parser.add_argument(
        "--summary",
        type=int,
        metavar="CERT",
        help="Print ratio summary for a specific bank CERT number",
    )
    parser.add_argument(
        "--detail",
        type=int,
        metavar="CERT",
        help="Print detailed Phase 2 analysis for a specific bank CERT number",
    )
    args = parser.parse_args()

    setup_logging()

    if args.summary:
        show_summary(args.summary)
    elif args.detail:
        show_detail(args.detail)
    elif args.phase2_only:
        run_phase2()
    else:
        run_pipeline(
            force_refresh=args.refresh,
            refresh_institutions_only=args.refresh_institutions,
        )
        if args.phase2:
            run_phase2()


if __name__ == "__main__":
    main()