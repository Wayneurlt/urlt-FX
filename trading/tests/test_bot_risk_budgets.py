"""Each bot can have its own open-risk budget so one bot cannot use up the other's room."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from trading.instruments.conversion import RateBook
from trading.interfaces.types import BotKind, Environment, Side
from trading.risk.config import RiskConfig, risk_increases
from trading.risk.engine import OpenRiskItem, RiskEngine, TradeProposal
from trading.risk.sizing import LegPlan
from trading.tests.test_units import EURUSD, T0, _pf, _proposal, q

RATES = RateBook({"EURUSD": 1.1})


def cfg(news=3.0, daily=2.0, total=5.0):
    return RiskConfig.model_validate(
        {
            "global": {
                "max_total_open_risk_pct": total,
                "max_currency_risk_pct": 5.0,
                "max_concurrent_cycles": 6,
            },
            "news_volatility": {"max_open_risk_pct": news, "max_concurrent_cycles": 5},
            "daily_trading": {"max_open_risk_pct": daily, "max_trade_risk_pct": 1.0},
        }
    )


def daily_proposal():
    quote = q("EURUSD", 1.10000, 1.10010)
    return TradeProposal(
        "daily",
        BotKind.DAILY_TRADING,
        Environment.SIMULATION,
        "EURUSD",
        [LegPlan(Side.BUY, quote.ask, round(quote.ask - 0.0020, 5))],
        quote,
        T0,
    )


NEWS_FULL = [OpenRiskItem("nv", BotKind.NEWS_VOLATILITY, "c1", "GBPUSD", "GBP", "USD", 290.0)]


def test_news_bot_stops_at_its_own_budget_and_leaves_room_for_the_daily_bot():
    eng = RiskEngine(cfg())
    news = eng.evaluate(_proposal(), _pf(open_items=NEWS_FULL), EURUSD, RATES)
    failed = {c.name for c in news.checks if not c.passed}
    assert "bot_open_risk" in failed and "total_open_risk" not in failed  # 290 + ~40 > 300 own budget
    daily = eng.evaluate(daily_proposal(), _pf(open_items=NEWS_FULL), EURUSD, RATES)
    assert daily.approved, daily.reasons  # the 200 reserved for the Daily bot is untouched


def test_daily_bot_is_limited_by_its_own_budget_too():
    mine = [OpenRiskItem("daily", BotKind.DAILY_TRADING, "t1", "GBPUSD", "GBP", "USD", 195.0)]
    d = RiskEngine(cfg()).evaluate(daily_proposal(), _pf(open_items=mine), EURUSD, RATES)
    assert "bot_open_risk" in " ".join(d.reasons)


def test_without_own_budgets_the_bots_share_the_total_as_before():
    d = RiskEngine(cfg(news=None, daily=None)).evaluate(
        daily_proposal(), _pf(open_items=NEWS_FULL), EURUSD, RATES
    )
    assert "bot_open_risk" not in {c.name for c in d.checks}


def test_budgets_must_fit_inside_the_total_cap_and_raising_one_is_a_risk_increase():
    with pytest.raises(ValidationError, match="must add up to no more than"):
        cfg(news=3.5, daily=2.0)
    assert "daily_trading.max_open_risk_pct" in risk_increases(cfg(daily=1.0), cfg(daily=2.0))
    assert "news_volatility.max_open_risk_pct" in risk_increases(
        cfg(), cfg(news=None)
    )  # removing = loosening
    assert "news_volatility.max_open_risk_pct" not in risk_increases(
        cfg(news=None), cfg()
    )  # adding = tightening
