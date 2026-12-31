"""API 层数据传输对象：研究概览与试验台账（与 `web/src/types.ts` 对应）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class HypothesisDocDTO(BaseModel):
    """假设说明书：怎么进场、怎么出场、何时失效。"""

    title: str
    summary: str
    entry: list[str]
    exit: list[str]
    invalidation: list[str]
    params: dict[str, Any]
    source: str


class FamilyBudgetDTO(BaseModel):
    """一个统计族的尝试次数与预算。"""

    family: str
    attempts: int
    budget: int


class ResearchOverviewResponse(BaseModel):
    """研究概览：Tier 计数与全局 M。"""

    as_of: str
    data_end: str
    counts: dict[str, int]
    attempts: int
    budget: int
    families: list[FamilyBudgetDTO]
    live_eligible: int


class TrialRowDTO(BaseModel):
    """台账一行。"""

    trial_id: str
    spec_hash: str
    hypothesis_id: str
    family: str
    version: str
    tier: str
    n: int
    mean: float
    ci_low: float
    ci_high: float
    p_adjusted: float | None
    data_start: str
    data_end: str
    recorded_at: str
    note: str | None


class ResearchTrialsResponse(BaseModel):
    """试验台账。"""

    as_of: str
    m_global: int
    budget: int
    records: list[TrialRowDTO]
