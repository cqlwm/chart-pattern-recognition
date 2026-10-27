# 系统架构

## 定位

以 OHLCV K 线 DataFrame 为输入的技术分析指标库：产出可绘制曲线、交易信号与价格结构折点，
为后续形态识别提供结构化输入。

## 分层

| 层级 | 职责 | 实现 |
| --- | --- | --- |
| L0 输入 | OHLCV 行情（high/low/close/volume 必填，datetime 可选） | 调用方 DataFrame |
| L1 指标 | 波动率自适应趋势线与方向状态 | `alpha_trend_indicator.py` |
| L2 信号 | 单仓持仓状态机 entry/exit | `alpha_trend_indicator_v2.py`（遗留，无生产引用） |
| L3 结构 | 趋势段 → zigzag 折点 | `zigzag.py` |
| L3.5 腿 | 折点 → 量化腿（过滤、合并、ATR 归一化） | `legs.py`（规划中） |
| L3.6 编码 | 腿序列 → 结构窗口（特征向量 + 符号串） | `structure.py`（规划中） |
| L4.0 评估 | 段 → Episode（三重屏障、MFE/MAE、regime），基线、lift、闸门 | `evaluation/` |
| L4a 规则形态 | 基于折点 + ATR + 收盘价的确定性几何谓词（头肩/双顶/三角/楔形） | `patterns.py` |
| L4b 相似性 | 结构窗口 → kNN 历史类比与概率输出，需要语料库 | —（规划中） |
| L4c 交易计划 | 形态 + 入场决策 → 结构止损、分层止盈、跟踪退出与成交模拟 | `entries.py`、`exits.py` |
| L5 展示 | 行情获取、HTTP API、图表页面 | `server/`、`web/` |

## 模块职责

### legs.py（L3.5，规划中）

- `build_legs(pivots, atr, spec) -> list[Leg]`
  纯函数核心：只吃折点与 ATR 数组。负责最小腿长过滤、小腿合并、ATR 归一化。
- ATR 由调用方传入；计算放在 `atr.py`（叶子工具），`legs.py` 与 `evaluation/` 共用它。

腿是形态识别与相似性匹配的原子单位；`zigzag.py` 保持"只找折点"的单一职责，不塞过滤开关。

### structure.py（L3.6，规划中）

- `encode_window(pivots, legs, atr, spec) -> StructureWindow | None`
  纯函数：把最近 N 条腿编码成定长特征向量 + 离散符号串。
- 是 L4b 相似性编码的契约；L4a 规则形态不经过此层（见下）。

### patterns.py（L4a）

`detect_patterns(pivots, atr, close, *, settled_index, spec) -> list[PatternMatch]`

- 纯函数：只读折点、ATR 与收盘价，不 import 指标层、`legs.py`、`structure.py`、
  `evaluation/` 或 `server/`。
- 直接消费**原始折点窗口**（3 / 5 / 6 个折点），不做腿合并：头肩的肩、颈线第二触点
  需要精确保留；末折点未确认时仍可作为「形成中」形态的候选顶点。
- 噪声用**谓词**过滤：窗口内每条腿必须满足 `min_leg_bars` 与 `min_leg_atr`，
  否则整窗丢弃。这与 `legs.py` 的合并算法是两种语义，不得复用。
- 只负责标注，不产出交易信号；所有时点判断使用 `confirm_index` 与 `settled_index`。

### entries.py（L4c 入场）

`build_entry_plan(pattern, bars, atr, pivots, alpha_value, trend, is_breakout, mode, spec)
-> EntryPlan | None`

- 五种入场：突破、颈线回抽、回抽后延续、AlphaTrend 回抽、AlphaTrend 回落。
- 纯函数：只吃形态与行情数组；不 import `server/`、`evaluation/`。
- 只返回已触发的入场；未触发返回 `None`，调用方用 `None` 计 fill rate。
- 所有入场必须发生在 `pattern.confirmed_at_index` 之后；回抽/延续只用已收盘 K 线。

### exits.py（L4c 出场）

`build_exit_plan(pattern, bars, atr, pivots, alpha_value, spec, entry_index=...) -> ExitPlan | None`
与 `simulate_exit(plan, bars, ...) -> TradeResult`

- 纯函数：只吃形态、行情数组、ATR、折点与 AlphaTrend 数组；不 import `server/`、
  `evaluation/` 或指标层。
- 形态只提供结构，退出层负责：结构止损（颈线 + ATR 下限、AlphaTrend 线、回抽高低点）、
  最近前低/前高的 TP1、下一结构位或 ATR 的 TP2、剩余仓位跟踪退出。
- `entry_index` 可覆盖默认的 `pattern.confirmed_at_index`，供回抽/延续入场使用；
  不得早于形态确认点。
- 支持分层成交（TP1/TP2/runner）、保本移动、同根停损优先；输出 `TradeResult` 供评估层聚合。
- 不产出交易信号；所有已知价位必须来自入场前已确认的折点或入场时已知的 AlphaTrend 值。

### atr.py（叶子工具）

`atr_series(high, low, close, period=8) -> NDArray[np.float64]`，只封装第三方 `ta`。
指标层不输出 ATR，但归一化与止损距离都需要它；放在叶子位置让 L3.5 与 L4.0 共用，
避免二者互相依赖，也避免各写一份。

### pipeline.py（拼装层）

`build_dataset(df, symbol, interval, *, atr_multiple, period, episode_config) -> EvaluationDataset`
把 `zigzag_indicator → atr_series → build_episodes` 串成一次调用，返回行情副本、折点、
ATR 与 Episode 列表。**只拼装，不重复任何一层逻辑**；回测、报告、组合统计都从这里取输入。

### evaluation/（L4.0）

| 模块 | 职责 |
| --- | --- |
| `episodes.py` | 段 → Episode 表；纯函数，输入 df + pivots + atr |
| `stats.py` | 分布 / bootstrap CI / lift / 置换检验；纯函数，只吃浮点序列 |
| `history.py` | 分页拉取 + parquet 缓存；唯一有 IO 的模块，可 import `server.binance` |

### alpha_trend_indicator.py（L1，项目自有）

`alpha_trend_indicator(df, atr_multiple=1.0, period=8) -> DataFrame`

- 计算 ATR 通道、MFI、棘轮趋势线，只输出 `alpha_value / trend / is_breakout`。
- 前 `period` 根为 NaN，`trend` 符号即方向，`is_breakout` 标记方向翻转根。
- **不产出任何交易信号**，不感知 zigzag。这是 L1 的唯一事实来源。

### alpha_trend_indicator_v2.py（L2 遗留）

`alpha_trend_indicator(df, atr_multiple=1.0, period=8, htf_df=None, use_alpha_take_profit=True) -> DataFrame`

- L1 部分与 `alpha_trend_indicator.py` 逐字相同，额外输出
  `ema200 / long_entry / long_exit / short_entry / short_exit`，以及
  `long_entry_event / short_entry_event`（突破 + 门禁的独立事件，不含持仓过滤）。
- 来源是外部拷贝，其状态机允许同时持有多空，与"单仓模型"的注释矛盾。
- **生产代码已无引用**，仅 `tests/test_signals.py` 还在验证它。评估层改成
  "纯结构 + 屏障"后，该模块与其测试应整体删除。禁止新增任何依赖。

### zigzag.py

- `build_zigzag(high, low, trend, is_breakout, datetimes=None) -> list[ZigzagPivot]`
  纯函数核心：只吃数组，不依赖 AlphaTrend 计算过程。
- `zigzag_indicator(df, atr_multiple=1.0, period=8) -> ZigzagResult`
  包装器：调用 `alpha_trend_indicator`，在副本上追加 `zigzag` 折线列，并返回折点列表。

### server/

| 模块 | 职责 |
| --- | --- |
| `binance.py` | Binance 公共 REST 行情拉取与解析：显式指定 `Market`（现货 / U 本位合约），`fetch_ohlcv` 缺省自动先现货后合约，统一抛 `BinanceError` |
| `schemas.py` | API 层 Pydantic DTO（Bar / AlphaPoint / Pivot / Pattern / ChartResponse） |
| `app.py` | FastAPI 应用，`GET /api/chart`，参数校验 + 上游异常转 502 |

只读公开行情接口，不需要 API Key。行情源可替换：`app` 通过模块级 `fetch_ohlcv`
调用，测试用 monkeypatch 注入假数据，不触网。

### web/

Vite + TypeScript 单页应用，`lightweight-charts` v5 渲染：

- 主图：K 线
- 叠加：AlphaTrend 棘轮线（`alpha_value`）、zigzag 折线（折点连线）
- 折点：series markers，已确认/未确认用不同颜色
- 形态：右侧列表（名称搜索）+ 点击跳转；叠加区间高亮（series primitive）、
  颈线/上下轨（LineSeries）、关键点 marker
- 控件：symbol、interval、加载按钮
- 图表右下角「回到最新」按钮：横向跳回最新 K 线（不改缩放），最新 K 线已在视口内时隐藏
- 本地缓存（localStorage，`web/src/prefs.ts`）：上次的 symbol/interval；按
  `symbol:interval` 分别保存时间轴视图（barSpacing + rightOffset），刷新、点加载、
  切换周期后都回到各自的缩放与横向位置。缓存不可用时静默降级
- API 通过 Vite `server.proxy` / `preview.proxy` 转发到 `127.0.0.1:8000`，不引入 CORS

## 依赖方向

```
web (TypeScript) ──HTTP──→ server/app.py ──→ patterns.py ──→ zigzag.py ──→ alpha_trend_indicator.py
                                  │                                │
                                  └──→ atr.py ─────────────────────┘

patterns.py ──→ entries.py ──→ exits.py ──→ evaluation/entry_exit_matrix.py
                              └──→ evaluation/pattern_exits.py（单入场 × 多出场）
pipeline.py ──→ zigzag.py + atr.py + evaluation/episodes.py
legs.py ──→ structure.py ──→ L4b
```

反向依赖被禁止：L1/L2 不得 import zigzag，L1~L3.6 不得 import L4 与 server；
`legs.py` / `structure.py` 不得 import 指标层（ATR 由调用方传入）。
`patterns.py` 只依赖 `zigzag` 的值对象、numpy 与标准库，不得 import `legs.py` /
`structure.py` / `evaluation/` / `server/`。
`exits.py` 依赖 `patterns.py` 的值对象与 numpy，不得 import `server/` 或 `evaluation/`。
`entries.py` 依赖 `patterns.py` 与 numpy，`exits.py` 可被 `entries.py` 的评估引用；
反向依赖仍被禁止。

唯一例外：`evaluation/history.py` 可 import `server.binance`（行情客户端），避免 HTTP
客户端两份实现；但评估层不得 import `server.app`，L4a / L4b 不得 import `evaluation`——
模式只能给已算好的 Episode 打标签，不能参与收益计算。

## 数据流

```
OHLCV df
  └─ alpha_trend_indicator（简化版，L1）
       ├─ alpha_value ──┐
       ├─ trend ────────┤
       └─ is_breakout ──┤
                        └─ build_zigzag(high, low, trend, is_breakout)
                              └─ list[ZigzagPivot]（含 confirm_index）
                                    ├─ DataFrame.zigzag 折线列
                                    ├─ detect_patterns(pivots, atr, close)
                                    │     └─ list[PatternMatch]（L4a，含 forming）
                                    │           ├─ /api/chart → web 图表 + 形态列表
                                    │           └─ build_entry_plan
                                    │                 └─ EntryPlan（L4c，五种入场）
                                    │                       └─ build_exit_plan + simulate_exit
                                    │                             └─ TradeResult（分层成交）
                                    │                                   └─ evaluation/entry_exit_matrix.py
                                    └─ build_legs(pivots, atr, spec)
                                          └─ list[Leg]
                                                └─ encode_window(pivots, legs, atr, spec)
                                                      └─ StructureWindow | None
                                                            └─ L4b 相似性引擎

Binance REST ──→ fetch_ohlcv ──→ zigzag_indicator + atr_series
                                 └─→ /api/chart（bars / pivots / patterns）──→ web 图表 + 形态列表
```

`atr` 是独立数组（`atr_series` 计算），与行情等长、同下标对齐；ATR 内部虽由 AlphaTrend
计算，但不作为列输出。L4a 与 L3.5 都只依赖传入的 ATR 数组，不依赖该实现细节。

## 运行形态

```
uv run uvicorn chart_pattern_recognition.server.app:app --port 8000   # 后端
cd web && npm run dev                                                 # 前端 5173，/api 代理到 8000
```

页面不直接访问 Binance：所有行情与指标计算都在 Python 侧完成，前端只消费 JSON。

## 性能与约束

- L1、L3、L3.5 均为 O(n) 单次扫描，无嵌套回溯；小腿合并用待定槽位累积，摊还 O(n)。
- L4a 对每个折点窗口做常数次比较，单类形态 O(P)，7 个方向变体合计 O(P)，P 为折点数。
- 任何指标都不读取未来数据。zigzag 的最后一段是**临时**折点，其确认依赖下一段的
  `is_breakout`，见 `02-domain-model.md`。
- 时点口径统一：折点的 `index` 是价格极值位置，`confirm_index` 是可知位置，两者不等。
  任何"当时能看到什么"的判断一律用 `confirm_index`；形态的 `confirmed_at_index` 取
  `max(突破根, 窗口内最大 confirm_index)`，且不晚于 `settled_index`。
- `settled_index = len(bars) - 2`：最后一根 K 线通常未收盘，指标、形态与突破判定
  一律只用到 `settled_index`。
