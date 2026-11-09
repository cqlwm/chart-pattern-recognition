# SMC 核心结构分析/可视化层实施计划

## Context

现有框架已具备 SMC 的事实基础（`analysis/swings.py` 的 5 根分形摆动点、`analysis/pools.py` 的流动性池查询、`analysis/range.py` 的区间上下文），但缺少三类可复用的结构事实：BOS/CHoCH、premium/discount、等高等低流动性池。用户希望先做**分析/可视化层**，不引入交易信号、不计算收益、不改动 SMC1/SMC2 证据链。

本计划只实现“核心结构包”：BOS/CHoCH、dealing range（溢价/折价/均衡）、未扫流动性池，并接入 `/api/chart` 与前端图表开关。

## 非目标

- 不新增策略、不生成交易卡、不写 `evidence/`、不修改 `evaluation/`。
- 不修改 `analysis/pools.py` 的目标选择语义、`analysis/snapshot.py`、策略注册表、SMC1/SMC2 证据 JSON。
- 不做订单块、FVG、交易时段图层（后续版本）。

## 一、后端事实层（纯函数，因果口径）

### 1. `chart_pattern_recognition/analysis/structure_events.py`（新增）

```python
class TrendBias(StrEnum): BULLISH = "bullish"; BEARISH = "bearish"; NEUTRAL = "neutral"
class StructureEventKind(StrEnum): BOS = "bos"; CHOCH = "choch"

@dataclass(frozen=True, slots=True)
class StructureSpec:
    version: str = "smc-structure-v1"

@dataclass(frozen=True, slots=True)
class StructureEvent:
    kind: StructureEventKind
    index: int                  # 突破根
    close: float                # 突破根收盘
    level_price: float
    level_kind: PivotKind
    level_index: int
    level_confirm_index: int
    trend_before: TrendBias
    trend_after: TrendBias

def detect_structure_events(
    swings: Sequence[Swing],
    open: ArrayLike,
    close: ArrayLike,
    *,
    spec: StructureSpec = DEFAULT_STRUCTURE_SPEC,
) -> tuple[StructureEvent, ...]: ...

def structure_events_visible_at(
    events: Sequence[StructureEvent], as_of_index: int
) -> tuple[StructureEvent, ...]: ...
```

状态机规则（写死，不调参）：

- 逐根扫描；第 `i` 根只吸收 `confirm_index < i` 的 Swing（与 `first_pierce_map` 一致）。
- 维护未消费的摆动高点/低点列表与 `trend: TrendBias`。
- 上破：`close[i] > 最近未消费高点.price`；下破镜像。被破一侧所有 `price < close[i]` 的未消费高点（低点镜像）一并消费，避免陈旧 level 后续再次触发。
- 趋势已确定时：顺势破 = `BOS`，逆势破 = `CHoCH`；`trend_before=NEUTRAL` 的首次破 = `BOS`。
- 同柱上下同时破：以实体方向优先（`close>open` 上行、`close<open` 下行）；十字星按穿透幅度取大者；完全相等则不产生事件，但两个 level 都消费。每柱最多一个事件。
- 不使用 `PivotLabel`，也不复用 snapshot 的 `StructureState`；单独用 `TrendBias`。
- 不变量：`level_confirm_index < index`；事件只依赖 `<= index` 的数据。

### 2. `chart_pattern_recognition/analysis/dealing_range.py`（新增）

```python
class DealingZone(StrEnum): PREMIUM = "premium"; EQUILIBRIUM = "equilibrium"; DISCOUNT = "discount"

@dataclass(frozen=True, slots=True)
class DealingRangeSpec:
    version: str = "dealing-range-v1"
    equilibrium_band: float = 0.05   # 0.45~0.55 为均衡带

@dataclass(frozen=True, slots=True)
class DealingRange:
    high: float
    low: float
    equilibrium: float
    premium_low: float
    discount_high: float
    zone: DealingZone
    high_index: int
    low_index: int
    high_confirm_index: int
    low_confirm_index: int
    start_index: int          # min(high_index, low_index)，绘制左端
    confirm_index: int        # max(high_confirm_index, low_confirm_index)，可知时刻
    as_of_index: int
    width_atr: float | None

def dealing_range(
    swings: Sequence[Swing],
    *,
    as_of_index: int,
    close: float,
    atr_at: float,
    spec: DealingRangeSpec = DEFAULT_DEALING_RANGE_SPEC,
) -> DealingRange | None: ...
```

- 只取 `confirm_index <= as_of_index` 的最后确认高点/低点；单边或 `high <= low` 返回 `None`。
- `equilibrium = (high + low) / 2`；`premium_low = low + (0.5 + band) * width`；`discount_high = low + (0.5 - band) * width`。
- `zone` 用 as-of 收盘价判定：`close >= premium_low` → premium；`close <= discount_high` → discount；否则 equilibrium。边界含端点。
- `width_atr = (high - low) / atr_at`，ATR 无效时为 `None`。

### 3. `chart_pattern_recognition/analysis/liquidity.py`（新增）

```python
class LiquidityKind(StrEnum):
    SWING_HIGH = "swing_high"
    SWING_LOW = "swing_low"
    EQUAL_HIGHS = "equal_highs"
    EQUAL_LOWS = "equal_lows"

@dataclass(frozen=True, slots=True)
class LiquiditySpec:
    version: str = "liquidity-v1"
    equal_tolerance_atr: float = 0.1
    min_equal_members: int = 2

@dataclass(frozen=True, slots=True)
class LiquidityPool:
    kind: LiquidityKind
    price: float
    price_low: float
    price_high: float
    index: int                  # 代表摆动点下标
    confirm_index: int
    member_count: int
    member_indices: tuple[int, ...]
    swept_index: int | None

def build_liquidity_pools(
    swings: Sequence[Swing],
    high: ArrayLike,
    low: ArrayLike,
    atr: ArrayLike,
    *,
    as_of_index: int,
    spec: LiquiditySpec = DEFAULT_LIQUIDITY_SPEC,
) -> tuple[LiquidityPool, ...]: ...

def untapped_pools(
    pools: Sequence[LiquidityPool],
) -> tuple[LiquidityPool, ...]: ...
```

- 先截断到 `as_of_index`，再用 `first_pierce_map` 计算单个摆动点的 `swept_index`，保证无未来信息。
- 单个摆动点：未被刺破 → `swept_index=None`；已刺破保留 `swept_index`。
- 等高等低：同类 Swing 按 `(price, index)` 排序，以簇内首个成员价格为锚，`|price - anchor.price| <= equal_tolerance_atr * atr[anchor.confirm_index]` 贪心成簇；成员数 `< min_equal_members` 的簇退回单个池。
- 等高等低代表价取**极值**：高点簇 `price = max(member.price)`，低点簇 `price = min(member.price)`；`index` 取极值成员（并列取最小 index）。
- 簇的 `confirm_index = max(member.confirm_index)`；`swept_index` 从 `confirm_index + 1` 起逐根扫描，`high[j] > price`（高点簇）或 `low[j] < price`（低点簇）首次成立。
- 已入簇的成员不再输出单个池；输出按 `(confirm_index, price, kind)` 排序。

## 二、服务端

扩展 `/api/chart`，不新增 `/api/smc`：一次请求、与 bars 同窗口、纯展示事实。

`chart_pattern_recognition/server/schemas.py` 新增：

```python
class SmcStructureEventDTO(BaseModel):
    kind: StructureEventKind
    direction: TrendBias          # = trend_after
    time: int                     # 突破根时间
    level_time: int               # 被破摆动点极值时间
    level_price: float
    level_kind: Literal["high", "low"]
    break_price: float
    trend_before: TrendBias
    trend_after: TrendBias

class SmcDealingRangeDTO(BaseModel):
    high: float
    low: float
    equilibrium: float
    premium_low: float
    discount_high: float
    zone: DealingZone
    start_time: int
    confirm_time: int
    end_time: int
    width_atr: float | None

class SmcLiquidityPoolDTO(BaseModel):
    kind: LiquidityKind
    price: float
    price_low: float
    price_high: float
    time: int
    confirm_time: int
    swept_time: int | None
    member_count: int

class SmcDTO(BaseModel):
    version: str
    as_of_time: int
    structure: list[SmcStructureEventDTO]
    dealing_range: SmcDealingRangeDTO | None
    liquidity: list[SmcLiquidityPoolDTO]

class ChartResponse(BaseModel):
    ...
    smc: SmcDTO
```

`server/app.py` 的 `build_chart_response`（已有 `atr`、`times`）：

```python
swings = detect_swings(enriched, atr)
as_of = max(len(enriched) - 2, 0)   # 与 patterns 的 settled_index 一致
open_arr = enriched["open"].to_numpy(dtype=np.float64)
close_arr = enriched["close"].to_numpy(dtype=np.float64)
events = structure_events_visible_at(
    detect_structure_events(swings, open_arr, close_arr), as_of
)
range_fact = dealing_range(
    swings, as_of_index=as_of, close=float(close_arr[as_of]),
    atr_at=float(atr[as_of]),
)
pools = untapped_pools(
    build_liquidity_pools(swings, high, low, atr, as_of_index=as_of)
)
smc = _smc_payload(events, range_fact, pools, times, as_of)
```

- `_smc_payload` 放在 `app.py`，与 `_pattern_payload` 同风格，所有 index→time 用 `int(times[i])`。
- `end_time = times[as_of]`；`swept_time` 为 `None` 时前端画到 `end_time`。
- 流动性是展示事实，不做交易筛选；为避免图层过密，API 只保留距 as-of 收盘价最近的 `_MAX_SMC_LIQUIDITY = 30` 个未扫池，事实层仍返回全部。
- 不改 `/api/analysis` 与 `snapshot.py`。

## 三、前端

### 类型

`web/src/types.ts` 增加 `TrendBias`、`StructureEventKind`、`DealingZone`、`LiquidityKind`、`SmcStructureEvent`、`SmcDealingRange`、`SmcLiquidityPool`、`SmcData`，并给 `ChartResponse` 增加 `smc: SmcData`。

### 图层

新增 `web/src/smcLayer.ts`：

- `SmcPrimitive implements ISeriesPrimitive<Time>`，内部两个 pane view：
  - `zOrder: "bottom"`：dealing range 色带（premium 红、discount 绿）+ 均衡虚线。
  - `zOrder: "top"`：BOS/CHoCH 线（`level_time/level_price` → `time/break_price`）与文字标签；流动性虚线（`confirm_time` → `swept_time ?? end_time`），等高等低标注 `EQH/EQL`。
- 坐标：`series.priceToCoordinate(price)` + `chart.timeScale().timeToCoordinate(time)`，任一 `null` 跳过；使用 `useBitmapCoordinateSpace` 处理像素比。
- 标签密度：`barSpacing < 4` 时只画线不画文字，避免缩放后标签重叠；文字只画在可视时间范围内。
- API：`constructor(chart, candles)`、`setData(data, lastBarTime)`、`setVisible(visible)`、`clear()`。
- 不画订单块、FVG、时段。

### 接线

- `web/src/chart.ts`：`ChartView` 构造 `SmcLayer`；`render()` 末尾 `smcLayer.setData(data.smc, data.bars.at(-1)?.time ?? null)`；新增 `setSmcVisible()`。
- `web/src/indicators.ts`：`IndicatorId` 加 `"smc"`；`IndicatorKind` 加 `"overlay"`；`INDICATORS` 新增 `{ id: "smc", name: "SMC 结构", kind: "overlay", defaultVisible: true, color: "#c297ff", params: [] }`。
- `web/src/main.ts` `applyIndicators`：`const smc = indicatorById("smc"); view.setSmcVisible(smc?.visible ?? false)`。
- `addMenu`、`renderLegend`、`settingsDialog` 走现有通用逻辑，无需特判。

## 四、TDD 顺序与测试

严格红-绿-重构；先写测试并确认失败，再写最小实现。测试全部使用合成 OHLCV，运行 <1s。

### `tests/test_structure_events.py`

`test_first_break_without_prior_trend_is_bos`、`test_uptrend_continuation_break_is_bos`、`test_close_below_last_low_after_uptrend_is_choch`、`test_choch_then_continuation_is_bos`、`test_same_bar_two_sided_break_uses_body_direction`、`test_same_bar_doji_uses_larger_penetration`、`test_swing_confirmed_on_break_bar_is_not_used`、`test_at_most_one_event_per_bar`、`test_future_bars_do_not_change_prior_events`、`test_as_of_visibility_truncates_events`、`test_empty_swings_returns_empty`、`test_open_close_length_mismatch_raises`、`test_level_confirm_index_always_before_event_index`

### `tests/test_dealing_range.py`

`test_uses_last_confirmed_high_and_low`、`test_ignores_swings_confirmed_after_as_of`、`test_returns_none_when_one_side_missing`、`test_returns_none_when_high_not_above_low`、`test_zone_boundaries_premium_equilibrium_discount`、`test_equilibrium_band_edges_are_inclusive`、`test_width_atr_none_when_atr_invalid`、`test_start_index_is_earlier_swing_index`、`test_confirm_index_is_later_confirm_index`、`test_future_swings_do_not_change_as_of_range`

### `tests/test_liquidity.py`

`test_untapped_swing_high_becomes_pool`、`test_swept_swing_reports_swept_index`、`test_equal_highs_cluster_uses_extreme_price`、`test_equal_lows_cluster_uses_extreme_price`、`test_tolerance_boundary_is_inclusive`、`test_just_outside_tolerance_is_not_clustered`、`test_clustered_members_are_not_emitted_individually`、`test_cluster_sweep_starts_after_cluster_confirm_index`、`test_as_of_excludes_later_confirmations`、`test_as_of_hides_future_sweeps`、`test_empty_swings_returns_empty`、`test_untapped_pools_filters_swept`

### `tests/test_server.py` 追加

`test_build_chart_response_includes_smc`、`test_smc_structure_event_times_map_to_bar_times`、`test_smc_dealing_range_uses_as_of_time`、`test_smc_liquidity_times_map_to_bar_times`、`test_smc_does_not_change_pivots_or_patterns`

## 五、文档同步

- `.memory/01-system-architecture.md`：L4.5b 增加 `structure_events.py`、`dealing_range.py`、`liquidity.py` 的职责与依赖边界；L5 注明 `/api/chart` 新增 `smc`、前端新增 `smcLayer.ts`。
- `.memory/02-domain-model.md`：新增 `TrendBias`、`StructureEventKind`、`StructureEvent`、`DealingZone`、`DealingRange`、`LiquidityKind`、`LiquidityPool` 的字段与不变量。
- `.memory/03-coding-design.md`：记录同柱双破规则、等高等低聚类确定性、DTO index→time 映射、前端 primitive 分层与开关。
- `README.md` 如有 `/api/chart` 字段说明，同步补充 `smc`。

## 六、验证

```bash
uv run pytest
uv run pyright
uv run ruff check .
cd web && npm run build
```

手工验证：启动后端与前端，选择 BTCUSDT 1h，确认：

1. 图上出现 BOS/CHoCH 标签与连接线；
2. 出现 premium/discount 色带与均衡虚线；
3. 出现未扫流动性虚线，等高等低有 `EQH/EQL` 标签；
4. 在指标菜单中移除/重新添加「SMC 结构」，图层可隐藏/恢复；
5. 切换标的、周期、时间范围后图层随数据正确重算，无残留。
