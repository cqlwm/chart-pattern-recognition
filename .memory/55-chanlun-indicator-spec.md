# 55・缠论结构指标设计 v1（AlphaTrendZigzag 作为笔）

**状态**：Phase 0–7 完成（2026-12-10）
**验收**：`uv run pytest` 2973 passed / 1 skipped；`uv run pyright` 0 errors / 0 warnings；
`uv run ruff check .` 全绿；前端 `npm test` 与 `npm run build` 通过；
BTCUSDT 1h/4h 浏览器冒烟通过（笔/线段/中枢/图例读数/显隐开关，无 console 错误）
**日期**：2026-12-10
**依据**：`chanlun108` 原文 062/063/065/067/071/077/078/017/020/021/024/025/029/053/083/084
**定位**：纯结构标注指标，不产生交易信号，不进入策略、回测与 `evidence/`

***

## 一、定位与边界

回答一个问题：**当前图表上的缠论结构（笔/线段/中枢/走势）与背驰/三类买卖点标注是什么？**

不回答：是否下单、往哪个方向下单、目标位、仓位。

本指标的三条硬边界：

1. **笔不是 K 线分型笔**，而是 AlphaTrend 趋势段的相邻折点腿。不实现 K 线包含关系与分型，
   避免出现两套互相冲突的笔定义。
2. **单周期单级别**：当前图表周期即操作级别；笔 ≈ 次级别走势，线段 ≈ 次级别走势类型。
   v1 不做区间套、多级别递归、走势多义性分解。
3. **只做结构标注**：背驰与买卖点只描述结构位置，不承诺反转，不进入策略注册表、
   回测或 `evidence/`。任何交易化必须另立预注册。

***

## 二、核心口径

### 2.1 笔（Bi）

输入是 `core/zigzag.py` 的 `ZigzagPivot` 序列（严格高低交替，已确认折点不重绘）。

| 项 | 口径 |
| --- | --- |
| 定义 | 相邻折点 `p_i → p_{i+1}` 构成一笔 |
| 方向 | `LOW → HIGH` 为 `up`；`HIGH → LOW` 为 `down` |
| 价格 | 折点价格 `pivot.price`（段内 `low`/`high` 极值，不取 close） |
| 确认 | `confirmed = p_{i+1}.confirmed`；`known_index = p_{i+1}.confirm_index` |
| 末笔 | 终点折点未确认 → `provisional`，只画虚线，不进入线段/中枢/信号 |
| 异常腿 | 若 up 笔 `end_price <= start_price` 或 down 笔 `end_price >= start_price`，视为数据缺陷，抛 `ValueError`；实测 24 个缓存品种 1h/4h、1400 条腿未出现 |
| 最小 K 线数 | 不做过滤。实测 BTCUSDT 1h/4h 近 3000 根，腿长中位 34/36 根，98.6% ≥4 根 |

笔的不变式：

1. `start_index < end_index`；相邻笔方向严格交替。
2. 已确认笔的 `known_index >= end_index`；未确认笔 `known_index is None`。
3. 已确认笔一经产出不再改变；只有末笔可能变化。

### 2.2 线段（Segment）

输入是 **confirmed 笔**序列。线段只输出已确认结果；最后一个未完成线段不输出。

| 项 | 口径 |
| --- | --- |
| 最少笔数 | 至少 3 笔；前三笔必须有重叠区间 |
| 特征序列 | 向上线段取向下笔序列 `X1X2…`；向下线段取向上笔序列 `S1S2…` |
| 标准特征序列 | 把每个特征元素当一根 K 线，按 065 的顺序原则做非包含合并（方向判定：`high` 不降为向上，`low` 不升为向下） |
| 分型 | 向上线段只找顶分型；向下线段只找底分型 |
| 分型极值映射 | 合并特征元素可能包含多根同向笔；终点取元素内实际极值笔（向上段最高 `high`、向下段最低 `low`）的前一笔，不能固定取 `first_bi - 1` |
| 第一种情况 | 分型第一、二元素之间无缺口 → 线段在该分型极值结束 |
| 第二种情况 | 分型第一、二元素之间有缺口 → 从该极值开始的下一特征序列出现反向分型 → 线段在该极值结束；077 明确第二特征序列不再分情况 |
| 线段破坏 | 候选终点之后的下三笔必须构成有重叠的线段，否则候选终点无效，原线段延续 |
| 极值守卫 | 反向段（含其候选确认范围）内出现更低低点/更高高点时，候选终点无效；线段延伸到该极值，并以反向段确认前的最后一个极值为终点 |
| 笔数奇偶 | 线段包含的笔数必须为奇数 |
| 确认时点 | `known_index` = max(当前候选分型确认笔的 `known_index`, 反向段候选确认的 `known_index`)；反向段确认后当前段才最终确定 |
| 分解唯一性 | 从左到右唯一分解，不做多义性组合 |

线段的不变式：

1. `bi_count >= 3` 且为奇数；`start_index = bis[bi_start].start_index`；
   `end_index = bis[bi_end].end_index`。
2. 相邻线段方向相反；线段之间不重叠笔。
3. 只有 confirmed 线段进入中枢、走势、背驰与买卖点。
4. 候选终点必须是反向段确认前该方向的最后一个极值：下降段的低点、上升段的高点持续刷新；
   反向段确认后结构不再变化。失败反弹后的新低/新高不得被省略。

### 2.3 中枢（Zhongshu）

输入是 **confirmed 线段**序列。默认口径是**线段中枢**，不是笔中枢。

| 项 | 口径 |
| --- | --- |
| 形成 | 3 条连续线段的重叠区间 |
| 区间 | `ZG = min(high1, high2, high3)`；`ZD = max(low1, low2, low3)`；要求 `ZG > ZD` |
| 极值 | `GG = max(high_i)`；`DD = min(low_i)`，`i` 遍历中枢内全部成员线段 |
| 延伸 | 后续线段与 `[ZD, ZG]` 有重叠 → 纳入中枢，更新 `GG/DD`，`ZG/ZD` 不变 |
| 离开 | 后续线段与 `[ZD, ZG]` 无重叠 → 中枢结束；该线段为离开段 |
| 确认时点 | `known_index` = 第 3 条成员线段的 `known_index`；延伸后不更新 |
| 中枢关系 | `none`（首个）/`up_trend`（`curr.ZD > prev.ZG`）/`down_trend`（`curr.ZG < prev.ZD`）/`expansion`（区间重叠） |

以上关系是 020 的 v1 操作化口径：用中枢区间 `[ZD, ZG]` 是否重叠判定趋势，
而不是 020 定理二的 `DD/GG` 包络。理由：在本项目的连续线段构造下，包络几乎必然重叠；
实测 8 品种 1h/4h 的 9 对相邻中枢全部为 `expansion`，走势标签没有信息量；改用区间
非重叠后得到 3 个 up + 6 个 down。v1 不递归构建高级别中枢，也不做定理二的边界细分。

中枢的不变式：

1. `segment_count >= 3`；`gg >= zg > zd >= dd`。
2. `ZG/ZD/start_index` 一经形成不再改变；延伸只允许 `end_index` 变长与 `GG/DD` 更新。
3. 只有 confirmed 中枢参与走势、背驰与 3 类买卖点。

### 2.4 走势类型（TrendSpan）

| 项 | 口径 |
| --- | --- |
| 趋势 | 至少 2 个连续同向且区间不重叠的中枢：`up_trend` 或 `down_trend` |
| 盘整 | 只包含 1 个中枢 |
| 扩张 | 相邻中枢区间重叠 → `expansion`；v1 只标注“高级别中枢”，不递归构建 |
| 确认时点 | `known_index` = 最后一个中枢的 `known_index` |

“走势必完美”（017/102）只作为结构完成的前提，不产出方向预测。v1 不实现多义性分解，
一段走势只有一种从左到右的划分。

### 2.5 背驰（Divergence）

使用 MACD(12, 26, 9)。`hist = diff - dea`（与 TA-Lib 的柱定义一致；显示层可 ×2，
不改变面积比）。MACD 的 warmup 口径沿用项目现有
`evaluation/alpha_flip_context.macd_series`：fast/slow 分别用 `sma_seeded_ema`，
line 从 `slow-1` 起有效，signal 从 `slow+signal-2` 起有效。TA-Lib 官方 MACD 在
warmup 段采用 lockstep 双 EMA 种子（fast 种子窗口对齐到 slow 的首个有效根），
两者在稳定区收敛、warmup 段不同；背驰只比较稳定区线段。测试口径：用迁移前旧
`macd_series` 生成的冻结已知值逐位一致；1200 根合成序列的末 200 根与 TA-Lib
相对误差 ≤1e-9；warmup 段不比较。面积口径：

- 向上段：`sum(max(hist, 0))`
- 向下段：`sum(max(-hist, 0))`
- 线段区间内任一 `hist` 为 NaN → 跳过该次比较

| 类型 | 口径 |
| --- | --- |
| 趋势背驰 | 相邻同向中枢 `Z_prev`/`Z_curr`；`A = Z_curr` 之前最近一条顺趋势方向的线段，`C = Z_curr` 之后第一条顺趋势方向的线段；C 创新极值（down：`C.end_price < A.end_price`；up：`C.end_price > A.end_price`）且 `area_c < area_a` |
| 盘整背驰 | 单个中枢内第一条线段与最后一条同向成员线段比较；C 不破中枢极值（down：`C.end_price > ZD`；up：`C.end_price < ZG`）且 `area_c < area_a`；仅辅助标注 |
| 确认时点 | `known_index` = C 段 `known_index` |
| 附加阈值 | 不额外加“黄白线回拉 0 轴”阈值，避免引入未经验证的参数；输出 `area_a/area_c/ratio` 供人工判断 |

背驰只描述力度衰减，不承诺反转。`ratio = area_c / area_a`；`area_a <= 0` 时跳过。

A/C 取中枢前后顺趋势方向的最近/第一条线段，而不是机械取 `Z_curr` 的第一条/离开段：
线段首尾相接，第一条非重叠段可能是反向连接段；只有顺趋势方向的线段才对应 020 的
A/C 趋势腿，避免把连接段当成趋势腿。

### 2.6 三类买卖点（Signal）

| 类型 | 条件 | 价格 |
| --- | --- | --- |
| 1 买 | 向下趋势背驰的 C 段终点 | C 段低点 |
| 1 卖 | 向上趋势背驰的 C 段终点 | C 段高点 |
| 2 买 | 1 买后第一笔向上（反弹）后的第一笔向下回调，回调低点 > 1 买低点 | 回调笔低点 |
| 2 卖 | 1 卖后第一笔向下（回落）后的第一笔向上回抽，回抽高点 < 1 卖高点 | 回抽笔高点 |
| 3 买 | 中枢之后第一段向上突破（up 且 `end_price > ZG`），下一条线段（首次回试）低点 > ZG | 回试线段低点 |
| 3 卖 | 中枢之后第一段向下突破（down 且 `end_price < ZD`），下一条线段（首次回试）高点 < ZD | 回试线段高点 |

补充规则：

1. 2 买/2 卖只认**第一次**次级别（笔）回调；第一次就破前低/前高 → 该 1 买卖点作废，
   不再产生后续 2 买卖点。
2. 3 买/3 卖只认**第一次**线段回试；回试重回 `[ZD, ZG]` → 无信号。
3. 所有信号只在对应笔/线段 confirmed 后输出；未确认对象不出信号。
4. 同一时点允许多种类型并存，不做优先级合并；前端按 kind 分开展示。
5. 盘整背驰不生成 1 类买卖点。
6. 3 买卖的离开段是中枢之后第一段顺突破方向的线段（up 且 `end_price > ZG`，
   或 down 且 `end_price < ZD`），不要求它是第一条非重叠线段；第一段突破方向
   决定类型：先向上突破则只看 3 买，先向下突破则只看 3 卖。

### 2.7 级别与区间套

- 当前图表周期 = 操作级别；笔 ≈ 次级别走势，线段 ≈ 次级别走势类型。
- v1 不做跨周期递归与区间套；多周期通过多个图表实例各自计算。
- 不把不同周期的笔/线段混合到同一套中枢里。

***

## 三、领域对象

```python
class BiDirection(StrEnum):
    UP = "up"
    DOWN = "down"

class ZhongshuRelation(StrEnum):
    NONE = "none"
    UP_TREND = "up_trend"
    DOWN_TREND = "down_trend"
    EXPANSION = "expansion"

class TrendKind(StrEnum):
    UP = "up"
    DOWN = "down"
    CONSOLIDATION = "consolidation"

class DivergenceKind(StrEnum):
    TREND = "trend"
    CONSOLIDATION = "consolidation"

class SignalKind(StrEnum):
    BUY1 = "buy1"
    SELL1 = "sell1"
    BUY2 = "buy2"
    SELL2 = "sell2"
    BUY3 = "buy3"
    SELL3 = "sell3"

@dataclass(frozen=True, slots=True)
class Bi:
    start_index: int
    end_index: int
    start_price: float
    end_price: float
    direction: BiDirection
    confirmed: bool
    known_index: int | None

@dataclass(frozen=True, slots=True)
class Segment:
    start_index: int
    end_index: int
    start_price: float
    end_price: float
    direction: BiDirection
    bi_start: int
    bi_end: int
    bi_count: int
    confirmed: bool
    known_index: int | None

@dataclass(frozen=True, slots=True)
class Zhongshu:
    start_index: int
    end_index: int
    zg: float
    zd: float
    gg: float
    dd: float
    segment_start: int
    segment_end: int
    segment_count: int
    relation: ZhongshuRelation
    confirmed: bool
    known_index: int | None

@dataclass(frozen=True, slots=True)
class TrendSpan:
    kind: TrendKind
    start_index: int
    end_index: int
    zhongshu_start: int
    zhongshu_end: int
    zhongshu_count: int
    confirmed: bool
    known_index: int | None

@dataclass(frozen=True, slots=True)
class Divergence:
    index: int
    price: float
    kind: DivergenceKind
    direction: BiDirection
    area_a: float
    area_c: float
    ratio: float
    known_index: int | None

@dataclass(frozen=True, slots=True)
class ChanlunSignal:
    index: int
    price: float
    kind: SignalKind
    source: str
    confirmed: bool
    known_index: int | None

@dataclass(frozen=True, slots=True)
class ChanlunResult:
    bis: tuple[Bi, ...]
    segments: tuple[Segment, ...]
    zhongshus: tuple[Zhongshu, ...]
    trends: tuple[TrendSpan, ...]
    divergences: tuple[Divergence, ...]
    signals: tuple[ChanlunSignal, ...]
    version: str
```

全局不变式：

1. 所有 `index` 为输入序列的 0-based 位置；服务端负责映射为 epoch 秒。
2. `confirmed=True` 的对象一经产出不再改变；只有末笔与未完成线段是 provisional。
3. 只有 confirmed 笔进入线段；只有 confirmed 线段进入中枢/走势/背驰/信号。
4. `confirmed=True` 蕴含 `known_index is not None`。对不可延伸对象（笔/线段/背驰/信号）
   还要求 `known_index >= end_index`；中枢与走势段的 `known_index` 是首次可知时点，
   `end_index` 可随后延伸，允许 `known_index < end_index`。
5. 所有价格与面积必须有限；confirmed 对象中不得出现 NaN/Inf。
6. 扩展未来 K 线不改变已确认对象。例外：中枢的 `end_index` 可以变长、`GG/DD` 可以更新；
   `ZG/ZD/start_index` 与成员线段必须保持不变。

***

## 四、Study / API 契约

### 4.1 StudyKind

- `StudyKind.CHANLUN = "chanlun"`
- 版本：`chanlun-v1`
- 请求沿用现有 `StudySpec`：`{kind, period, atr_multiple}`；不新增参数。
- 服务端与 AlphaTrend/Zigzag 共享 `(period, atr_multiple)` 的 zigzag 缓存。

### 4.2 响应数据集

```json
{
  "key": "chanlun:8:1.000000",
  "kind": "chanlun",
  "period": 8,
  "atr_multiple": 1.0,
  "version": "chanlun-v1",
  "bis": [
    {
      "start_time": 0,
      "end_time": 0,
      "start_price": 0.0,
      "end_price": 0.0,
      "direction": "up",
      "confirmed": true,
      "known_time": 0
    }
  ],
  "segments": [
    {
      "start_time": 0,
      "end_time": 0,
      "start_price": 0.0,
      "end_price": 0.0,
      "direction": "up",
      "bi_count": 3,
      "confirmed": true,
      "known_time": 0
    }
  ],
  "zhongshus": [
    {
      "start_time": 0,
      "end_time": 0,
      "zg": 0.0,
      "zd": 0.0,
      "gg": 0.0,
      "dd": 0.0,
      "segment_count": 3,
      "relation": "none",
      "confirmed": true,
      "known_time": 0
    }
  ],
  "trends": [
    {
      "kind": "down",
      "start_time": 0,
      "end_time": 0,
      "zhongshu_count": 2,
      "confirmed": true,
      "known_time": 0
    }
  ],
  "divergences": [
    {
      "time": 0,
      "price": 0.0,
      "kind": "trend",
      "direction": "down",
      "area_a": 0.0,
      "area_c": 0.0,
      "ratio": 0.0,
      "known_time": 0
    }
  ],
  "signals": [
    {
      "time": 0,
      "price": 0.0,
      "kind": "buy1",
      "source": "divergence",
      "confirmed": true,
      "known_time": 0
    }
  ]
}
```

时间一律 UTC epoch 秒，与现有 study DTO 一致。

### 4.3 前端指标

| 项 | 值 |
| --- | --- |
| `id` | `chanlun` |
| 名称 | 缠论结构 |
| `source` | `study` |
| `studyKind` | `chanlun` |
| `allowMultiple` | `true` |
| `defaultVisible` | `false` |
| 参数 | `period`、`atrMultiple`、`lineWidth`、`showBi`、`showSegments`、`showZhongshu`、`showSignals`、`showDivergence` |

`show*` 是纯展示参数，前端本地生效，不触发重新计算。

渲染口径：

- 笔：细 polyline；末笔 provisional 用虚线。
- 线段：逐段绘制粗 polyline；向上 `#34d399`（绿）、向下 `#fb7185`（玫红）；只画 confirmed 线段。
- 中枢：`[ZD, ZG]` 矩形，`start_time → end_time`；`chanlunLayer.ts` 用 series primitive。
- 买卖点：markers，`B1/S1/B2/S2/B3/S3`；背驰用 `背` 标签。
- 图例读数：最近一笔方向与幅度、最近线段方向与笔数（如 `↑ 19笔`）、最近中枢 `[ZD, ZG]`、最近信号。

> 选区报告里的「Zigzag 折线段」是相邻确认折点构成的腿，不是缠论线段；
> 缠论线段只出现在「缠论结构」指标中。

***

## 五、实现顺序

| 阶段 | 内容 | 完成标志 |
| --- | --- | --- |
| Phase 0 | 本文档 + 01/02/03 同步 | 文档评审通过 |
| Phase 1 | `model.py` + `bi.py` | 笔测试全绿 |
| Phase 2 | `segment.py` | 第一/第二种情况测试全绿 |
| Phase 3 | `zhongshu.py` + `build_trends` | 中枢/走势测试全绿 |
| Phase 4 | `indicators.macd`（迁移既有 `alpha_flip_context.macd_series`）+ `signals.py` | 背驰/买卖点测试全绿 |
| Phase 5 | `server/studies.py` + `schemas.py` | study API 测试全绿 |
| Phase 6 | 前端指标定义 + `chanlunLayer.ts` + 图例 | BTCUSDT 1h/4h 浏览器验收 |
| Phase 7 | 全量 `pytest` / `pyright` / `ruff` + 文档回填 | 三道门禁全绿 |

最高风险点是**线段第二种情况**。先用 067/071/077 的手工笔序列做表驱动测试，再接真实数据；
若无法稳定覆盖，首版只发布第一种情况并明确标注，不静默降级。

***

## 六、测试与验收

### 6.1 测试文件

- `tests/test_chanlun_bi.py`
- `tests/test_chanlun_segment.py`
- `tests/test_chanlun_zhongshu.py`
- `tests/test_chanlun_signals.py`
- `tests/test_chanlun_pipeline.py`
- `tests/test_indicators_macd.py`
- `tests/test_studies.py`（ChanlunStudy 组装）
- `tests/test_server.py`（`/api/studies` chanlun 端到端）

### 6.2 必测场景

| 模块 | 场景 |
| --- | --- |
| 笔 | 正常高低交替；末笔 provisional；`known_index`；单折点/空输入；high≤low 异常腿 → ValueError |
| 线段 | 恰好三笔重叠；三笔无重叠；第一种情况；第二种情况（缺口）；第二种情况无反向分型→不确认；特征序列包含合并；合并元素取实际极值笔；极值守卫（下降段新低/上升段新高使终点延伸，`known_index` 推迟）；末段不输出；`bi_count` 奇数 |
| 中枢 | 恰好三线段重叠；ZG/ZD/GG/DD；延伸；离开；3 买/3 卖；首次回试重回中枢→无信号；两中枢不重叠→趋势；重叠→扩张；空输入 |
| 背驰/买卖点 | A/C 面积比较；C 不创新极值→无背驰；1/2/3 类买卖点；未确认不出信号；重复计算幂等 |
| Study | key 去重；与 zigzag 共享缓存；index→time 映射；版本号；空窗口 |
| MACD | 固定序列的冻结已知值逐位一致；末 200 根与 TA-Lib 相对误差 ≤1e-9；warmup 段不比较 |
| 不重绘 | `chanlun(df[:n])` 与 `chanlun(df[:n+k])` 的所有 confirmed 笔/线段/中枢 ZG-ZD/信号逐项一致；中枢只允许 end 变长与 GG/DD 更新 |

### 6.3 验收命令

```bash
uv run pytest
uv run pyright
uv run ruff check .
```

三道门禁必须全绿。浏览器验收：BTCUSDT 1h/4h 添加「缠论结构」指标，
笔/线段/中枢/买卖点正常显示，显隐开关生效，无 console 错误。

***

## 七、明确不做

1. 不实现 K 线包含关系与分型笔。
2. 默认不启用笔中枢；`build_zhongshus` 保持泛化，后续可用 `basis=bi` 复用。
3. 不做区间套、多级别递归、走势多义性分解。
4. 不产生交易信号，不进入策略注册表、回测、`evidence/`。
5. 不加入“黄白线回拉 0 轴”等未经验证的经验阈值。
6. 不在本指标上调参寻找正期望；任何交易化假设必须重新预注册。

***

## 八、实验原型（未接入）

`analysis/chanlun/fractal_segments.py` 是「全局特征序列 → 顶/底分型 → 连续同类取最低底/
最高顶（同价取较晚）→ 顶底连接」的对比原型，只用于边界比较，不接入 API、策略或前端。
它不做前三笔重叠、奇数笔、三笔破坏校验与缺口确认，因此段数更多、极值更远；一笔成段
暂未处理（当前允许一笔成段，待定）。ETHUSDT 5m 2026-12-05→12-10 对比：

- 正式线段：`12-05 01:55 1357.64 → 12-07 09:30 1518.35`，随后下降到 `12-08 03:05 1423.80`；
- 原型：`12-05 13:05 1243.20 → 12-07 09:30 1518.35`，下降到 `12-09 03:25 1402.65`，
  再上升到 `12-09 15:35 1541.74`。

两边在 09:30 顶一致；原型更接近分型 Zigzag，不能替代正式线段口径。

前端对照 overlay：`frontends/chart/src/fractalSegments.ts` 从 `chanlun` study 的已确认笔本地计算同一套
分型线段，作为「分型线段原型」指标以橙色虚线叠加在主图；不新增 API、不参与正式线段/策略。

## 九、原文依据

| 课号 | 采用内容 |
| --- | --- |
| 062 | 分型/笔/线段基础定义；笔至少一顶一底；线段至少三笔 |
| 063 | 基本概念梳理；笔与线段的从属关系 |
| 065 | 包含关系处理；顶底之间至少一根 K 线；线段前三笔必须重叠；线段被笔破坏的定义 |
| 067 | 特征序列、标准特征序列、缺口、线段终结的两种情况 |
| 071 | 线段划分标准的再分辨 |
| 077 | 笔的唯一划分算法；同性质分型合并；线段必须被线段破坏；第二种情况的第二特征序列不再分情况 |
| 078 | 线段划分的补充说明 |
| 017 | 走势中枢定义；盘整/趋势定义；走势必完美 |
| 020 | 中枢数学表达式 ZG/ZD/GG/DD；延伸/扩张；第三类买卖点定理 |
| 021 | 买卖点分析的完备性 |
| 024/025 | MACD 背驰的 A/B/C 结构与柱面积比较；盘整背驰 |
| 029 | 转折力度与级别 |
| 053 | 三类买卖点的再分辨；级别显微镜原则 |
| 083/084 | 笔-线段-最小中枢的心理意义；理论使用的注意事项 |
| 102 | 再说走势必完美 |
