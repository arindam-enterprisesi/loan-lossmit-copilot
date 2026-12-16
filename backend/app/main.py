"""FastAPI entry point. Feature routers mount under /api/v1 (the contract's server URL)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_error_handlers
from app.api.routers import (
    asset_liability,
    audit,
    auth,
    borrower,
    cases,
    chat,
    completeness,
    compliance_clock,
    credit_analysis,
    documents,
    drafts,
    guidelines,
    hardship,
    income,
    intake,
    jobs,
    lending,
    lm_pipeline,
    lm_recommendation,
    policy_lab,
    underwriting,
)
from app.db.tenant import log_rls_status
from app.llm.tracing import configure_tracing
from app.rag import meaning
from app.services.graph.attach import enable_graph_links
from app.services.queue import close_queue
from app.services.sap_sync.connection import log_startup_check
from app.settings import get_settings

API_PREFIX = "/api/v1"
CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Authorization", "Content-Type"]


def install_cors(app: FastAPI, origins: list[str]) -> None:
    """Let a browser app on one of ``origins`` call the API.

    The login token is sent in the ``Authorization`` header, so cookies and credentials stay off.
    With no origins nothing is installed and browsers on other origins stay blocked.
    """
    if not origins:
        return
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        allow_credentials=False,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_tracing()  # LangSmith, when LANGSMITH_TRACING is on; before any model call
    await log_startup_check()  # one console line: is the SAP replica connected? (never fatal)
    await log_rls_status()  # and one: is tenant isolation really in force? (never fatal)
    meaning.enable_meaning_search()  # prepares in the background when retrieval is hybrid
    enable_graph_links()  # reads links from Neo4j when NEO4J_URI is set; memory otherwise
    yield
    await close_queue()  # the job queue's Redis connection is opened on first use


app = FastAPI(
    title="Loan Processing and Mortgage Loss Mitigation Copilot API",
    version="0.1.0",
    lifespan=lifespan,
)
register_error_handlers(app)
install_cors(app, get_settings().cors_origin_list)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(borrower.public, prefix=API_PREFIX)
app.include_router(borrower.router, prefix=API_PREFIX)
app.include_router(lending.router, prefix=API_PREFIX)
app.include_router(chat.router, prefix=API_PREFIX)
app.include_router(policy_lab.router, prefix=API_PREFIX)
app.include_router(cases.router, prefix=API_PREFIX)
app.include_router(documents.router, prefix=API_PREFIX)
app.include_router(jobs.router, prefix=API_PREFIX)
app.include_router(income.router, prefix=API_PREFIX)
app.include_router(credit_analysis.router, prefix=API_PREFIX)
app.include_router(asset_liability.router, prefix=API_PREFIX)
app.include_router(underwriting.router, prefix=API_PREFIX)
app.include_router(lm_recommendation.router, prefix=API_PREFIX)
app.include_router(lm_pipeline.router, prefix=API_PREFIX)
app.include_router(drafts.router, prefix=API_PREFIX)
app.include_router(intake.router, prefix=API_PREFIX)
app.include_router(compliance_clock.router, prefix=API_PREFIX)
app.include_router(audit.router, prefix=API_PREFIX)
app.include_router(guidelines.router, prefix=API_PREFIX)
app.include_router(completeness.router, prefix=API_PREFIX)
app.include_router(hardship.router, prefix=API_PREFIX)


@app.get("/health", tags=["infra"])
async def health() -> dict[str, str]:
    """Liveness only. Outside the /api/v1 contract; compose uses it as a healthcheck."""
    return {"status": "ok"}
