"""Session range breakout (EXPERIMENTAL - not a proven profitable system).

For each configured session (UTC, same day), evaluated on the last CLOSED candle only:

range  = high/low of the candles opening in [range_start, range_end)
LONG   when the candle closes above the range high, and no earlier candle in this
       session's entry window already closed above it
SHORT  likewise below the range low
       (with ``both_directions`` each direction can trigger once per session;
       otherwise only the session's first breakout counts)
window = candles opening in [range_end, entry_end)

stop   = clamp(ATR * stop_atr_mult, min_stop_pips, max_stop_pips)
target = stop * target_r

Sessions whose range is narrower than ``min_range_pips`` or wider than
``max_range_pips`` are skipped, as are setups while ATR exceeds ``max_atr_pips``.
"""

from __future__ import annotations

from datetime import datetime, time

import numpy as np

from trading.instruments.spec import InstrumentSpec
from trading.interfaces.types import Side, TriggerType
from trading.market_data.models import TIMEFRAME_MINUTES, Candle, timeframe_delta
from trading.strategies.base import DailyStrategy, SignalEvaluation, StrategySignal
from trading.strategies.daily_trading.config import (
    BreakoutSession,
    SessionBreakoutParams,
    TrendFollowingParams,
)
from trading.strategies.indicators import atr

VERSION = "1.0.0"


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


class SessionBreakout(DailyStrategy):
    name = "session_breakout"
    version = VERSION

    def __init__(
        self, params: TrendFollowingParams, breakout: SessionBreakoutParams, timeframe: str, bot_id: str = ""
    ) -> None:
        self.p = params
        self.b = breakout
        self.timeframe = timeframe
        self.bot_id = bot_id

    def required_bars(self) -> int:
        tf_min = TIMEFRAME_MINUTES[self.timeframe]
        longest = max(_minutes(s.entry_end) - _minutes(s.range_start) for s in self.b.sessions)
        return max(longest // tf_min, self.p.atr_period + 1) + 1

    def session_at(self, candle_open: datetime) -> BreakoutSession | None:
        """The session whose entry window contains a candle opening at ``candle_open``."""
        clock = candle_open.time()
        return next((s for s in self.b.sessions if s.range_end <= clock < s.entry_end), None)

    def evaluate(
        self,
        symbol: str,
        spec: InstrumentSpec,
        candles: list[Candle],
        now: datetime,
        htf_candles: list[Candle] | None = None,
    ) -> SignalEvaluation:
        tf = timeframe_delta(self.timeframe)
        closed = [c for c in candles if c.time + tf <= now]  # never use an unfinished candle
        if len(closed) < self.p.atr_period + 2:
            return SignalEvaluation(None, f"insufficient history ({len(closed)} bars)")
        last = closed[-1]
        s = self.session_at(last.time)
        if s is None:
            windows = ", ".join(f"{x.name} {x.range_end:%H:%M}-{x.entry_end:%H:%M}" for x in self.b.sessions)
            return SignalEvaluation(None, f"outside breakout windows ({windows} UTC)", {"close": last.close})
        today = [c for c in closed if c.time.date() == last.time.date()]
        rng = [c for c in today if s.range_start <= c.time.time() < s.range_end]
        expected = (_minutes(s.range_end) - _minutes(s.range_start)) / TIMEFRAME_MINUTES[self.timeframe]
        if len(rng) < self.b.min_range_coverage * expected:
            return SignalEvaluation(
                None, f"{s.name} range incomplete ({len(rng)}/{expected:.0f} bars)", {"close": last.close}
            )
        hi, lo = max(c.high for c in rng), min(c.low for c in rng)
        width = spec.price_to_pips(hi - lo)
        cl = np.array([c.close for c in closed])
        a = atr(np.array([c.high for c in closed]), np.array([c.low for c in closed]), cl, self.p.atr_period)[
            -1
        ]
        ind = {
            "close": float(last.close),
            "session": s.name,
            "range_high": float(hi),
            "range_low": float(lo),
            "range_pips": round(width, 1),
            "atr": float(a),
            "candle_time": last.time.isoformat(),
        }
        if not self.b.min_range_pips <= width <= self.b.max_range_pips:
            return SignalEvaluation(
                None,
                f"{s.name} range {width:.0f} pips outside {self.b.min_range_pips:.0f}-{self.b.max_range_pips:.0f}",
                ind,
            )
        earlier = [c for c in today if s.range_end <= c.time.time() and c.time < last.time]
        up_before = any(c.close > hi for c in earlier)
        down_before = any(c.close < lo for c in earlier)
        if not self.b.both_directions and (up_before or down_before):
            return SignalEvaluation(None, f"{s.name} breakout already taken", ind)
        side: Side | None = None
        if last.close > hi and not up_before:
            side = Side.BUY
        elif last.close < lo and not down_before:
            side = Side.SELL
        if side is None:
            return SignalEvaluation(None, f"no {s.name} breakout (range {lo:g}-{hi:g})", ind)
        if np.isnan(a):
            return SignalEvaluation(None, "indicators not ready", ind)
        atr_pips = spec.price_to_pips(float(a))
        if self.p.max_atr_pips and atr_pips > self.p.max_atr_pips:
            return SignalEvaluation(
                None,
                f"{side.value} breakout skipped: too volatile (typical move {atr_pips:.0f} pips > {self.p.max_atr_pips:.0f})",
                ind,
            )
        stop = min(
            max(float(a) * self.p.stop_atr_mult, spec.pips_to_price(self.p.min_stop_pips)),
            spec.pips_to_price(self.p.max_stop_pips),
        )
        sig = StrategySignal(
            symbol=symbol,
            trigger=TriggerType.DAILY_SIGNAL,
            side=side,
            stop_distance=stop,
            target_distance=stop * self.b.target_r,
            candle_time=last.time,
            dedupe_key=f"daily:{self.bot_id}:{symbol}:{last.time.date().isoformat()}:{s.name}:{side.value}",
            details=ind,
        )
        return SignalEvaluation(sig, f"{side.value} {s.name} breakout", ind)
