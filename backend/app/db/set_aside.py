"""A file that was set aside is left out of every ORM read of ``documents``.

Completeness, checks, calculations, reports and chat all read documents, so the rule lives here
once and not in each of them. The file is never deleted: a caller that must show it asks with
``execution_options(include_set_aside=True)``.
"""

from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from app.db.models.documents import Document

INCLUDE = "include_set_aside"


@event.listens_for(Session, "do_orm_execute")
def _leave_out_set_aside(state: ORMExecuteState) -> None:
    if state.is_select and not state.execution_options.get(INCLUDE, False):
        state.statement = state.statement.options(
            with_loader_criteria(Document, Document.set_aside_at.is_(None), include_aliases=True)
        )
