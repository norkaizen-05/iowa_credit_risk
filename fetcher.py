"""
fetcher.py — Pull Iowa bank institutions and quarterly financials from the
FDIC BankFind Suite API.

Handles:
  - Rate limiting (respects x-ratelimit-limit header, default ~10 req/s)
  - Disk caching of raw JSON so we never re-pull data we already have
  - Pagination for the institutions endpoint (offset/limit)
  - Per-CERT financials with up to 15 years of quarterly data

Usage:
    from fetcher import fetch_institutions, fetch_all_financials
    institutions = fetch_institutions()
    financials   = fetch_all_financials(institutions)
"""

import json
import logging
import os
import time
from pathlib import Path

import requests

import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Session with retry logic
# ---------------------------------------------------------------------------
_session = requests.Session()
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

_retry_strategy = Retry(
    total=3,
    backoff_factor=1,  # 1s, 2s, 4s between retries
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
)
_adapter = HTTPAdapter(max_retries=_retry_strategy)
_session.mount("https://", _adapter)
_session.mount("http://", _adapter)


# ---------------------------------------------------------------------------
# Rate-limiter
# ---------------------------------------------------------------------------
class RateLimiter:
    """Simple token-bucket rate limiter."""

    def __init__(self, calls_per_second: int = config.RATE_LIMIT_PER_SECOND):
        self.min_interval = 1.0 / calls_per_second
        self.last_call = 0.0

    def wait(self):
        elapsed = time.monotonic() - self.last_call
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self.last_call = time.monotonic()


_limiter = RateLimiter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _cache_path(cert: int | str, endpoint: str) -> Path:
    """Return the on-disk cache path for a given CERT and endpoint."""
    safe = str(cert).replace("/", "_")
    return Path(config.RAW_CACHE_DIR) / f"{endpoint}_{safe}.json"


def _save_cache(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f)


def _load_cache(path: Path) -> dict | None:
    if path.exists():
        with open(path) as f:
            return json.load(f)
    return None


def _get(url: str, params: dict) -> dict:
    """Rate-limited GET with automatic redirect following."""
    _limiter.wait()
    resp = _session.get(
        url, params=params, timeout=config.REQUEST_TIMEOUT, allow_redirects=True
    )
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# Institutions
# ---------------------------------------------------------------------------
def fetch_institutions(force_refresh: bool = False) -> list[dict]:
    """
    Pull all active Iowa banks from the FDIC institutions endpoint.

    Returns a list of dicts, each containing at minimum:
        CERT, NAME, CITY, STALP, ASSET, OFFICES, ESTYMD

    Results are cached to data/raw/institutions.json.
    """
    cache = Path(config.RAW_CACHE_DIR) / "institutions.json"

    if not force_refresh:
        cached = _load_cache(cache)
        if cached is not None:
            logger.info(
                "Loaded %d institutions from cache.", len(cached.get("data", []))
            )
            return cached["data"]

    logger.info("Fetching Iowa institutions from FDIC API...")
    all_data = []
    offset = 0
    limit = 10_000

    while True:
        params = {**config.INSTITUTIONS_PARAMS, "offset": offset, "limit": limit}
        result = _get(config.INSTITUTIONS_URL, params)

        raw_batch = result.get("data", [])
        # The FDIC API wraps each record as {"data": {...}, "score": 0}
        # Unwrap to get flat dicts.
        batch = []
        for item in raw_batch:
            if isinstance(item, dict) and "data" in item:
                batch.append(item["data"])
            else:
                batch.append(item)

        all_data.extend(batch)
        logger.info("  Fetched %d institutions (offset=%d)", len(batch), offset)

        meta = result.get("meta", {})
        total = meta.get("total", 0)

        if offset + len(batch) >= total or len(batch) == 0:
            break
        offset += limit

    _save_cache(cache, {"data": all_data, "meta": {"total": len(all_data)}})
    logger.info("Total Iowa institutions: %d", len(all_data))
    return all_data


# ---------------------------------------------------------------------------
# Financials (per CERT)
# ---------------------------------------------------------------------------
def fetch_financials_for_cert(cert: int, force_refresh: bool = False) -> list[dict]:
    """
    Pull quarterly financial data for a single bank (identified by CERT number).

    Returns a list of dicts (one per quarter), sorted by REPDATE descending.
    Cached to data/raw/financials_{CERT}.json.
    """
    cache = _cache_path(cert, "financials")

    if not force_refresh:
        cached = _load_cache(cache)
        if cached is not None:
            return cached.get("data", [])

    params = {
        **config.FINANCIALS_BASE_PARAMS,
        "filters": f"CERT:{cert}",
    }
    result = _get(config.FINANCIALS_URL, params)
    raw_data = result.get("data", [])
    # Unwrap FDIC envelope: each item is {"data": {...}, "score": 0}
    data = []
    for item in raw_data:
        if isinstance(item, dict) and "data" in item:
            data.append(item["data"])
        else:
            data.append(item)

    _save_cache(cache, {"cert": cert, "data": data})
    return data


def fetch_all_financials(
    institutions: list[dict],
    force_refresh: bool = False,
    progress_every: int = 25,
) -> dict[int, list[dict]]:
    """
    Loop through all institutions and fetch quarterly financials for each.

    Args:
        institutions: list of institution dicts (must contain 'CERT')
        force_refresh: if True, ignore cache and re-pull everything
        progress_every: log progress every N banks

    Returns:
        dict mapping CERT (int) -> list of quarterly financial dicts
    """
    total = len(institutions)
    results = {}
    failed = []

    logger.info("Starting financial data pull for %d banks...", total)

    for i, inst in enumerate(institutions, 1):
        cert = int(inst["CERT"])
        try:
            data = fetch_financials_for_cert(cert, force_refresh=force_refresh)
            results[cert] = data
        except Exception as e:
            logger.warning("  FAILED cert=%d (%s): %s", cert, inst.get("NAME", "?"), e)
            failed.append({"cert": cert, "name": inst.get("NAME", ""), "error": str(e)})
            results[cert] = []

        if i % progress_every == 0 or i == total:
            logger.info("  Progress: %d / %d banks fetched", i, total)

    # Save a manifest of what succeeded / failed
    manifest_path = Path(config.RAW_CACHE_DIR) / "fetch_manifest.json"
    manifest = {
        "total_institutions": total,
        "successful": sum(1 for v in results.values() if len(v) > 0),
        "failed_count": len(failed),
        "failed": failed,
        "total_observations": sum(len(v) for v in results.values()),
    }
    _save_cache(manifest_path, manifest)
    logger.info(
        "Fetch complete: %d succeeded, %d failed, %d total bank-quarter observations.",
        manifest["successful"],
        len(failed),
        manifest["total_observations"],
    )

    return results
