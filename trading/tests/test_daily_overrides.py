"""Per-instrument Daily bot settings (e.g. Gold on M5 next to FX on M15)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from trading.adapters.mt5.adapter import MT5Adapter, MT5Settings
from trading.engine.signals import evaluate_daily
from trading.instruments.spec import InstrumentRegistry
from trading.strategies.daily_trading.config import DailyTradingConfig
from trading.tests.test_mt5_adapter import FakeMT5

GOLD = {"timeframe": "M5", "stop_atr_mult": 1.0, "min_stop_pips": 15, "max_stop_pips": 35}


def test_override_merges_with_bot_wide_settings():
    cfg = DailyTradingConfig(instruments=["EURUSD", "XAUUSD"], overrides={"XAUUSD": GOLD})
    tf, p = cfg.settings_for("XAUUSD")
    assert tf == "M5"
    assert (p.stop_atr_mult, p.min_stop_pips, p.max_stop_pips) == (1.0, 15, 35)
    assert p.target_atr_mult == cfg.params.target_atr_mult  # not overridden -> bot-wide value
    assert cfg.settings_for("EURUSD") == (cfg.timeframe, cfg.params)


def test_override_must_name_a_traded_instrument_and_stay_valid():
    with pytest.raises(ValidationError, match="not traded by this bot"):
        DailyTradingConfig(instruments=["EURUSD"], overrides={"XAUUSD": GOLD})
    with pytest.raises(ValidationError, match="min_stop_pips must not exceed max_stop_pips"):
        DailyTradingConfig(instruments=["XAUUSD"], overrides={"XAUUSD": {"min_stop_pips": 60}})
    with pytest.raises(ValidationError, match="unsupported timeframe"):
        DailyTradingConfig(instruments=["XAUUSD"], overrides={"XAUUSD": {"timeframe": "M7"}})


def test_evaluation_fetches_each_instrument_on_its_own_timeframe():
    requested: list[tuple[str, str]] = []

    class Market:
        def get_candles(self, symbol, timeframe, start, end):
            requested.append((symbol, timeframe))
            return []

    cfg = DailyTradingConfig(
        instruments=["EURUSD", "XAUUSD"],
        overrides={"XAUUSD": GOLD},
        session={"start": "00:00", "end": "20:30", "close_time": "20:45"},
    )
    now = datetime(2026, 10, 26, 10, 0, tzinfo=UTC)  # Monday
    res = evaluate_daily("daily-trading", cfg, InstrumentRegistry(), Market(), now, set())  # type: ignore[arg-type]
    assert requested == [("EURUSD", "M15"), ("XAUUSD", "M5")]
    assert {d["symbol"] for d in res.diagnostics} == {"EURUSD", "XAUUSD"}


def test_mt5_gold_spec_uses_ten_cent_pips():
    class GoldMT5(FakeMT5):
        def symbol_info(self, name):
            return NS(
                name=name,
                point=0.01,
                digits=2,
                currency_base="XAU",
                currency_profit="USD",
                trade_tick_size=0.01,
                trade_contract_size=100.0,
                volume_min=0.01,
                volume_max=100.0,
                volume_step=0.01,
                trade_stops_level=0,
                trade_freeze_level=0,
                trade_mode=4,
                filling_mode=self.filling_flags,
                visible=True,
            )

    a = MT5Adapter(MT5Settings(login=123, server="Demo", password_secret="pw"), mt5_module=GoldMT5())
    a.connect()
    spec = a.instrument_spec("XAUUSD")
    assert spec.pip_size == 0.1
    assert spec.pips_to_price(35) == 3.5
    assert spec.contract_size == 100.0


def test_higher_timeframe_filter_blocks_setups_against_its_trend():
    import math
    from datetime import timedelta

    from trading.interfaces.types import Side
    from trading.market_data.models import Candle
    from trading.strategies.daily_trading.config import TrendFollowingParams
    from trading.strategies.daily_trading.trend_following import TrendFollowingBaseline, htf_trend

    def series(tf_min, closes, end):
        n = len(closes)
        return [
            Candle(end - timedelta(minutes=tf_min * (n - k)), c, c + 0.4, c - 0.4, c)
            for k, c in enumerate(closes)
        ]

    t0 = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)
    falling_h4 = series(240, [4100 - 2.0 * k for k in range(80)], t0)
    assert htf_trend(falling_h4, "H4", 20, 50, t0) is Side.SELL
    assert htf_trend(falling_h4[:30], "H4", 20, 50, t0) is None  # not enough history

    # M5 uptrend with regular dips: find the first bar where the plain rule says BUY.
    closes = [4000 + 0.03 * k + 1.5 * math.sin(k / 6) for k in range(700)]
    spec = InstrumentRegistry().get("XAUUSD")
    plain = TrendFollowingBaseline(TrendFollowingParams(max_stop_pips=1000), "M5")
    filtered = TrendFollowingBaseline(TrendFollowingParams(max_stop_pips=1000, htf_timeframe="H4"), "M5")
    for n in range(plain.required_bars() + 1, len(closes)):
        now = t0 + timedelta(minutes=5 * n)
        m5 = series(5, closes[:n], now)
        ev = plain.evaluate("XAUUSD", spec, m5, now)
        if ev.signal is not None and ev.signal.side is Side.BUY:
            break
    else:
        raise AssertionError("fixture never produced a BUY setup")
    h4 = series(240, [4100 - 2.0 * k for k in range(80)], now)
    blocked = filtered.evaluate("XAUUSD", spec, m5, now, h4)
    assert blocked.signal is None and "against the H4 trend" in blocked.reason
    rising = series(240, [3900 + 2.0 * k for k in range(80)], now)
    allowed = filtered.evaluate("XAUUSD", spec, m5, now, rising)
    assert allowed.signal is not None and allowed.signal.side is Side.BUY


def test_monday_morning_lookback_reaches_past_the_weekend():
    """A bars-based lookback on Monday morning landed inside the weekend and returned too few candles."""
    from datetime import timedelta

    starts = {}

    class Market:
        def get_candles(self, symbol, timeframe, start, end):
            starts[symbol] = start
            return []

    cfg = DailyTradingConfig(
        instruments=["XAUUSD"],
        overrides={"XAUUSD": GOLD},
        session={"start": "00:00", "end": "20:30", "close_time": "20:45"},
    )
    monday = datetime(2026, 11, 2, 6, 52, tzinfo=UTC)
    evaluate_daily("daily-trading", cfg, InstrumentRegistry(), Market(), monday, set())  # type: ignore[arg-type]
    last_friday_close = datetime(2026, 10, 30, 21, 0, tzinfo=UTC)
    # Needs ~17h of M5 trading before the weekend gap, so the window must start well before Friday's close.
    assert starts["XAUUSD"] <= last_friday_close - timedelta(hours=17)


def test_volatility_cap_skips_setups_when_the_stop_cannot_cover_the_noise():
    import math
    from datetime import timedelta

    from trading.interfaces.types import Side
    from trading.market_data.models import Candle
    from trading.strategies.daily_trading.config import TrendFollowingParams
    from trading.strategies.daily_trading.trend_following import TrendFollowingBaseline

    t0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    closes = [4000 + 0.03 * k + 1.5 * math.sin(k / 6) for k in range(700)]
    spec = InstrumentRegistry().get("XAUUSD")

    def series(n, now, wick):
        return [
            Candle(now - timedelta(minutes=5 * (n - k)), c, c + wick, c - wick, c)
            for k, c in enumerate(closes[:n])
        ]

    plain = TrendFollowingBaseline(TrendFollowingParams(max_stop_pips=1000), "M5")
    for n in range(plain.required_bars() + 1, len(closes)):
        now = t0 + timedelta(minutes=5 * n)
        if (
            ev := plain.evaluate("XAUUSD", spec, series(n, now, 0.4), now)
        ).signal and ev.signal.side is Side.BUY:
            break
    capped = TrendFollowingBaseline(TrendFollowingParams(max_stop_pips=1000, max_atr_pips=45), "M5")
    calm = capped.evaluate("XAUUSD", spec, series(n, now, 0.4), now)  # ATR ~1 -> ~10 pips
    wild = capped.evaluate("XAUUSD", spec, series(n, now, 4.0), now)  # ATR ~8 -> ~80 pips
    assert calm.signal is not None
    assert wild.signal is None and "too volatile" in wild.reason
