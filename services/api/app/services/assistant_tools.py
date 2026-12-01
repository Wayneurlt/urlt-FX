"""Read-only tools the chat assistant can call to look up live platform state.

Every tool reuses the same function that backs the matching dashboard endpoint, so the
assistant sees exactly what the UI shows. There are deliberately NO tools that start/stop
bots, place or close trades, or change settings: the assistant can only read.

Tool output passes through ``redact`` (credentials / account identifiers are removed) and
``clip`` (bounded size) before it is sent to an external AI provider.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.api.v1 import backtests as backtests_api
from app.api.v1 import bots as bots_api
from app.api.v1 import misc as misc_api
from app.api.v1 import risk as risk_api
from app.api.v1 import system as system_api
from app.api.v1 import trading as trading_api
from app.api.v1.common import PageParams
from app.auth.deps import Principal
from app.core.errors import APIError
from app.db.base import utcnow
from app.services import dashboard_service
from app.services.health_service import health_checks
from app.services.system_settings import current_environment

log = logging.getLogger("assistant.tools")

MAX_RESULT_CHARS = 14_000
REDACTED = "[redacted]"
_SENSITIVE_KEYS = {
    "account_id",
    "login",
    "password",
    "password_hash",
    "api_key",
    "secret",
    "secrets",
    "token",
    "bot_token",
    "csrf_token",
    "ciphertext",
}


@dataclass
class ToolContext:
    s: Session
    principal: Principal


@dataclass
class ToolDef:
    name: str
    description: str
    properties: dict[str, dict[str, Any]]
    handler: Callable[[ToolContext, dict[str, Any]], Any]
    required: list[str] = field(default_factory=list)

    @property
    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.properties,
            "required": self.required,
            "additionalProperties": False,
        }


class ToolInputError(ValueError):
    pass


# --- helpers -------------------------------------------------------------------------------
def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED if str(k).lower() in _SENSITIVE_KEYS else redact(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


def _dumps(value: Any) -> str:
    return json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))


def clip(value: Any, limit: int = MAX_RESULT_CHARS) -> str:
    """Serialize ``value`` to at most ``limit`` characters, dropping trailing list items first."""
    text = _dumps(value)
    if len(text) <= limit:
        return text
    if isinstance(value, dict) and isinstance(value.get("items"), list):
        items = list(value["items"])
        while items:
            items.pop()
            trimmed = {**value, "items": items, "truncated": True, "items_shown": len(items)}
            text = _dumps(trimmed)
            if len(text) <= limit:
                return text
    if isinstance(value, list):
        items = list(value)
        while items:
            items.pop()
            text = _dumps({"items": items, "truncated": True, "items_shown": len(items), "total": len(value)})
            if len(text) <= limit:
                return text
    return text[: limit - 40] + "...[truncated: result too large]"


def _page(limit: int) -> PageParams:
    return PageParams(page=1, page_size=limit)


def _limit(props: dict[str, Any], default: int, maximum: int) -> dict[str, Any]:
    return {
        **props,
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": maximum,
            "description": f"How many rows to return (default {default}, max {maximum}).",
        },
    }


def validate_args(tool: ToolDef, raw: Any) -> dict[str, Any]:
    """Check tool input against the (simple) schema. Raises ToolInputError with a model-readable message."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ToolInputError("tool input must be a JSON object")
    unknown = set(raw) - set(tool.properties)
    if unknown:
        raise ToolInputError(f"unknown argument(s): {', '.join(sorted(unknown))}")
    for name in tool.required:
        if raw.get(name) in (None, ""):
            raise ToolInputError(f"missing required argument: {name}")
    out: dict[str, Any] = {}
    for name, value in raw.items():
        if value is None:
            continue
        spec = tool.properties[name]
        kind = spec.get("type")
        if kind == "string":
            if not isinstance(value, str):
                raise ToolInputError(f"{name} must be a string")
            value = value.strip()
            if len(value) > 200:
                raise ToolInputError(f"{name} is too long")
            if "enum" in spec and value not in spec["enum"]:
                raise ToolInputError(f"{name} must be one of: {', '.join(spec['enum'])}")
        elif kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int | float) or int(value) != value:
                raise ToolInputError(f"{name} must be an integer")
            value = int(value)
            if value < spec.get("minimum", value) or value > spec.get("maximum", value):
                raise ToolInputError(
                    f"{name} must be between {spec.get('minimum')} and {spec.get('maximum')}"
                )
        elif kind == "boolean":
            if not isinstance(value, bool):
                raise ToolInputError(f"{name} must be true or false")
        out[name] = value
    return out


# --- handlers ------------------------------------------------------------------------------
def _system_status(c: ToolContext, a: dict[str, Any]) -> Any:
    return {"status": system_api.system_status(c.s), "health_checks": health_checks(c.s)}


def _dashboard(c: ToolContext, a: dict[str, Any]) -> Any:
    return dashboard_service.summary(c.s, current_environment(c.s))


def _bots(c: ToolContext, a: dict[str, Any]) -> Any:
    return bots_api.list_bots(c.principal, c.s)


def _bot_activity(c: ToolContext, a: dict[str, Any]) -> Any:
    return bots_api.evaluations(a["bot_id"], _page(a.get("limit", 10)), c.principal, c.s)


def _positions(c: ToolContext, a: dict[str, Any]) -> Any:
    return trading_api.positions(c.principal, c.s)


def _cycles(c: ToolContext, a: dict[str, Any]) -> Any:
    return trading_api.cycles(
        bot_id=a.get("bot_id"),
        state=None,
        active=a.get("active"),
        symbol=a.get("symbol"),
        environment=None,
        p=_page(a.get("limit", 10)),
        _=c.principal,
        s=c.s,
    )


def _cycle(c: ToolContext, a: dict[str, Any]) -> Any:
    d = trading_api.cycle_detail(a["cycle_id"], c.principal, c.s)
    d.pop("config_snapshot", None)  # full bot config; large and rarely relevant
    d["events"] = d.get("events", [])[-40:]
    return d


def _risk_status(c: ToolContext, a: dict[str, Any]) -> Any:
    return risk_api.status(c.principal, c.s)


def _risk_decisions(c: ToolContext, a: dict[str, Any]) -> Any:
    return risk_api.decisions(
        approved=a.get("approved"), bot_id=a.get("bot_id"), p=_page(a.get("limit", 10)), _=c.principal, s=c.s
    )


def _breakers(c: ToolContext, a: dict[str, Any]) -> Any:
    return risk_api.breakers(
        active=a.get("active_only", True), p=_page(a.get("limit", 20)), _=c.principal, s=c.s
    )


def _calendar(c: ToolContext, a: dict[str, Any]) -> Any:
    now = utcnow()
    start = now - timedelta(hours=a.get("hours_back", 0))
    end = now + timedelta(hours=a.get("hours_ahead", 48))
    events = misc_api.events(start=start, end=end, _=c.principal, s=c.s)
    return {"provider": misc_api.news_provider(c.principal, c.s), "events": events[:60]}


def _logs(c: ToolContext, a: dict[str, Any]) -> Any:
    return misc_api.logs(
        severity=a.get("min_severity"),
        category=a.get("category"),
        bot_id=a.get("bot_id"),
        cycle_id=a.get("cycle_id"),
        correlation_id=None,
        q=a.get("search"),
        p=_page(a.get("limit", 20)),
        _=c.principal,
        s=c.s,
    )


def _notifications(c: ToolContext, a: dict[str, Any]) -> Any:
    return misc_api.notifications(
        unread=a.get("unread_only") or None, p=_page(a.get("limit", 15)), pr=c.principal, s=c.s
    )


def _backtests(c: ToolContext, a: dict[str, Any]) -> Any:
    return backtests_api.list_runs(
        bot_kind=a.get("bot_kind"), p=_page(a.get("limit", 10)), _=c.principal, s=c.s
    )


def _backtest(c: ToolContext, a: dict[str, Any]) -> Any:
    return backtests_api.detail(a["run_id"], c.principal, c.s)


_BOT_ID = {"type": "string", "description": "Bot id, e.g. from list_bots (such as 'daily-trading')."}

TOOLS: list[ToolDef] = [
    ToolDef(
        "get_system_status",
        "Trading environment (simulation/paper/live), broker connection, market-data freshness, economic "
        "calendar status, worker heartbeat, active circuit-breaker count and component health checks. "
        "Start here for 'what is going on' or 'is everything working' questions.",
        {},
        _system_status,
    ),
    ToolDef(
        "get_dashboard_summary",
        "Account balance/equity and P&L today, this week, this month and since reset, plus win rate, "
        "profit factor and trade counts for the current environment.",
        {},
        _dashboard,
    ),
    ToolDef(
        "list_bots",
        "All trading bots with status (running/paused/stopped), enabled flag, instruments, timeframe, "
        "open positions, daily and lifetime P&L, last evaluation time and last error.",
        {},
        _bots,
    ),
    ToolDef(
        "get_bot_activity",
        "A bot's most recent strategy evaluations, newest first: whether each produced a signal, was "
        "blocked, or found no setup, with the reason. Use this to explain why a bot did or did not trade.",
        _limit({"bot_id": _BOT_ID}, 10, 50),
        _bot_activity,
        required=["bot_id"],
    ),
    ToolDef(
        "get_open_positions",
        "Every open position in the current environment: bot, symbol, side, volume, entry and current "
        "price, stop loss, take profit, floating P&L and whether trailing is active.",
        {},
        _positions,
    ),
    ToolDef(
        "list_trading_cycles",
        "Recent trading cycles (one cycle = one trade idea with its position legs), newest first, with "
        "state, outcome and realized P&L. Filter by bot, symbol, or active/closed.",
        _limit(
            {
                "bot_id": _BOT_ID,
                "symbol": {"type": "string", "description": "Instrument, e.g. EURUSD or XAUUSD."},
                "active": {"type": "boolean", "description": "true = only open cycles, false = only closed."},
            },
            10,
            50,
        ),
        _cycles,
    ),
    ToolDef(
        "get_cycle_details",
        "Full detail of one trading cycle: legs with fills, stops and exits, the signal, the risk "
        "decision, trailing/management state and its event log.",
        {"cycle_id": {"type": "string", "description": "Cycle id from list_trading_cycles or positions."}},
        _cycle,
        required=["cycle_id"],
    ),
    ToolDef(
        "get_risk_status",
        "Live risk picture: equity, daily loss used vs limit, drawdown, open risk and currency exposure, "
        "global halts, trades blocked today, and per-instrument spread vs limit.",
        {},
        _risk_status,
    ),
    ToolDef(
        "list_risk_decisions",
        "Recent risk-engine decisions on proposed trades (approved or rejected) with the checks and reasons.",
        _limit(
            {
                "approved": {
                    "type": "boolean",
                    "description": "Filter: true = approved only, false = rejected only.",
                },
                "bot_id": _BOT_ID,
            },
            10,
            50,
        ),
        _risk_decisions,
    ),
    ToolDef(
        "list_circuit_breakers",
        "Circuit breakers (automatic trading halts) with type, scope, reason and recovery instructions.",
        _limit(
            {
                "active_only": {
                    "type": "boolean",
                    "description": "Only currently active breakers (default true).",
                }
            },
            20,
            50,
        ),
        _breakers,
    ),
    ToolDef(
        "get_economic_calendar",
        "Economic news events in a window around now (impact, currency, time) and the calendar provider status.",
        {
            "hours_ahead": {"type": "integer", "minimum": 0, "maximum": 336, "description": "Default 48."},
            "hours_back": {"type": "integer", "minimum": 0, "maximum": 168, "description": "Default 0."},
        },
        _calendar,
    ),
    ToolDef(
        "list_recent_logs",
        "The audit/activity log, newest first: bot actions, orders, risk events, errors, sign-ins.",
        _limit(
            {
                "min_severity": {"type": "string", "enum": ["debug", "info", "warning", "error", "critical"]},
                "category": {
                    "type": "string",
                    "description": "e.g. trading, risk, strategy_evaluation, auth.",
                },
                "bot_id": _BOT_ID,
                "cycle_id": {"type": "string"},
                "search": {"type": "string", "description": "Text to search for in log messages."},
            },
            20,
            50,
        ),
        _logs,
    ),
    ToolDef(
        "list_notifications",
        "Recent notifications shown to the trader (alerts, fills, breaker trips).",
        _limit({"unread_only": {"type": "boolean"}}, 15, 50),
        _notifications,
    ),
    ToolDef(
        "list_backtests",
        "Recent backtest runs with status and headline metrics.",
        _limit(
            {"bot_kind": {"type": "string", "enum": ["news_volatility", "daily_trading"]}},
            10,
            30,
        ),
        _backtests,
    ),
    ToolDef(
        "get_backtest",
        "Full results of one backtest run: configuration, metrics, warnings and counters.",
        {"run_id": {"type": "string", "description": "Backtest id from list_backtests."}},
        _backtest,
        required=["run_id"],
    ),
]

TOOLS_BY_NAME: dict[str, ToolDef] = {t.name: t for t in TOOLS}


def run_tool(ctx: ToolContext, name: str, raw_args: Any) -> tuple[str, bool]:
    """Execute a tool. Returns (result_text, is_error). Never raises."""
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        return f"Error: unknown tool {name!r}. Available: {', '.join(TOOLS_BY_NAME)}", True
    try:
        args = validate_args(tool, raw_args)
        result = tool.handler(ctx, args)
        return clip(redact(result)), False
    except ToolInputError as exc:
        return f"Error: invalid input for {name}: {exc}", True
    except APIError as exc:
        ctx.s.rollback()
        return f"Error: {exc.message}", True
    except Exception as exc:  # noqa: BLE001 - a broken tool must not break the conversation
        ctx.s.rollback()
        log.exception("assistant tool %s failed", name)
        return f"Error: {name} failed ({type(exc).__name__}); the data could not be loaded.", True
