import json
import time

import pytest

import run
import tools
from config import FINANCE_ANALYST
from tools import get_stock_data


class FakeSeries:
    def __init__(self, items):
        self._items = items

    def tail(self, n):
        return FakeSeries(self._items[-n:])

    def items(self):
        return iter(self._items)


class FakeHistory:
    def __init__(self, closes):
        self._closes = closes

    def __len__(self):
        return len(self._closes)

    def __getitem__(self, key):
        assert key == "Close"
        return FakeSeries(self._closes)


class FakeTicker:
    def __init__(self, symbol, closes=None, fast=None, info=None, raise_on=None):
        self.symbol = symbol
        self._closes = closes if closes is not None else [(f"2026-12-0{i}", 100.0 + i) for i in range(1, 8)]
        self.fast_info = fast if fast is not None else {
            "last_price": 107.0, "market_cap": 1.5e12, "year_low": 80.0, "year_high": 120.0,
        }
        self._info = info if info is not None else {"trailingPE": 28.4}
        self._raise_on = raise_on

    def history(self, **kwargs):
        assert "timeout" in kwargs
        if self._raise_on == "history":
            raise RuntimeError("network down")
        return FakeHistory(self._closes)

    @property
    def info(self):
        return self._info


def fake_yf(**ticker_kwargs):
    seen = []

    class Mod:
        @staticmethod
        def Ticker(symbol):
            seen.append(symbol)
            return FakeTicker(symbol, **ticker_kwargs)

    Mod.seen = seen
    return Mod


@pytest.fixture
def use_fake(monkeypatch):
    def install(**kwargs):
        mod = fake_yf(**kwargs)
        monkeypatch.setattr(tools, "_load_yfinance", lambda: mod)
        return mod
    return install


def test_snapshot_fields(use_fake):
    mod = use_fake()
    data = json.loads(get_stock_data("aapl", "/unused"))
    assert mod.seen == ["AAPL"]
    assert data["price"] == 107.0
    assert data["market_cap"] == 1.5e12
    assert data["pe_ratio"] == 28.4
    assert (data["week52_low"], data["week52_high"]) == (80.0, 120.0)
    assert [c["close"] for c in data["last_5_closes"]] == [103.0, 104.0, 105.0, 106.0, 107.0]


def test_class_share_ticker_allowed(use_fake):
    use_fake()
    assert not get_stock_data("BRK.B", "/unused").startswith("ERROR")


@pytest.mark.parametrize("bad", ["", "TOOLONG", "AAPL; rm -rf /", "../etc", "A1", "$SPY", "aa pl", "AAPL\n"])
def test_invalid_ticker_rejected_without_network(use_fake, bad):
    mod = use_fake()
    assert get_stock_data(bad, "/unused").startswith("ERROR: invalid ticker")
    assert mod.seen == []


def test_non_string_ticker(use_fake):
    assert get_stock_data(123, "/unused").startswith("ERROR")


def test_upstream_exception_becomes_error_string(use_fake):
    use_fake(raise_on="history")
    result = get_stock_data("MSFT", "/unused")
    assert result.startswith("ERROR: could not fetch data for MSFT")


def test_no_data_is_error(use_fake):
    use_fake(closes=[], fast={})
    assert get_stock_data("ZZZZ", "/unused").startswith("ERROR: no market data")


def test_timeout_returns_error(monkeypatch):
    monkeypatch.setattr(tools, "STOCK_DATA_TIMEOUT_S", 0.2)

    def slow():
        time.sleep(2)

    monkeypatch.setattr(tools, "_fetch_stock_snapshot", lambda t: slow())
    start = time.monotonic()
    assert "timed out" in get_stock_data("AAPL", "/unused")
    assert time.monotonic() - start < 1.5


def test_missing_yfinance(monkeypatch):
    def boom():
        raise ImportError("no yfinance")
    monkeypatch.setattr(tools, "_load_yfinance", boom)
    assert get_stock_data("AAPL", "/unused") == "ERROR: yfinance is not installed."


def test_finance_toolset_is_least_privilege():
    assert set(FINANCE_ANALYST.allowed_tools) == {"get_stock_data", "write_file"}
    assert "run_python" not in FINANCE_ANALYST.allowed_tools
    assert "search_web" not in FINANCE_ANALYST.allowed_tools


def test_finance_toolset_reachable_from_cli():
    args = run.parse_args(["--toolset", "finance_analyst"])
    assert run.TOOLSETS[args.toolset] is FINANCE_ANALYST
