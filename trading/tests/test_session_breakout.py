"""Session range breakout for the Daily bot (London / New York range breaks on Gold)."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from trading.backtesting.engine import run_backtest
from trading.backtesting.models import BacktestConfig
from trading.engine.signals import evaluate_daily
from trading.instruments.spec import InstrumentRegistry
from trading.interfaces.types import Side
from trading.market_data.models import Candle
from trading.market_data.synthetic import SyntheticMarketData
from trading.strategies.daily_trading.config import (
    DailyTradingConfig,
    SessionBreakoutParams,
    TrendFollowingParams,
)
from trading.strategies.daily_trading.session_breakout import SessionBreakout
from trading.strategies.daily_trading.trend_following import build_daily_strategy

GOLD = InstrumentRegistry().get("XAUUSD")
DAY = datetime(2026, 11, 17, tzinfo=UTC)  # Tuesday
FIVE = timedelta(minutes=5)
PARAMS = TrendFollowingParams(stop_atr_mult=1.5, min_stop_pips=15, max_stop_pips=80)


def london_day(after: list[float]) -> list[Candle]:
    """00:00-07:00 range between 3700 and 3710, then one candle per close in ``after``."""
    out = []
    for k in range(84):
        mid = 3703.0 if k % 2 else 3707.0
        hi = 3710.0 if k == 40 else mid + 1
        lo = 3700.0 if k == 41 else mid - 1
        out.append(Candle(DAY + k * FIVE, mid, hi, lo, mid))
    for n, close in enumerate(after):
        t = DAY + timedelta(hours=7) + n * FIVE
        out.append(Candle(t, close, max(close, 3709.0) + 0.5, min(close, 3701.0) - 0.5, close))
    return out


def evaluate(candles, breakout=None):
    strat = SessionBreakout(PARAMS, breakout or SessionBreakoutParams(), "M5", "daily-trading")
    return strat.evaluate("XAUUSD", GOLD, candles, candles[-1].time + FIVE)


def test_first_close_above_the_london_range_is_a_buy_with_target_in_r():
    ev = evaluate(london_day([3705.0, 3711.5]))
    assert ev.signal is not None and ev.signal.side is Side.BUY
    assert ev.details["range_high"] == 3710.0 and ev.details["range_low"] == 3700.0
    assert ev.signal.target_distance == pytest.approx(ev.signal.stop_distance * 1.5)
    assert ev.signal.dedupe_key == "daily:daily-trading:XAUUSD:2026-11-17:london:BUY"


def test_each_direction_triggers_once_per_session():
    assert evaluate(london_day([3711.5, 3708.0, 3712.0])).signal is None  # second close above: no repeat
    sell = evaluate(london_day([3711.5, 3705.0, 3698.5]))
    assert sell.signal is not None and sell.signal.side is Side.SELL  # the other side is still allowed
    one_way = evaluate(london_day([3711.5, 3705.0, 3698.5]), SessionBreakoutParams(both_directions=False))
    assert one_way.signal is None and "already taken" in one_way.reason


def test_no_signal_outside_windows_or_on_a_range_of_the_wrong_size():
    in_range = london_day([])[:60]
    assert "outside breakout windows" in evaluate(in_range).reason
    narrow = evaluate(london_day([3711.5]), SessionBreakoutParams(min_range_pips=150))
    assert narrow.signal is None and "outside 150-700" in narrow.reason


def test_volatility_cap_and_stop_clamp_apply():
    capped = SessionBreakout(PARAMS.model_copy(update={"max_atr_pips": 5}), SessionBreakoutParams(), "M5")
    candles = london_day([3711.5])
    ev = capped.evaluate("XAUUSD", GOLD, candles, candles[-1].time + FIVE)
    assert ev.signal is None and "too volatile" in ev.reason
    tight = SessionBreakout(PARAMS.model_copy(update={"max_stop_pips": 20}), SessionBreakoutParams(), "M5")
    ev = tight.evaluate("XAUUSD", GOLD, candles, candles[-1].time + FIVE)
    assert ev.signal is not None and ev.signal.stop_distance == pytest.approx(GOLD.pips_to_price(20))


def test_config_validation():
    with pytest.raises(ValidationError, match="range_start < range_end < entry_end"):
        SessionBreakoutParams(
            sessions=[{"name": "x", "range_start": "07:00", "range_end": "06:00", "entry_end": "08:00"}]
        )
    with pytest.raises(ValidationError, match="names must be unique"):
        s = {"name": "x", "range_start": "00:00", "range_end": "01:00", "entry_end": "02:00"}
        SessionBreakoutParams(sessions=[s, s])
    with pytest.raises(ValueError, match="unknown daily strategy"):
        build_daily_strategy("nope", PARAMS, "M5")
    assert isinstance(build_daily_strategy("session_breakout", PARAMS, "M5"), SessionBreakout)


def test_live_evaluation_uses_the_configured_breakout_strategy():
    candles = london_day([3705.0, 3711.5])

    class Market:
        def get_candles(self, symbol, timeframe, start, end):
            return [c for c in candles if start <= c.time <= end]

    cfg = DailyTradingConfig(
        instruments=["XAUUSD"],
        strategy_name="session_breakout",
        timeframe="M5",
        params=PARAMS,
        session={"start": "00:00", "end": "20:30", "close_time": "20:45"},
    )
    now = candles[-1].time + FIVE
    res = evaluate_daily("daily-trading", cfg, InstrumentRegistry(), Market(), now, set())  # type: ignore[arg-type]
    assert [s.side for s in res.signals] == [Side.BUY]
    again = evaluate_daily(
        "daily-trading",
        cfg,
        InstrumentRegistry(),
        Market(),
        now,
        {res.signals[0].dedupe_key},  # type: ignore[arg-type]
    )
    assert again.signals == []


def test_backtester_runs_the_breakout_strategy():
    start, end = datetime(2025, 1, 6, tzinfo=UTC), datetime(2025, 1, 25, tzinfo=UTC)
    data = SyntheticMarketData(seed=7).candles_frame("EURUSD", "M1", start, end)
    strategy = {
        "instruments": ["EURUSD"],
        "strategy_name": "session_breakout",
        "timeframe": "M15",
        "params": {"stop_atr_mult": 1.5, "min_stop_pips": 5, "max_stop_pips": 60},
        "breakout": {"min_range_pips": 1, "max_range_pips": 1000, "target_r": 1.5},
        "session": {"start": "00:00", "end": "20:30", "close_time": "20:45"},
        "max_trades_per_day": 10,
        "cooldown_minutes": 0,
    }
    cfg = BacktestConfig(bot_kind="daily_trading", symbol="EURUSD", start=start, end=end, strategy=strategy)
    r = run_backtest(cfg, data, InstrumentRegistry.with_defaults().get("EURUSD"))
    assert r.counters["signals"] > 0 and r.metrics["trade_count"] > 0
    entry_times = [datetime.fromisoformat(t["entry_time"]).time() for t in r.trades]
    assert all(time(7, 0) <= x < time(11, 30) or time(13, 30) <= x < time(15, 30) for x in entry_times)
