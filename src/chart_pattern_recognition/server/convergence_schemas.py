"""收敛监控 API 传输对象；只做 DTO，不承载业务逻辑。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConvergenceAnchorDTO(_Model):
    """结构锚点：UTC epoch 秒 + 价格 + 折点方向。"""

    time: int
    price: float
    kind: Literal["high", "low"]


class ConvergenceCandidateDTO(_Model):
    """一条收敛候选；边界价按请求时刻重算，不落库。"""

    id: int
    market: str
    symbol: str
    interval: str
    state: str
    level: str
    score: float
    volume: float
    favorite: bool = False
    direction: str | None = None
    disposition: str
    bars_to_apex: int
    apex_time: int
    expires_at: int
    known_at: int
    breakout_stage: int = 0
    breakout_at: int | None = None
    upper_price: float | None = None
    lower_price: float | None = None
    width_start: float
    width_end: float
    anchors: list[ConvergenceAnchorDTO]
    created_at: int
    updated_at: int


class ConvergenceCandidatesResponse(_Model):
    candidates: list[ConvergenceCandidateDTO]


class ConvergenceEventDTO(_Model):
    """一条事件；附带候选快照，前端无需二次请求。"""

    id: int
    candidate_id: int
    event: str
    at: int
    stage: int | None = None
    candidate: ConvergenceCandidateDTO | None = None


class ConvergenceEventsResponse(_Model):
    events: list[ConvergenceEventDTO]
    last_id: int


class ConvergenceDispositionRequest(_Model):
    action: Literal["handled", "ignored", "none"]
    note: str | None = Field(default=None, max_length=200)


class ConvergenceDispositionResponse(_Model):
    candidate: ConvergenceCandidateDTO


class ConvergenceFavoriteRequest(_Model):
    favorite: bool


class ConvergenceCandidateResponse(_Model):
    candidate: ConvergenceCandidateDTO


class ConvergenceHeartbeatDTO(BaseModel):
    """扫描进程心跳；字段缺失时整体降级为 None，不影响候选读取。"""

    at: int
    universe: int
    due: int
    scanned: int
    created: int
    updated: int
    broken_out: int
    breakouts: int = 0
    expired: int
    invalidated: int
    failed: int
    error: str | None = None
    sample_error: str | None = None
    rate: float = 0.0


class ConvergenceStatusResponse(_Model):
    at: int
    active: int
    broken_out: int = 0
    total: int
    last_event_id: int
    heartbeat: ConvergenceHeartbeatDTO | None = None


class ConvergenceSettingsRequest(_Model):
    universe_size: int = Field(ge=1, le=1000)
    intervals: list[str]


class ConvergenceSettingsResponse(_Model):
    universe_size: int
    intervals: list[str]
    supported_intervals: list[str]
    updated_at: int | None = None


class ConvergenceCleanupResponse(_Model):
    archived: int
