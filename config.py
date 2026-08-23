"""
Configuration for the Iowa Community Bank Credit Risk & Peer Benchmarking Engine.
All API endpoints, field lists, and pipeline settings live here.
"""

# ---------------------------------------------------------------------------
# FDIC BankFind Suite API
# ---------------------------------------------------------------------------
FDIC_BASE = "https://api.fdic.gov"

# Institutions endpoint — pull all active Iowa banks
INSTITUTIONS_URL = f"{FDIC_BASE}/banks/institutions"
INSTITUTIONS_PARAMS = {
    "filters": "STALP:IA AND ACTIVE:1",
    "fields": "CERT,NAME,CITY,STALP,ASSET,OFFICES,ESTYMD",
    "limit": 10_000,  # well above the ~226 active IA banks
}

# Financials endpoint — quarterly call-report data per CERT
FINANCIALS_URL = f"{FDIC_BASE}/banks/financials"
FINANCIALS_FIELDS = [
    # Dates & identifiers
    "CERT",
    "REPDTE",
    # Balance-sheet items (reported in thousands of dollars)
    "ASSET",  # Total assets
    "LNLS",  # Gross loans and leases (before reserve)
    "LNLSNET",  # Net loans and leases (after reserve)
    "LNATRES",  # Allowance for loan and lease losses (reserve)
    "LNLSDEP",  # Loans to deposits ratio (computed by FDIC)
    "DEP",  # Total deposits
    "EQ",  # Total equity
    "LNCI",  # Commercial & industrial loans
    "LNRE",  # Real estate loans
    "LNCON",  # Consumer loans
    "LNAGR",  # Agricultural loans
    # Profitability / ratios already computed by FDIC
    "ROA",  # Return on assets (%)
    "ROE",  # Return on equity (%)
    "NIMY",  # Net interest margin (decimal, e.g. 0.039 = 3.9%)
    "EEFFR",  # Efficiency ratio (decimal, e.g. 0.55 = 55%)
]
FINANCIALS_BASE_PARAMS = {
    "fields": ",".join(FINANCIALS_FIELDS),
    "sort_by": "REPDTE",
    "sort_order": "DESC",
    "limit": 10_000,  # enough for 15 years * 4 quarters = 60 rows per bank
}

# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------
# The FDIC API returns x-ratelimit-limit: 10 (requests per window).
# We stay conservative: 10 requests/second max, with a small sleep between calls.
RATE_LIMIT_PER_SECOND = 9
REQUEST_TIMEOUT = 30  # seconds

# ---------------------------------------------------------------------------
# Data pipeline settings
# ---------------------------------------------------------------------------
DB_PATH = "data/iowa_banks.db"
RAW_CACHE_DIR = "data/raw"
LOG_DIR = "logs"

# How many quarters to pull (15 years * 4 = 60)
MAX_QUARTERS = 60

# ---------------------------------------------------------------------------
# Peer benchmarking defaults (used in Phase 2, declared here for consistency)
# ---------------------------------------------------------------------------
PEER_GROUP_SIZE = 10
ASSET_DECILES = 10

# ---------------------------------------------------------------------------
# Composite risk-score weights (Phase 2)
# Justification for each weight should be documented in the README.
# ---------------------------------------------------------------------------
RISK_WEIGHTS = {
    "npl_ratio": 0.25,
    "reserve_coverage": 0.20,
    "texas_ratio": 0.20,
    "efficiency_ratio": 0.15,
    "equity_to_assets": 0.10,
    "nim_trend": 0.10,
}
