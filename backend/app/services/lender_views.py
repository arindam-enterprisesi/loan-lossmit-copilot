"""Writes the relational form of a lender view's calculation list.

``lender_views.calculation_ids`` (an array) is still what readers use; every writer also calls
``link_calculations`` so the ``lender_view_calculations`` rows carry the same ids in the same
order, with real foreign keys.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import LenderView, LenderViewCalculation


async def link_calculations(session: AsyncSession, view: LenderView) -> None:
    """Add a row per calculation id of ``view`` (call after the view and its calculations exist)."""
    await session.flush()
    for position, calculation_id in enumerate(dict.fromkeys(view.calculation_ids)):
        session.add(
            LenderViewCalculation(
                lender_view_id=view.id, calculation_id=calculation_id, position=position
            )
        )
