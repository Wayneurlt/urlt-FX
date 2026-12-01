from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app.core.security import verify_password
from app.db.base import session_scope, utcnow
from app.models import ChatConversation, ChatMessage, IntegrationConfig, User
from app.services import assistant_service, assistant_tools
from app.services.assistant_tools import TOOLS, ToolContext, ToolDef, clip, redact, run_tool, validate_args
from tests.conftest import VIEWER, Api


# --- fakes ---------------------------------------------------------------------------------
def _connect(api: Api, key: str, model: str | None = None) -> None:
    r = api.put(
        f"/integrations/{key}",
        json={
            "enabled": True,
            "settings": {"model": model} if model else {},
            "secrets": {"api_key": "sk-test-key"},
        },
    )
    assert r.status_code == 200, r.text
    with session_scope() as s:
        s.get(IntegrationConfig, key).status = "connected"  # what a successful Test would record


def tool_use(name: str, args: dict | None = None, id_: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id_ or f"tu_{name}", name=name, input=args or {})


def text(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


def resp(stop: str, *blocks: SimpleNamespace, model: str = "claude-opus-5-5") -> SimpleNamespace:
    return SimpleNamespace(stop_reason=stop, model=model, content=list(blocks))


class FakeAnthropic:
    """Stands in for anthropic.Anthropic: replays scripted responses and records every request."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def with_options(self, **_: Any) -> FakeAnthropic:
        return self

    def _create(self, **kwargs: Any) -> Any:
        # snapshot: the service mutates its message list after the call
        self.calls.append({**kwargs, "messages": [dict(m) for m in kwargs["messages"]]})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step(kwargs) if callable(step) else step


@pytest.fixture()
def anthropic_api(api: Api, monkeypatch) -> tuple[Api, list[FakeAnthropic]]:
    _connect(api, "anthropic")
    holder: list[FakeAnthropic] = []
    monkeypatch.setattr(assistant_service, "anthropic_client", lambda s: holder[0])
    return api, holder


def ask(api: Api, content: str, conversation_id: str | None = None) -> dict:
    r = api.post("/assistant/messages", json={"conversation_id": conversation_id, "content": content})
    assert r.status_code == 200, r.text
    out = r.json()
    # TestClient runs the background reply before returning; read the settled conversation back
    d = api.get(f"/assistant/conversations/{out['conversation']['id']}").json()
    return {"conversation": d["conversation"], "messages": d["messages"], "reply": d["messages"][-1]}


# --- configuration -------------------------------------------------------------------------
def test_assistant_not_configured(api):
    r = api.post("/assistant/messages", json={"content": "hello"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ai_not_configured"
    cfg = api.get("/assistant/config").json()
    assert cfg["ready"] is False and cfg["provider_setting"] == "auto" and cfg["can_configure"] is True
    with session_scope() as s:  # nothing was stored for an unanswerable question
        assert s.scalars(select(ChatMessage)).first() is None


def test_config_admin_only_and_explicit_provider(api, client):
    viewer = Api(client)
    viewer.login(VIEWER)
    assert viewer.put("/assistant/config", json={"provider": "openai"}).status_code == 403
    assert viewer.get("/assistant/config").json()["can_configure"] is False
    api.login()  # the TestClient shares one cookie jar; switch back to the admin session
    assert api.put("/assistant/config", json={"provider": "nonsense"}).status_code == 422

    _connect(api, "anthropic")
    r = api.put("/assistant/config", json={"provider": "openai"})
    assert r.status_code == 200
    cfg = r.json()
    assert cfg["provider_setting"] == "openai" and cfg["ready"] is False  # OpenAI not connected
    r = api.post("/assistant/messages", json={"content": "hi"})
    assert r.status_code == 409 and "OpenAI" in r.json()["error"]["message"]

    cfg = api.put("/assistant/config", json={"provider": "auto"}).json()
    assert cfg["ready"] is True and cfg["active_provider"] == "anthropic"
    assert cfg["model"] == "claude-opus-5-5"


def test_message_validation(anthropic_api):
    api, _ = anthropic_api
    assert api.post("/assistant/messages", json={"content": ""}).status_code == 422
    assert api.post("/assistant/messages", json={"content": "   "}).status_code == 400
    too_long = "x" * (assistant_service.MAX_MESSAGE_CHARS + 1)
    assert api.post("/assistant/messages", json={"content": too_long}).status_code == 422
    r = api.post("/assistant/messages", json={"conversation_id": "missing", "content": "hi"})
    assert r.status_code == 404


# --- Anthropic loop ------------------------------------------------------------------------
def test_anthropic_tool_loop(anthropic_api):
    api, holder = anthropic_api
    fake = FakeAnthropic(
        [
            resp(
                "tool_use",
                text("Checking."),
                tool_use("get_system_status"),
                tool_use("list_bots", id_="tu_2"),
            ),
            resp("end_turn", text("Everything is running in **simulation**.")),
        ]
    )
    holder.append(fake)
    out = ask(api, "What is going on?")
    reply = out["reply"]
    assert reply["status"] == "complete", reply
    assert reply["content"] == "Everything is running in **simulation**."
    assert reply["provider"] == "anthropic" and reply["model"] == "claude-opus-5-5"
    assert reply["tools_used"] == ["get_system_status", "list_bots"]
    assert out["conversation"]["title"] == "What is going on?"

    first, second = fake.calls
    assert first["tool_choice"] == {"type": "auto"} and first["model"] == "claude-opus-5-5"
    assert first["fallbacks"] == "default" and first["system"] == assistant_service.SYSTEM_PROMPT
    assert {t["name"] for t in first["tools"]} == {t.name for t in TOOLS}
    assert first["messages"][-1]["content"].endswith("What is going on?")
    # assistant turn echoed unchanged, then ALL tool results in one user message
    assert second["messages"][-2]["role"] == "assistant"
    results = second["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["tu_get_system_status", "tu_2"]
    assert all(r["is_error"] is False for r in results)
    status = json.loads(results[0]["content"])
    assert status["status"]["environment"] == "simulation"
    assert status["status"]["broker"]["account_id"] == "[redacted]"


def test_followup_sends_plain_text_history(anthropic_api):
    api, holder = anthropic_api
    fake = FakeAnthropic([resp("end_turn", text("First answer.")), resp("end_turn", text("Second answer."))])
    holder.append(fake)
    conv = ask(api, "First question")["conversation"]["id"]
    out = ask(api, "Second question", conv)
    assert [m["content"] for m in out["messages"]][-2:] == ["Second question", "Second answer."]
    hist = fake.calls[1]["messages"]
    assert [m["role"] for m in hist] == ["user", "assistant", "user"]
    assert hist[0]["content"].endswith("First question") and hist[1]["content"] == "First answer."
    assert hist[2]["content"].startswith("[Sent ") and hist[2]["content"].endswith("Second question")


def test_failed_reply_is_left_out_of_history(anthropic_api):
    api, holder = anthropic_api
    fake = FakeAnthropic([RuntimeError("boom"), resp("end_turn", text("ok"))])
    holder.append(fake)
    first = ask(api, "Q1")
    assert first["reply"]["status"] == "error" and first["reply"]["error"] == "internal_error"
    ask(api, "Q2", first["conversation"]["id"])
    hist = fake.calls[1]["messages"]
    assert [m["role"] for m in hist] == ["user", "user"]  # consecutive user turns are valid


def test_tool_rounds_are_capped(anthropic_api):
    api, holder = anthropic_api

    def step(kwargs: dict) -> SimpleNamespace:
        if kwargs["tool_choice"] == {"type": "none"}:
            return resp("end_turn", text("Here is what I found."))
        return resp("tool_use", tool_use("list_bots", id_=f"tu_{len(kwargs['messages'])}"))

    fake = FakeAnthropic([step] * (assistant_service.MAX_TOOL_ROUNDS + 1))
    holder.append(fake)
    reply = ask(api, "loop forever")["reply"]
    assert reply["status"] == "complete" and reply["content"] == "Here is what I found."
    assert len(fake.calls) == assistant_service.MAX_TOOL_ROUNDS + 1
    assert len(reply["tools_used"]) == assistant_service.MAX_TOOL_ROUNDS


def test_refusal_and_empty_and_truncated_replies(anthropic_api):
    api, holder = anthropic_api
    holder.append(
        FakeAnthropic(
            [
                resp("refusal"),
                resp("end_turn"),
                resp("max_tokens", text("Partial answer")),
            ]
        )
    )
    r1 = ask(api, "a")["reply"]
    assert r1["status"] == "error" and "declined" in r1["content"]
    r2 = ask(api, "b")["reply"]
    assert r2["status"] == "error" and "empty reply" in r2["content"]
    r3 = ask(api, "c")["reply"]
    assert (
        r3["status"] == "complete"
        and r3["content"].startswith("Partial answer")
        and "cut off" in r3["content"]
    )


def test_anthropic_sdk_errors_become_readable_replies(anthropic_api):
    import anthropic

    api, holder = anthropic_api
    holder.append(FakeAnthropic([anthropic.APIConnectionError(message="down", request=None)]))
    reply = ask(api, "hi")["reply"]
    assert reply["status"] == "error" and reply["error"] == "provider_error"
    assert "Could not reach the Anthropic API" in reply["content"]


def test_fallback_marker_drops_declined_blocks(anthropic_api):
    api, holder = anthropic_api
    declined = tool_use("get_risk_status", id_="tu_declined")
    fake = FakeAnthropic(
        [
            resp(
                "tool_use",
                SimpleNamespace(type="thinking", thinking=""),
                declined,
                SimpleNamespace(type="fallback"),
                tool_use("list_bots", id_="tu_ok"),
            ),
            resp("end_turn", text("done")),
        ]
    )
    holder.append(fake)
    reply = ask(api, "hi")["reply"]
    assert reply["tools_used"] == ["list_bots"]
    echoed = fake.calls[1]["messages"][-2]["content"]
    assert [b.type for b in echoed] == ["fallback", "tool_use"]
    assert [r["tool_use_id"] for r in fake.calls[1]["messages"][-1]["content"]] == ["tu_ok"]


# --- OpenAI loop ---------------------------------------------------------------------------
class FakeHttpResponse:
    def __init__(self, status: int, data: Any) -> None:
        self.status_code = status
        self._data = data

    def json(self) -> Any:
        return self._data


def test_openai_tool_loop(api, monkeypatch):
    _connect(api, "openai", model="gpt-test")
    calls: list[dict] = []
    script = [
        FakeHttpResponse(
            200,
            {
                "model": "gpt-test-2026",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "get_open_positions", "arguments": "{}"},
                                },
                                {
                                    "id": "call_2",
                                    "type": "function",
                                    "function": {"name": "list_bots", "arguments": "{not json"},
                                },
                            ],
                        },
                    }
                ],
            },
        ),
        FakeHttpResponse(
            200,
            {
                "model": "gpt-test-2026",
                "choices": [{"finish_reason": "stop", "message": {"content": "No open positions."}}],
            },
        ),
    ]

    def fake_post(url: str, headers: dict, json: dict, timeout: Any) -> FakeHttpResponse:
        assert url == assistant_service.OPENAI_URL and headers["Authorization"] == "Bearer sk-test-key"
        calls.append({**json, "messages": [dict(m) for m in json["messages"]]})
        return script.pop(0)

    monkeypatch.setattr(assistant_service.httpx, "post", fake_post)
    reply = ask(api, "Any open trades?")["reply"]
    assert reply["status"] == "complete" and reply["content"] == "No open positions."
    assert reply["provider"] == "openai" and reply["model"] == "gpt-test-2026"
    assert reply["tools_used"] == ["get_open_positions", "list_bots"]

    first, second = calls
    assert first["model"] == "gpt-test" and first["tool_choice"] == "auto"
    assert first["messages"][0] == {"role": "system", "content": assistant_service.SYSTEM_PROMPT}
    assert (
        first["tools"][0]["type"] == "function"
        and first["tools"][0]["function"]["parameters"]["type"] == "object"
    )
    tool_msgs = [m for m in second["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["call_1", "call_2"]
    assert json.loads(tool_msgs[0]["content"]) == []
    assert tool_msgs[1]["content"].startswith("Error: tool arguments were not valid JSON")


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"error": {"message": "bad key"}}, "rejected the API key"),
        (400, {"error": {"message": "Unsupported parameter: tools"}}, "Unsupported parameter: tools"),
        (200, {"unexpected": True}, "unexpected response"),
        (200, {"choices": [{"finish_reason": "content_filter", "message": {"content": None}}]}, "declined"),
    ],
)
def test_openai_errors_become_readable_replies(api, monkeypatch, status, body, expected):
    _connect(api, "openai", model="gpt-test")
    monkeypatch.setattr(assistant_service.httpx, "post", lambda *a, **k: FakeHttpResponse(status, body))
    reply = ask(api, "hi")["reply"]
    assert reply["status"] == "error" and expected in reply["content"]


def test_openai_retries_rate_limits(api, monkeypatch):
    _connect(api, "openai", model="gpt-test")
    monkeypatch.setattr(assistant_service.time, "sleep", lambda _: None)
    script = [
        FakeHttpResponse(429, {}),
        FakeHttpResponse(200, {"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]}),
    ]
    monkeypatch.setattr(assistant_service.httpx, "post", lambda *a, **k: script.pop(0))
    assert ask(api, "hi")["reply"]["content"] == "ok"


# --- conversations -------------------------------------------------------------------------
def test_conversations_are_private(anthropic_api, client):
    api, holder = anthropic_api
    holder.append(FakeAnthropic([resp("end_turn", text("hi"))]))
    conv = ask(api, "mine")["conversation"]["id"]
    viewer = Api(client)
    viewer.login(VIEWER)
    assert viewer.get(f"/assistant/conversations/{conv}").status_code == 404
    assert (
        viewer.c.delete(
            f"/api/v1/assistant/conversations/{conv}", headers={"X-CSRF-Token": viewer.csrf}
        ).status_code
        == 404
    )
    assert viewer.get("/assistant/conversations").json() == []
    r = viewer.post("/assistant/messages", json={"conversation_id": conv, "content": "sneaky"})
    assert r.status_code == 404
    api.login()
    assert [c["id"] for c in api.get("/assistant/conversations").json()] == [conv]


def test_delete_conversation(anthropic_api):
    api, holder = anthropic_api
    holder.append(FakeAnthropic([resp("end_turn", text("hi"))]))
    conv = ask(api, "q")["conversation"]["id"]
    r = api.c.delete(f"/api/v1/assistant/conversations/{conv}", headers={"X-CSRF-Token": api.csrf})
    assert r.status_code == 200
    assert api.get(f"/assistant/conversations/{conv}").status_code == 404
    with session_scope() as s:
        assert s.scalars(select(ChatMessage)).first() is None


def test_busy_conversation_and_stale_pending(anthropic_api):
    api, holder = anthropic_api
    holder.append(FakeAnthropic([resp("end_turn", text("hi"))]))
    conv = ask(api, "q")["conversation"]["id"]
    with session_scope() as s:
        s.add(ChatMessage(conversation_id=conv, role="assistant", status="pending", created_at=utcnow()))
    r = api.post("/assistant/messages", json={"conversation_id": conv, "content": "again"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "assistant_busy"

    with session_scope() as s:
        m = s.scalars(select(ChatMessage).where(ChatMessage.status == "pending")).one()
        m.created_at = utcnow() - assistant_service.PENDING_TIMEOUT - timedelta(seconds=5)
    msgs = api.get(f"/assistant/conversations/{conv}").json()["messages"]
    assert [m["error"] for m in msgs if m["status"] == "error"] == ["timeout"]
    assert not [m for m in msgs if m["status"] == "pending"]
    holder[0].script.append(resp("end_turn", text("unblocked")))
    assert ask(api, "again", conv)["reply"]["content"] == "unblocked"


def test_reply_for_deleted_conversation_is_ignored(anthropic_api):
    api, holder = anthropic_api
    holder.append(FakeAnthropic([]))
    with session_scope() as s:
        user = s.scalars(select(User).where(User.username == "admin")).one()
        conv = ChatConversation(user_id=user.id)
        s.add(conv)
        s.flush()
        reply = ChatMessage(conversation_id=conv.id, role="assistant", status="pending")
        s.add(reply)
        s.flush()
        reply_id = reply.id
        s.delete(reply)
        s.flush()
        s.delete(conv)
    assistant_service.generate_reply(reply_id)  # must not raise
    assistant_service.generate_reply("does-not-exist")


# --- tools ---------------------------------------------------------------------------------
def _ctx(s) -> ToolContext:
    from app.auth.deps import Principal

    user = s.scalars(select(User).where(User.username == "admin")).one()
    return ToolContext(s, Principal(user, None))  # type: ignore[arg-type]


def test_every_tool_runs_against_a_real_database(api):
    required_values = {"bot_id": "daily-trading", "cycle_id": "missing-cycle", "run_id": "missing-run"}
    with session_scope() as s:
        ctx = _ctx(s)
        for tool in TOOLS:
            args = {name: required_values[name] for name in tool.required}
            out, is_error = run_tool(ctx, tool.name, args)
            if tool.name in ("get_cycle_details", "get_backtest"):
                assert is_error and "not found" in out, (tool.name, out)
            else:
                assert not is_error, (tool.name, out)
                json.loads(out)
            assert len(out) <= assistant_tools.MAX_RESULT_CHARS


def test_tool_errors_never_raise(api, monkeypatch):
    with session_scope() as s:
        ctx = _ctx(s)
        out, is_error = run_tool(ctx, "no_such_tool", {})
        assert is_error and "unknown tool" in out
        monkeypatch.setattr(assistant_tools.TOOLS_BY_NAME["list_bots"], "handler", lambda c, a: 1 / 0)
        out, is_error = run_tool(ctx, "list_bots", {})
        assert is_error and "ZeroDivisionError" in out
        out, is_error = run_tool(ctx, "list_trading_cycles", {"limit": "ten"})
        assert is_error and "integer" in out


def test_validate_args():
    tool = ToolDef(
        "t",
        "",
        {
            "n": {"type": "integer", "minimum": 1, "maximum": 5},
            "b": {"type": "boolean"},
            "e": {"type": "string", "enum": ["x", "y"]},
            "id": {"type": "string"},
        },
        lambda c, a: None,
        required=["id"],
    )
    assert validate_args(tool, {"id": " a ", "n": 3.0, "b": False, "e": "x"}) == {
        "id": "a",
        "n": 3,
        "b": False,
        "e": "x",
    }
    for bad in (
        {},
        {"id": ""},
        {"id": "a", "extra": 1},
        {"id": "a", "n": 0},
        {"id": "a", "n": 2.5},
        {"id": "a", "n": True},
        {"id": "a", "b": "yes"},
        {"id": "a", "e": "z"},
        {"id": 5},
        {"id": "a" * 201},
    ):
        with pytest.raises(assistant_tools.ToolInputError):
            validate_args(tool, bad)
    with pytest.raises(assistant_tools.ToolInputError):
        validate_args(tool, ["not", "an", "object"])


def test_redact_and_clip():
    data = {"broker": {"account_id": "123", "Password": "x", "name": "mt5"}, "rows": [{"token": "t", "v": 1}]}
    assert redact(data) == {
        "broker": {"account_id": "[redacted]", "Password": "[redacted]", "name": "mt5"},
        "rows": [{"token": "[redacted]", "v": 1}],
    }
    big = {"items": [{"x": "y" * 100} for _ in range(500)], "total": 500}
    out = json.loads(clip(big, 2000))
    assert out["truncated"] is True and 0 < out["items_shown"] < 500 and len(clip(big, 2000)) <= 2000
    lst = [{"x": "y" * 100} for _ in range(500)]
    assert json.loads(clip(lst, 2000))["total"] == 500
    assert clip("z" * 5000, 1000).endswith("[truncated: result too large]")


# --- bootstrap admin -----------------------------------------------------------------------
def test_normal_accounts_keep_the_12_character_minimum():
    from app.core.security import hash_password

    with pytest.raises(ValueError):
        hash_password("Sup3r-secr@")  # 11 characters
    assert hash_password("Sup3r-secret@")


def test_bootstrap_with_too_short_password_does_not_crash(db, monkeypatch, caplog):
    from app.bootstrap import bootstrap
    from app.core import config

    monkeypatch.setenv("FX_BOOTSTRAP_ADMIN_USERNAME", "short@example.com")
    monkeypatch.setenv("FX_BOOTSTRAP_ADMIN_PASSWORD", "short")
    config.get_settings.cache_clear()
    try:
        bootstrap()  # must not raise: the API has to start even with a bad env value
        with session_scope() as s:
            assert s.scalars(select(User).where(User.username == "short@example.com")).first() is None
        assert "NOT created" in caplog.text
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()


def test_bootstrap_admin_created_even_when_other_users_exist(db, monkeypatch):
    from app.bootstrap import bootstrap
    from app.core import config

    monkeypatch.setenv("FX_BOOTSTRAP_ADMIN_USERNAME", "owner@example.com")
    # 11 characters: the bootstrap admin is exempt from the normal 12-character minimum
    monkeypatch.setenv("FX_BOOTSTRAP_ADMIN_PASSWORD", "Sup3r-secr@")
    config.get_settings.cache_clear()
    try:
        bootstrap()
        bootstrap()  # idempotent
        with session_scope() as s:
            rows = s.scalars(select(User).where(User.username == "owner@example.com")).all()
            assert len(rows) == 1 and rows[0].role == "admin"
            assert verify_password(rows[0].password_hash, "Sup3r-secr@")
            rows[0].password_hash = "changed-by-user"
        bootstrap()  # an existing account is never overwritten from the environment
        with session_scope() as s:
            u = s.scalars(select(User).where(User.username == "owner@example.com")).one()
            assert u.password_hash == "changed-by-user"
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()
