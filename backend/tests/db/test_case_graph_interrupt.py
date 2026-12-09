"""Two things the case graph relies on, proved with our own checkpoint saver (research R20).

Our saver had only ever carried a graph that runs to the end. The loss mitigation case graph pauses
for a person with LangGraph's ``interrupt``, resumes in a later job, and runs the report graph from
inside one of its own nodes. These tests use small stand-in graphs, so a failure here is about the
saver or about LangGraph and not about any stage.
"""

from __future__ import annotations

import uuid
from typing import Any, TypedDict

import pytest
import sqlalchemy as sa
from langgraph.checkpoint.base import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.agents.checkpoint import PgCheckpointSaver


class State(TypedDict):
    steps: list[str]
    answer: str


@pytest.fixture
async def run(conn: AsyncConnection, case_id: uuid.UUID) -> uuid.UUID:
    return await _new_run(conn, case_id)


async def _new_run(conn: AsyncConnection, case: uuid.UUID) -> uuid.UUID:
    result = await conn.execute(
        sa.text(
            "INSERT INTO analysis_runs (case_id, feature) VALUES (:c, 'underwriting') RETURNING id"
        ),
        {"c": case},
    )
    return result.scalar_one()


def thread(run: uuid.UUID) -> RunnableConfig:
    return {"configurable": {"thread_id": str(run)}}


def pausing_graph(saver: PgCheckpointSaver, ran: list[str]) -> Any:
    """before -> ask (pauses) -> after, noting every time a node body runs."""

    async def before(state: State) -> dict[str, Any]:
        ran.append("before")
        return {"steps": [*state["steps"], "before"]}

    async def ask(state: State) -> dict[str, Any]:
        ran.append("ask")
        answer = interrupt({"waiting_for": "confirmation"})
        return {"steps": [*state["steps"], "ask"], "answer": str(answer)}

    async def after(state: State) -> dict[str, Any]:
        ran.append("after")
        return {"steps": [*state["steps"], "after"]}

    graph = StateGraph(State)
    graph.add_node("before", before)
    graph.add_node("ask", ask)
    graph.add_node("after", after)
    graph.add_edge(START, "before")
    graph.add_edge("before", "ask")
    graph.add_edge("ask", "after")
    graph.add_edge("after", END)
    return graph.compile(checkpointer=saver)


async def test_a_pause_is_resumed_by_a_new_session_without_repeating_finished_steps(
    session_factory: async_sessionmaker[AsyncSession], run: uuid.UUID
) -> None:
    ran: list[str] = []
    async with session_factory() as first:
        graph = pausing_graph(PgCheckpointSaver(first, commit=True), ran)
        paused = await graph.ainvoke({"steps": [], "answer": ""}, thread(run), durability="sync")
    assert paused["__interrupt__"][0].value == {"waiting_for": "confirmation"}
    assert ran == ["before", "ask"]

    # A later job: nothing is shared with the first but the database.
    async with session_factory() as second:
        graph = pausing_graph(PgCheckpointSaver(second, commit=True), ran)
        state = await graph.aget_state(thread(run))
        assert state.next == ("ask",)
        done = await graph.ainvoke(Command(resume="confirmed"), thread(run), durability="sync")

    assert done["steps"] == ["before", "ask", "after"] and done["answer"] == "confirmed"
    # The paused node runs again from its start (how interrupt works); the one before it does not.
    assert ran == ["before", "ask", "ask", "after"]


async def test_a_node_may_pause_again_when_there_is_still_something_to_confirm(
    session_factory: async_sessionmaker[AsyncSession], run: uuid.UUID
) -> None:
    confirmed: list[bool] = [False]

    async def ask(state: State) -> dict[str, Any]:
        while not confirmed[0]:
            interrupt({"waiting_for": "confirmation"})
        return {"steps": [*state["steps"], "ask"]}

    def build(saver: PgCheckpointSaver) -> Any:
        graph = StateGraph(State)
        graph.add_node("ask", ask)
        graph.add_edge(START, "ask")
        graph.add_edge("ask", END)
        return graph.compile(checkpointer=saver)

    inputs: list[Any] = [{"steps": [], "answer": ""}, Command(resume=1), Command(resume=2)]
    results = []
    for number, graph_input in enumerate(inputs):
        confirmed[0] = number == 2
        async with session_factory() as session:
            graph = build(PgCheckpointSaver(session, commit=True))
            results.append(await graph.ainvoke(graph_input, thread(run), durability="sync"))

    assert "__interrupt__" in results[0] and "__interrupt__" in results[1]
    assert "__interrupt__" not in results[2] and results[2]["steps"] == ["ask"]


async def test_a_graph_run_inside_a_node_keeps_its_own_thread(
    session_factory: async_sessionmaker[AsyncSession],
    conn: AsyncConnection,
    case_id: uuid.UUID,
    run: uuid.UUID,
) -> None:
    inner_run = await _new_run(conn, case_id)

    async with session_factory() as session:

        async def work(state: State) -> dict[str, Any]:
            return {"steps": [*state["steps"], "inner"]}

        inner = StateGraph(State)
        inner.add_node("work", work)
        inner.add_edge(START, "work")
        inner.add_edge("work", END)

        async def report(state: State) -> dict[str, Any]:
            compiled = inner.compile(checkpointer=PgCheckpointSaver(session, commit=True))
            result = await run_inner(compiled, {"steps": [], "answer": ""}, thread(inner_run))
            return {"steps": [*state["steps"], *result["steps"]]}

        outer = StateGraph(State)
        outer.add_node("report", report)
        outer.add_edge(START, "report")
        outer.add_edge("report", END)
        graph = outer.compile(checkpointer=PgCheckpointSaver(session, commit=True))
        done = await graph.ainvoke(
            {"steps": ["start"], "answer": ""}, thread(run), durability="sync"
        )

    assert done["steps"] == ["start", "inner"]
    rows = (
        await conn.execute(
            sa.text("SELECT DISTINCT run_id, checkpoint_ns FROM agent_checkpoints ORDER BY 1")
        )
    ).all()
    assert sorted((r.run_id, r.checkpoint_ns) for r in rows) == sorted([(run, ""), (inner_run, "")])


async def run_inner(graph: Any, graph_input: Any, config: RunnableConfig) -> Any:
    return await graph.ainvoke(graph_input, config, durability="sync")
