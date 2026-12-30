"""只读示例接口：把量化侧导出的 `alpha_zigzag.json` 转成图表载荷。

文件由仓库既有管线离线导出（loader → zigzag → atr → patterns），本模块只做
**字段改名与结构校验**，不重新计算任何指标，也不写入行情缓存。它存在的唯一目的
是：在没有网络、或需要固定一帧证据时，让现有图表终端能原样展示该导出。

导出路径由 `CPR_DEMO_ALPHA_ZIGZAG` 覆盖，默认读共享目录下的示例文件。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ValidationError

from ..instruments import Market
from ..intervals import interval_approx_seconds
from ..patterns import (
    FormingReason,
    GuideRole,
    PatternDirection,
    PatternKind,
    PatternStatus,
    VertexRole,
)
from .chart_schemas import (
    AlphaPoint,
    Bar,
    ChartResponse,
    Pattern,
    PatternLine,
    PatternPoint,
    Pivot,
    SmcDTO,
)

DEFAULT_EXPORT_PATH = Path("/home/trae/cpr-demo/alpha_zigzag.json")
DEMO_PATH_ENV = "CPR_DEMO_ALPHA_ZIGZAG"
DEMO_SMC_VERSION = "demo-alpha-zigzag-v1"

router = APIRouter()


class DemoExportNotFoundError(FileNotFoundError):
    """导出文件不存在；通常是路径配置错误。"""


class DemoExportInvalidError(ValueError):
    """导出文件不是合法 JSON，或字段与约定不符。"""


class DemoMetaDTO(BaseModel):
    """导出文件的生成信息。"""

    schema_version: str
    generated_at: int
    generated_at_utc: str
    pipeline: str


class DemoPatternSpecDTO(BaseModel):
    """形态识别口径。"""

    min_leg_bars: int
    min_leg_atr: float
    max_span_bars: int
    max_breakout_bars: int
    min_score: float


class DemoParamsDTO(BaseModel):
    """指标与形态参数。"""

    last_bars: int
    alpha_atr_multiple: float
    alpha_period: int
    atr_period: int
    settled_index: int
    pattern_spec: DemoPatternSpecDTO


class DemoRangeDTO(BaseModel):
    """导出窗口的首尾 K 线时间。"""

    start_time: int
    end_time: int
    bars: int


class DemoCountsDTO(BaseModel):
    """条数统计，前端直接展示。"""

    bars: int
    pivots: int
    pivots_confirmed: int
    patterns: int
    patterns_confirmed: int
    patterns_forming: int


class DemoBar(BaseModel):
    """一根已收盘 K 线；只取绘图需要的 OHLCV 与 AlphaTrend 值。"""

    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    alpha_value: float | None = None


class DemoPivot(BaseModel):
    """zigzag 折点：价格取极值 K 线的 low / high。"""

    time: int
    price: float
    kind: Literal["high", "low"]
    confirmed: bool


class DemoPatternPoint(BaseModel):
    """形态关键点。"""

    role: VertexRole
    kind: Literal["high", "low"]
    time: int
    price: float


class DemoPatternLine(BaseModel):
    """形态骨架线（颈线 / 上下轨）。"""

    role: GuideRole
    start_time: int
    start_price: float
    end_time: int
    end_price: float


class DemoPattern(BaseModel):
    """一次形态命中。"""

    id: str
    kind: PatternKind
    name: str
    direction: PatternDirection
    status: PatternStatus
    forming_reason: FormingReason | None = None
    score: float
    start_time: int
    end_time: int
    confirmed_at_time: int | None = None
    points: list[DemoPatternPoint]
    lines: list[DemoPatternLine]


class DemoExportFile(BaseModel):
    """导出文件的绘图相关子集；`index` 等下标字段被忽略。"""

    meta: DemoMetaDTO
    symbol: str
    market: Market
    interval: str
    params: DemoParamsDTO
    range: DemoRangeDTO
    counts: DemoCountsDTO
    bars: list[DemoBar]
    pivots: list[DemoPivot]
    patterns: list[DemoPattern]


class DemoAlphaZigzagResponse(ChartResponse):
    """在标准图表载荷上补充导出元信息与 AlphaTrend 采样点。

    复用 `ChartResponse` 让前端直接走既有渲染路径；`alpha` 不在主图契约里，
    因为它只服务本示例的指标曲线。
    """

    meta: DemoMetaDTO
    params: DemoParamsDTO
    counts: DemoCountsDTO
    alpha: list[AlphaPoint]
    demo_note: str


def demo_export_path() -> Path:
    """当前生效的导出路径；环境变量优先。"""
    override = os.environ.get(DEMO_PATH_ENV, "").strip()
    return Path(override) if override else DEFAULT_EXPORT_PATH


def _read_export(path: Path) -> DemoExportFile:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise DemoExportNotFoundError(
            f"示例导出文件不存在：{path}；可用 {DEMO_PATH_ENV} 指定路径"
        ) from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DemoExportInvalidError(f"示例导出不是合法 JSON：{exc}") from exc
    try:
        return DemoExportFile.model_validate(payload)
    except ValidationError as exc:
        raise DemoExportInvalidError(f"示例导出字段不符合约定：{exc}") from exc


def _to_response(export: DemoExportFile) -> DemoAlphaZigzagResponse:
    last_bar_time = export.range.end_time
    step = interval_approx_seconds(export.interval)
    age = max(0, export.meta.generated_at - (last_bar_time + step))
    return DemoAlphaZigzagResponse(
        symbol=export.symbol,
        interval=export.interval,
        market=export.market,
        bars=[
            Bar(
                time=bar.time,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
            )
            for bar in export.bars
        ],
        pivots=[
            Pivot(
                time=pivot.time,
                value=pivot.price,
                kind=pivot.kind,
                confirmed=pivot.confirmed,
            )
            for pivot in export.pivots
        ],
        patterns=[
            Pattern(
                id=pattern.id,
                kind=pattern.kind,
                name=pattern.name,
                direction=pattern.direction,
                status=pattern.status,
                forming_reason=pattern.forming_reason,
                score=pattern.score,
                start_time=pattern.start_time,
                end_time=pattern.end_time,
                confirmed_at_time=pattern.confirmed_at_time,
                points=[
                    PatternPoint(
                        time=point.time,
                        value=point.price,
                        role=point.role,
                        kind=point.kind,
                    )
                    for point in pattern.points
                ],
                lines=[
                    PatternLine(
                        role=line.role,
                        start_time=line.start_time,
                        start_value=line.start_price,
                        end_time=line.end_time,
                        end_value=line.end_price,
                    )
                    for line in pattern.lines
                ],
            )
            for pattern in export.patterns
        ],
        smc=SmcDTO(
            version=DEMO_SMC_VERSION,
            as_of_time=last_bar_time,
            structure=[],
            dealing_range=None,
            liquidity=[],
        ),
        trend_speed=None,
        stale=False,
        last_bar_time=last_bar_time,
        data_age_seconds=age,
        warning="示例导出数据：只读研究展示，不构成交易建议",
        meta=export.meta,
        params=export.params,
        counts=export.counts,
        alpha=[
            AlphaPoint(time=bar.time, value=bar.alpha_value)
            for bar in export.bars
            if bar.alpha_value is not None
        ],
        demo_note="由离线导出文件直接映射，未重新计算指标",
    )


def load_demo_response(path: Path | None = None) -> DemoAlphaZigzagResponse:
    """读取导出文件并转换成图表载荷；路径缺省取当前生效配置。"""
    return _to_response(_read_export(path or demo_export_path()))


@router.get("/api/demo/alpha-zigzag", response_model=DemoAlphaZigzagResponse)
def get_demo_alpha_zigzag() -> DemoAlphaZigzagResponse:
    """返回导出的 ETHUSDT 5m 一帧：K 线、AlphaTrend、折点与形态。

    只读展示，不触网、不写缓存，也不参与任何交易决策。
    """
    try:
        return load_demo_response()
    except DemoExportNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DemoExportInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
