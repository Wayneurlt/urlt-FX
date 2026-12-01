from __future__ import annotations

from datetime import time

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from trading.market_data.models import TIMEFRAME_MINUTES


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class TrendFollowingParams(_M):
    ema_fast: int = Field(50, ge=2, le=500, description="Fast EMA period (trend filter).")
    ema_slow: int = Field(200, ge=3, le=1000, description="Slow EMA period (trend filter).")
    rsi_period: int = Field(14, ge=2, le=100, description="RSI period (momentum confirmation).")
    rsi_threshold: float = Field(
        50.0, ge=1, le=99, description="Long: RSI crosses above this. Short: crosses below 100 - this."
    )
    atr_period: int = Field(14, ge=2, le=200)
    stop_atr_mult: float = Field(1.5, gt=0, le=20, description="Initial stop = ATR x this.")
    target_atr_mult: float = Field(2.0, gt=0, le=50, description="Take-profit = ATR x this.")
    min_stop_pips: float = Field(8.0, gt=0, le=500)
    max_stop_pips: float = Field(50.0, gt=0, le=1000)
    max_atr_pips: float | None = Field(
        None,
        gt=0,
        le=5000,
        description="Skip setups while the typical move (ATR) is above this: the affordable stop "
        "would sit inside normal noise. Null = off.",
    )
    htf_timeframe: str | None = Field(
        None, description="Higher-timeframe trend filter (e.g. H4): only trade in its direction. Null = off."
    )
    htf_ema_fast: int = Field(20, ge=2, le=500, description="Higher-timeframe fast EMA.")
    htf_ema_slow: int = Field(50, ge=3, le=1000, description="Higher-timeframe slow EMA.")

    @model_validator(mode="after")
    def _check(self) -> TrendFollowingParams:
        if self.ema_fast >= self.ema_slow:
            raise ValueError("ema_fast must be smaller than ema_slow")
        if self.htf_timeframe is not None and self.htf_timeframe not in TIMEFRAME_MINUTES:
            raise ValueError(f"unsupported htf_timeframe {self.htf_timeframe}")
        if self.htf_ema_fast >= self.htf_ema_slow:
            raise ValueError("htf_ema_fast must be smaller than htf_ema_slow")
        if self.min_stop_pips > self.max_stop_pips:
            raise ValueError("min_stop_pips must not exceed max_stop_pips")
        return self


class BreakoutSession(_M):
    """One trading session for the session-breakout strategy (all times UTC, same day)."""

    name: str = Field(..., min_length=1, max_length=20)
    range_start: time = Field(..., description="The range is built from candles opening at/after this time.")
    range_end: time = Field(..., description="...and before this time. Breakouts count from here on.")
    entry_end: time = Field(..., description="No new breakout entries for this session after this time.")

    @model_validator(mode="after")
    def _check(self) -> BreakoutSession:
        if not self.range_start < self.range_end < self.entry_end:
            raise ValueError(f"session {self.name}: need range_start < range_end < entry_end")
        return self


def _default_breakout_sessions() -> list[BreakoutSession]:
    return [
        BreakoutSession(name="london", range_start=time(0, 0), range_end=time(7, 0), entry_end=time(11, 0)),
        BreakoutSession(
            name="new_york", range_start=time(12, 0), range_end=time(13, 30), entry_end=time(15, 0)
        ),
    ]


class SessionBreakoutParams(_M):
    """Settings for ``strategy_name = "session_breakout"``.

    Stop size, ATR period and the volatility cap come from the strategy ``params``
    (``stop_atr_mult``, ``min/max_stop_pips``, ``atr_period``, ``max_atr_pips``).
    """

    sessions: list[BreakoutSession] = Field(default_factory=_default_breakout_sessions, min_length=1)
    both_directions: bool = Field(
        True, description="Allow one BUY and one SELL breakout per session (otherwise only the first)."
    )
    target_r: float = Field(1.5, gt=0, le=10, description="Take-profit = stop distance x this.")
    min_range_pips: float = Field(
        40.0, gt=0, le=100000, description="Skip sessions whose range is narrower (no real consolidation)."
    )
    max_range_pips: float = Field(
        700.0, gt=0, le=100000, description="Skip sessions whose range is wider (the move already happened)."
    )
    min_range_coverage: float = Field(
        0.6, gt=0, le=1, description="Share of the range window's candles that must be present."
    )

    @model_validator(mode="after")
    def _check(self) -> SessionBreakoutParams:
        names = [s.name for s in self.sessions]
        if len(set(names)) != len(names):
            raise ValueError("breakout session names must be unique")
        if self.min_range_pips > self.max_range_pips:
            raise ValueError("min_range_pips must not exceed max_range_pips")
        return self


class SessionConfig(_M):
    start: time = Field(time(7, 0), description="No entries before this time (UTC).")
    end: time = Field(time(16, 0), description="No entries after this time (UTC).")
    close_time: time | None = Field(
        time(20, 0), description="Close any open daily trade at this time (UTC). Null = never."
    )
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], description="0=Mon ... 6=Sun")

    @model_validator(mode="after")
    def _check(self) -> SessionConfig:
        if self.start >= self.end:
            raise ValueError("session start must be before end")
        if self.close_time is not None and self.close_time < self.end:
            raise ValueError("close_time must be at or after the entry cutoff")
        if not set(self.weekdays) <= set(range(7)):
            raise ValueError("weekdays must be 0..6")
        return self


class BreakEvenConfig(_M):
    enabled: bool = False
    trigger_r: float = Field(
        1.0, gt=0, le=10, description="Move stop to break-even after price moves this many R in favour."
    )
    offset_pips: float = Field(0.5, ge=0, le=50)


class DailyTrailingConfig(_M):
    enabled: bool = False
    distance_atr_mult: float = Field(
        1.0, gt=0, le=20, description="Trailing distance = entry ATR x this (fixed for the trade)."
    )
    activate_r: float = Field(
        1.0, ge=0, le=10, description="Start trailing after price moves this many R in favour."
    )


class DailyInstrumentOverride(_M):
    """Per-instrument strategy settings. Unset fields fall back to the bot-wide values.

    Lets one bot trade instruments with very different volatility, e.g. Gold on M5 with
    stops sized to fit a small account, alongside FX majors on M15.
    """

    timeframe: str | None = None
    stop_atr_mult: float | None = Field(None, gt=0, le=20)
    target_atr_mult: float | None = Field(None, gt=0, le=50)
    min_stop_pips: float | None = Field(None, gt=0, le=1000)
    max_stop_pips: float | None = Field(None, gt=0, le=1000)
    max_atr_pips: float | None = Field(None, gt=0, le=5000)
    htf_timeframe: str | None = None
    htf_ema_fast: int | None = Field(None, ge=2, le=500)
    htf_ema_slow: int | None = Field(None, ge=3, le=1000)

    @field_validator("timeframe")
    @classmethod
    def _tf(cls, v: str | None) -> str | None:
        if v is not None and v not in TIMEFRAME_MINUTES:
            raise ValueError(f"unsupported timeframe {v}")
        return v


class DailyTradingConfig(_M):
    instruments: list[str] = Field(default_factory=lambda: ["EURUSD", "GBPUSD"])
    strategy_name: str = Field("trend_following_baseline")
    timeframe: str = Field("M15")
    params: TrendFollowingParams = Field(default_factory=TrendFollowingParams)
    breakout: SessionBreakoutParams = Field(
        default_factory=SessionBreakoutParams, description="Used when strategy_name is session_breakout."
    )
    session: SessionConfig = Field(default_factory=SessionConfig)
    max_trades_per_day: int = Field(3, ge=1, le=50)
    cooldown_minutes: int = Field(
        30, ge=0, le=1440, description="Minimum time between entries on the same instrument."
    )
    max_holding_minutes: int = Field(480, ge=1, le=10080)
    break_even: BreakEvenConfig = Field(default_factory=BreakEvenConfig)
    trailing: DailyTrailingConfig = Field(default_factory=DailyTrailingConfig)
    est_slippage_points: float = Field(2.0, ge=0, le=100)
    overrides: dict[str, DailyInstrumentOverride] = Field(
        default_factory=dict, description="Per-instrument settings, keyed by symbol (e.g. XAUUSD)."
    )

    def settings_for(self, symbol: str) -> tuple[str, TrendFollowingParams]:
        """Timeframe and strategy params for one instrument (bot-wide values + its override)."""
        o = self.overrides.get(symbol)
        if o is None:
            return self.timeframe, self.params
        changes = o.model_dump(exclude_none=True, exclude={"timeframe"})
        params = TrendFollowingParams.model_validate({**self.params.model_dump(), **changes})
        return o.timeframe or self.timeframe, params

    @field_validator("timeframe")
    @classmethod
    def _tf(cls, v: str) -> str:
        if v not in TIMEFRAME_MINUTES:
            raise ValueError(f"unsupported timeframe {v}")
        return v

    @field_validator("instruments")
    @classmethod
    def _instr(cls, v: list[str]) -> list[str]:
        if not v or len(set(v)) != len(v):
            raise ValueError("instruments must be a non-empty list without duplicates")
        return v

    @model_validator(mode="after")
    def _check_overrides(self) -> DailyTradingConfig:
        unknown = sorted(set(self.overrides) - set(self.instruments))
        if unknown:
            raise ValueError(f"overrides for instruments not traded by this bot: {', '.join(unknown)}")
        for sym in self.overrides:
            self.settings_for(sym)  # merged params must be valid (e.g. min_stop <= max_stop)
        return self
