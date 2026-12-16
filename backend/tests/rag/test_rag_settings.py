"""The meaning-search settings in ``config/rag.yaml``: versioned, labelled and range-checked."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.rag.config import CONFIG_PATH, load_rag_config


def test_the_settings_load_and_are_labelled_illustrative() -> None:
    cfg = load_rag_config()
    assert cfg.label == "illustrative"
    assert cfg.retrieval == "hybrid"  # a demo setting, on before tuning (tasks T043 and T044)
    assert Decimal("0") <= cfg.min_similarity <= Decimal("1")
    assert cfg.rrf_k >= 1
    assert cfg.keyword_weight >= 0 and cfg.meaning_weight >= 0
    assert cfg.query_timeout_seconds > 0
    assert cfg.prepare_timeout_seconds > 0 and cfg.retry_after_seconds > 0
    assert cfg.passage_text in ("titled", "untitled", "sentences")
    assert "research.md" in cfg.source


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("retrieval", "semantic"),
        ("min_similarity", "-0.1"),
        ("min_similarity", "1.1"),
        ("rrf_k", 0),
        ("keyword_weight", "-1"),
        ("meaning_weight", "-1"),
        ("query_timeout_seconds", "0"),
        ("prepare_timeout_seconds", 0),
        ("retry_after_seconds", 0),
        ("passage_text", "paragraph"),
    ],
)
def test_a_bad_value_is_refused(tmp_path: Path, key: str, value: Any) -> None:
    raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    raw[key] = value
    path = tmp_path / "rag.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError, match=key):
        load_rag_config(path)
