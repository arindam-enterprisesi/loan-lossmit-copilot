"""The staff chat: conversations, messages and what was looked up for each answer."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import ChatRole
from app.db.models._common import TIMESTAMPTZ, created_at_column, enum_type, uuid_pk


class ChatConversation(Base):
    __tablename__ = "chat_conversations"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(sa.String(200))
    created_at: Mapped[datetime] = created_at_column()
    pinned_at: Mapped[datetime | None] = mapped_column(TIMESTAMPTZ, nullable=True)


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[ChatRole] = mapped_column(enum_type(ChatRole, "role"))
    content: Mapped[str] = mapped_column(sa.Text)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # The A2UI cards shown under an answer, as they were shown (app/agents/a2ui_compose.py). A model
    # lays them out, so they are kept: None on an older message, whose cards are rebuilt from its
    # look-ups.
    surfaces: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPTZ, server_default=sa.func.clock_timestamp(), nullable=False
    )


class ChatToolCall(Base):
    __tablename__ = "chat_tool_calls"

    id: Mapped[uuid.UUID] = uuid_pk()
    message_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("chat_messages.id", ondelete="CASCADE"), index=True
    )
    tool: Mapped[str] = mapped_column(sa.String(64))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at_column()
