"""Chat assistant: ask questions about the platform; replies are generated in the background."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.deps import Principal, RateLimiter, current_principal, require_admin
from app.db.base import get_db
from app.services import assistant_service

router = APIRouter(tags=["assistant"])

assistant_limiter = RateLimiter(12, 60)


class ConfigIn(BaseModel):
    provider: str = Field(pattern="^(auto|anthropic|openai)$")


class MessageIn(BaseModel):
    conversation_id: str | None = Field(None, max_length=36)
    content: str = Field(min_length=1, max_length=assistant_service.MAX_MESSAGE_CHARS)


@router.get("/assistant/config")
def get_config(
    p: Principal = Depends(current_principal), s: Session = Depends(get_db, scope="function")
) -> dict:
    return assistant_service.config_out(s, p)


@router.put("/assistant/config")
def put_config(
    body: ConfigIn, p: Principal = Depends(require_admin), s: Session = Depends(get_db, scope="function")
) -> dict:
    assistant_service.set_provider_preference(s, body.provider, p.name)
    s.flush()
    return assistant_service.config_out(s, p)


@router.get("/assistant/conversations")
def conversations(
    p: Principal = Depends(current_principal), s: Session = Depends(get_db, scope="function")
) -> list[dict]:
    return assistant_service.list_conversations(s, p.user.id)


@router.get("/assistant/conversations/{conversation_id}")
def conversation(
    conversation_id: str,
    p: Principal = Depends(current_principal),
    s: Session = Depends(get_db, scope="function"),
) -> dict:
    return assistant_service.conversation_detail(s, conversation_id, p.user.id)


@router.delete("/assistant/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    p: Principal = Depends(current_principal),
    s: Session = Depends(get_db, scope="function"),
) -> dict:
    assistant_service.delete_conversation(s, conversation_id, p.user.id)
    return {"deleted": True}


@router.post("/assistant/messages")
def send_message(
    body: MessageIn,
    tasks: BackgroundTasks,
    p: Principal = Depends(current_principal),
    s: Session = Depends(get_db, scope="function"),
) -> dict:
    assistant_limiter.check(p.user.id)
    out = assistant_service.submit_message(s, body.conversation_id, body.content, p.user)
    tasks.add_task(assistant_service.generate_reply, out["messages"][-1]["id"])
    return out
