"""
Generic TTL-aware disk cache.

Every external data source in this project (yfinance, fear & greed, macro
calendar, news/catalysts) goes through this. The point: if a source is down
or rate-limited, callers get the last cached value (even if stale) instead of
a crash, and a clear "fetch failed, using cache from <time>" signal.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

if getattr(sys, "frozen", False):
    # Packaged .exe (PyInstaller onefile): the app runs out of a temp dir
    # (sys._MEIPASS) that's deleted when the process exits, so a cache
    # written there would never survive between launches — every run would
    # have to refetch everything from scratch, defeating the point of
    # caching. Persist next to the .exe itself instead.
    CACHE_ROOT = Path(sys.executable).resolve().parent / "data" / "cache"
else:
    CACHE_ROOT = Path(__file__).resolve().parents[2] / "data" / "cache"


def _path_for(namespace: str, key: str) -> Path:
    safe_key = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)
    d = CACHE_ROOT / namespace
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{safe_key}.json"


def _read_payload(namespace: str, key: str) -> Optional[dict]:
    p = _path_for(namespace, key)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _is_within_ttl(payload: dict, ttl_hours: float) -> bool:
    return (time.time() - payload.get("_cached_at", 0)) / 3600 <= ttl_hours


def get_cached(namespace: str, key: str, ttl_hours: float) -> Optional[Any]:
    """Return cached value if present and not older than ttl_hours, else None."""
    payload = _read_payload(namespace, key)
    if payload is None or not _is_within_ttl(payload, ttl_hours):
        return None
    return payload.get("value")


def get_cached_even_if_stale(namespace: str, key: str) -> Optional[Any]:
    """Fallback read: return whatever's cached regardless of age. Used when a
    live fetch fails and something is better than nothing."""
    payload = _read_payload(namespace, key)
    return None if payload is None else payload.get("value")


def set_cached(namespace: str, key: str, value: Any) -> None:
    p = _path_for(namespace, key)
    p.write_text(json.dumps({"_cached_at": time.time(), "value": value}, default=str))


def cached_fetch(
    namespace: str,
    key: str,
    ttl_hours: float,
    fetch_fn: Callable[[], Any],
) -> tuple[Any, bool]:
    """
    Fetch-through cache with graceful degradation.

    Returns (value, is_fresh). is_fresh=False means either a cached (possibly
    stale) value was used because the live fetch failed, or a stale cache hit.
    Raises only if fetch_fn fails AND there is no cache at all — callers should
    still catch that and render an "unavailable" state rather than crash a page.
    """
    value, is_fresh, _cached_at = cached_fetch_with_time(namespace, key, ttl_hours, fetch_fn)
    return value, is_fresh


def cached_fetch_with_time(
    namespace: str,
    key: str,
    ttl_hours: float,
    fetch_fn: Callable[[], Any],
) -> tuple[Any, bool, float]:
    """cached_fetch plus the epoch time the returned value was fetched at —
    for callers whose reading of the data depends on when it was taken."""
    payload = _read_payload(namespace, key)
    has_value = payload is not None and payload.get("value") is not None
    if has_value and _is_within_ttl(payload, ttl_hours):
        return payload["value"], True, payload.get("_cached_at", 0)

    try:
        value = fetch_fn()
    except Exception:
        if has_value:
            return payload["value"], False, payload.get("_cached_at", 0)
        raise

    # A failure to persist the cache (disk full, permissions, ...) must not
    # be mistaken for a failed fetch — we already have fresh data in hand,
    # so return it even if we couldn't write it to disk.
    try:
        set_cached(namespace, key, value)
    except Exception:
        pass
    return value, True, time.time()
