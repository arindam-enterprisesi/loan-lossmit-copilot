"""The staff chat. A conversation belongs to the person who started it."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import a2ui, a2ui_compose, chat
from app.api.deps import get_current_user, require_permission
from app.api.errors import ApiError
from app.db.enums import ChatRole, Permission
from app.db.models import ChatConversation, ChatMessage, ChatToolCall
from app.db.session import get_session
from app.llm.routing import routing_choice
from app.services.security import CurrentUser

router = APIRouter(
    prefix="/chat",
    tags=["chat"],
    dependencies=[Depends(require_permission(Permission.STAFF))],
)
Session = Annotated[AsyncSession, Depends(get_session)]
User = Annotated[CurrentUser, Depends(get_current_user)]

REMEMBERED = 6


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    conversation_id: uuid.UUID | None = None
    use_model_routing: bool | None = None  # unset: the server's setting


class Pin(BaseModel):
    pinned: bool


async def _mine(
    session: AsyncSession, user: CurrentUser, conversation_id: uuid.UUID
) -> ChatConversation:
    row = await session.get(ChatConversation, conversation_id)
    if row is None or row.user_id != uuid.UUID(user.id):
        raise ApiError(404, "not_found", "Conversation not found")
    return row


async def _messages(session: AsyncSession, conversation_id: uuid.UUID) -> list[ChatMessage]:
    rows = await session.scalars(
        sa.select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id)
        .order_by(ChatMessage.created_at)
    )
    return list(rows)


def _view(message: ChatMessage, surfaces: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "role": message.role.value,
        "content": message.content,
        "citations": message.citations,
        # A2UI cards (app/agents/a2ui_compose.py): laid out by a model or by fixed templates, and
        # always from data that code made out of the look-ups behind the answer.
        "surfaces": surfaces or [],
        "at": message.created_at.isoformat(),
    }


def _cards(
    message: ChatMessage,
    calls: list[tuple[str, dict[str, Any], dict[str, Any]]],
    ids: dict[str, str],
) -> list[dict[str, Any]]:
    """The cards of a message: as they were stored, or, for a message from before they were
    stored, rebuilt from its stored look-ups with the fixed templates."""
    if message.role != ChatRole.ASSISTANT or message.content in (chat.OFF, chat.FAILED):
        return []
    if message.surfaces is not None:
        return message.surfaces
    return a2ui.build(calls, ids=ids, citations=message.citations, prefix=str(message.id))


@router.post("/messages", operation_id="askChat")
async def ask(body: Question, user: User, session: Session) -> dict[str, Any]:
    question = body.question.strip()
    if body.conversation_id is None:
        conversation = ChatConversation(user_id=uuid.UUID(user.id), title=question[:200])
        session.add(conversation)
        await session.flush()
    else:
        conversation = await _mine(session, user, body.conversation_id)
    before = await _messages(session, conversation.id)
    earlier = "\n".join(f"{m.role.value}: {m.content}" for m in before[-REMEMBERED:])
    session.add(
        ChatMessage(
            conversation_id=conversation.id, role=ChatRole.USER, content=question, citations=[]
        )
    )
    await session.flush()
    with routing_choice(body.use_model_routing):
        answer = await chat.ask(session, question, earlier)
    shown = answer.text not in (chat.OFF, chat.FAILED) and bool(answer.calls)
    surfaces = (
        await a2ui_compose.compose(
            question=question,
            answer=answer.text,
            calls=answer.calls,
            ids=await chat.case_ids(session),
            citations=answer.citations,
            prefix=str(uuid.uuid4()),
        )
        if shown
        else []
    )
    reply = ChatMessage(
        conversation_id=conversation.id,
        role=ChatRole.ASSISTANT,
        content=answer.text,
        citations=answer.citations,
        surfaces=surfaces,
    )
    session.add(reply)
    await session.flush()
    for tool, arguments, result in answer.calls:
        session.add(
            ChatToolCall(message_id=reply.id, tool=tool, arguments=arguments, result=result)
        )
    await session.commit()
    await session.refresh(reply)
    return {
        "conversation_id": str(conversation.id),
        "answer": _view(reply, surfaces),
        "looked_up": [tool for tool, _, _ in answer.calls],
    }


@router.get("/conversations", operation_id="listChatConversations")
async def conversations(user: User, session: Session) -> dict[str, Any]:
    rows = await session.scalars(
        sa.select(ChatConversation)
        .where(ChatConversation.user_id == uuid.UUID(user.id))
        # Pinned ones first, so an old pinned conversation is never cut off by the limit.
        .order_by(
            ChatConversation.pinned_at.desc().nulls_last(), ChatConversation.created_at.desc()
        )
        .limit(30)
    )
    return {"items": [_summary(c) for c in rows]}


def _summary(row: ChatConversation) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "title": row.title,
        "at": row.created_at.isoformat(),
        "pinned": row.pinned_at is not None,
    }


@router.patch("/conversations/{conversation_id}", operation_id="pinChatConversation")
async def pin(
    conversation_id: uuid.UUID, body: Pin, user: User, session: Session
) -> dict[str, Any]:
    row = await _mine(session, user, conversation_id)
    row.pinned_at = datetime.now(UTC) if body.pinned else None
    await session.commit()
    return _summary(row)


@router.delete("/conversations/{conversation_id}", operation_id="deleteChatConversation")
async def delete(conversation_id: uuid.UUID, user: User, session: Session) -> dict[str, Any]:
    """Removes the conversation for good; its messages and look-ups go with it (cascade)."""
    row = await _mine(session, user, conversation_id)
    await session.delete(row)
    await session.commit()
    return {"id": str(conversation_id)}


@router.get("/conversations/{conversation_id}", operation_id="getChatConversation")
async def conversation(conversation_id: uuid.UUID, user: User, session: Session) -> dict[str, Any]:
    row = await _mine(session, user, conversation_id)
    messages = await _messages(session, row.id)
    stored = await session.scalars(
        sa.select(ChatToolCall)
        .where(ChatToolCall.message_id.in_([m.id for m in messages]))
        .order_by(ChatToolCall.created_at)
    )
    calls: dict[uuid.UUID, list[tuple[str, dict[str, Any], dict[str, Any]]]] = {}
    for call in stored:
        calls.setdefault(call.message_id, []).append((call.tool, call.arguments, call.result))
    ids = await chat.case_ids(session) if calls else {}
    return {
        "id": str(row.id),
        "title": row.title,
        "messages": [_view(m, _cards(m, calls.get(m.id, []), ids)) for m in messages],
    }
