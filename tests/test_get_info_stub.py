"""yfinance returns {'trailingPegRatio': None} instead of raising when Yahoo
blocks a request; get_info must treat that as a failure and never cache it."""
import pytest

from src.common import cache, data_fetch


@pytest.fixture
def tmp_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path, raising=False)
    monkeypatch.setattr(cache, "_path_for", lambda ns, key: tmp_path / f"{ns.replace('/', '_')}_{key}.json")
    return tmp_path


class _T:
    def __init__(self, info):
        self.info = info


def _yf(monkeypatch, info):
    monkeypatch.setattr(data_fetch.yf, "Ticker", lambda t: _T(info))


def test_stub_answer_is_none_and_not_cached(tmp_cache, monkeypatch):
    _yf(monkeypatch, {"trailingPegRatio": None})
    assert data_fetch.get_info("ZZZ") is None
    assert cache.get_cached_even_if_stale("value/fundamentals", "info_ZZZ") is None


def test_cached_stub_is_fetched_again(tmp_cache, monkeypatch):
    cache.set_cached("value/fundamentals", "info_ZZZ", {"trailingPegRatio": None})
    _yf(monkeypatch, {"symbol": "ZZZ", "shortRatio": 2.5})
    assert data_fetch.get_info("ZZZ")["shortRatio"] == 2.5
    assert cache.get_cached_even_if_stale("value/fundamentals", "info_ZZZ")["symbol"] == "ZZZ"


def test_stub_falls_back_to_older_real_profile(tmp_cache, monkeypatch):
    cache.set_cached("value/fundamentals", "info_ZZZ", {"symbol": "ZZZ", "shortRatio": 1.0})
    _yf(monkeypatch, {"trailingPegRatio": None})
    assert data_fetch.get_info("ZZZ", ttl_hours=0)["shortRatio"] == 1.0


def test_real_cached_profile_is_used_without_fetch(tmp_cache, monkeypatch):
    cache.set_cached("value/fundamentals", "info_ZZZ", {"symbol": "ZZZ"})
    monkeypatch.setattr(data_fetch.yf, "Ticker", lambda t: (_ for _ in ()).throw(AssertionError("fetched")))
    assert data_fetch.get_info("ZZZ") == {"symbol": "ZZZ"}
