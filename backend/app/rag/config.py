"""``config/rag.yaml``: the guideline assistant's settings, versioned and labelled (rule 4)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "rag.yaml"


class RagConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    source: str
    retrieval: Literal["lexical", "hybrid"]
    top_k: int = Field(ge=1, le=20)
    min_coverage: Decimal = Field(ge=0, le=1)
    max_quote_chars: int = Field(ge=20)
    bm25_k1: Decimal
    bm25_b: Decimal
    # Search by meaning (used when retrieval is "hybrid").
    min_similarity: Decimal = Field(ge=0, le=1)
    rrf_k: int = Field(ge=1)
    keyword_weight: Decimal = Field(ge=0)
    meaning_weight: Decimal = Field(ge=0)
    query_timeout_seconds: Decimal = Field(gt=0)
    prepare_timeout_seconds: int = Field(gt=0)
    retry_after_seconds: int = Field(gt=0)
    passage_text: Literal["titled", "untitled", "sentences"]
    # The concept and alias layer and graph expansion (guideline-graph-rag).
    alias_expand: bool
    graph_expand: bool
    expand_limit: int = Field(ge=0, le=10)
    max_hops: int = Field(ge=1, le=3)
    graph_query_timeout_seconds: Decimal = Field(gt=0)
    regulation_notice: str


def load_rag_config(path: Path = CONFIG_PATH) -> RagConfig:
    return RagConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache
def get_rag_config() -> RagConfig:
    return load_rag_config()


PL_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "pl_rag.yaml"


class PersonalLoanSearch(BaseModel):
    """``config/pl_rag.yaml``: the settings the personal loan policy library changes."""

    model_config = ConfigDict(extra="forbid")

    version: str
    label: Literal["illustrative", "authoritative"]
    source: str
    expand_limit: int = Field(ge=0, le=10)
    max_hops: int = Field(ge=1, le=3)


@lru_cache
def get_personal_loan_search() -> PersonalLoanSearch:
    raw = yaml.safe_load(PL_CONFIG_PATH.read_text(encoding="utf-8"))
    return PersonalLoanSearch.model_validate(raw)


def personal_loan_rag_config() -> RagConfig:
    """The guideline assistant's settings with the personal loan library's own graph limits."""
    own = get_personal_loan_search()
    return get_rag_config().model_copy(
        update={"expand_limit": own.expand_limit, "max_hops": own.max_hops}
    )
