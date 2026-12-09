"""``config/policy_lab.yaml``."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

SETTINGS_FILE = Path(__file__).resolve().parents[3] / "config" / "policy_lab.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Search(_Strict):
    loosen: Literal["up", "down"]
    step: Decimal
    steps: int
    tighten_only: bool = False


class Guards(_Strict):
    single_reason_share_max: Decimal
    bad_rate_tolerance: Decimal
    estimate_coverage_min: Decimal
    effects: dict[str, Literal["block", "warn"]]


class Bounds(_Strict):
    min: Decimal
    max: Decimal


class Periods(_Strict):
    later_months: int


class Risk(_Strict):
    window_months: int
    bad_days_past_due: int
    min_sample: int
    interval_z: Decimal


class NearMiss(_Strict):
    share: Decimal
    score_points: int


class Data(_Strict):
    max_rows: int
    max_bytes: int
    max_excluded_share: Decimal
    issues_kept: int
    outcome_words: dict[str, Literal["proceed", "do_not_proceed", "refer"]]


class Backtest(_Strict):
    max_challengers: int


class Bands(_Strict):
    age: list[int]
    net_income: list[int]
    household: list[int]
    debt_ratio: list[Decimal]
    money_left: list[Decimal]


class Synthetic(_Strict):
    seed: int
    rows: int
    first_date: date
    last_date: date
    observed_on: date


class LabSettings(_Strict):
    version: str
    label: Literal["illustrative", "authoritative"]
    classes: dict[str, list[str]]
    unused: list[str]
    reprices: list[str]
    search: dict[str, Search]
    search_pairs: int
    suggestions_shown: int
    failures_shown: int
    guards: Guards
    bounds: dict[str, Bounds]
    periods: Periods
    risk: Risk
    near_miss: NearMiss
    data: Data
    backtest: Backtest
    bands: Bands
    synthetic: Synthetic

    def class_of(self, key: str) -> str:
        """A value the settings do not name is left out of the lab, never opened by default."""
        return next((name for name, keys in self.classes.items() if key in keys), "not_in_lab")

    def changeable(self, key: str) -> bool:
        return self.class_of(key) not in ("mandatory", "not_in_lab")


@lru_cache
def get_settings() -> LabSettings:
    return LabSettings.model_validate(yaml.safe_load(SETTINGS_FILE.read_text(encoding="utf-8")))
