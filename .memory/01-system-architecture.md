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
| L4.5a 快照 | 把折点/指标/形态折叠成 **as-of 市场状态快照** | `analysis/snapshot.py` |
| L4.5b Setup | 在 as-of 折点上判定可证伪的交易假设（趋势回撤/区间反转/区间突破） | `analysis/setups.py` |
| L4.5c Setup 证据 | setup 样本、方向匹配基线、CI/置换检验/FDR/holdout 与 kill list | `evaluation/setup_*.py` |
| L4.5d 最小指导 | 快照 → `NO_TRADE` + 理由 + 情景树；P1 不产生交易卡 | `analysis/guidance.py` |
| L4.5d 假设注册 | 注册多周期反转假设（H1），记录状态与证据引用 | `analysis/hypotheses.py` |
| L4.5d P3-paper | 把假设意图翻译成纸面交易卡；live 只允许 Tier A/B | `analysis/trade_card.py` |
| L4.6 P4 监控 | 对纸面交易逐根计算 target/stop/timeout 与 MFE/MAE | `analysis/paper_monitor.py` |
| L4.5e 决策日志 | 记录 no-trade/watch/trade 决策、理由与快照哈希 | `analysis/decision_log.py` |
| L4.6 回放审计 | 用未来污染验证快照的 as-of 不变性 | `analysis/replay.py` |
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

### analysis/（L4.5a / L4.5e / L4.6）

P0 只做**事实层**与**审计层**，不产生交易信号、不计算收益、不接前端。

| 模块 | 职责 |
| --- | --- |
| `analysis/snapshot.py` | `prepare_inputs` 组装指标/折点/形态；`build_snapshot` 纯函数，只读 `<= as_of_index`；`snapshot_from_frame` 为线上/回放包装器；`snapshot_to_dict` / `snapshot_hash` 为稳定序列化 |
| `analysis/range.py` | `RangeSpec` / `RangeContext` / `range_context`：区间形状、位置、宽度、边界触碰；snapshot 与 setups 共用 |
| `analysis/setups.py` | `detect_setups`：在单个 as-of 折点上判定 S1/S2/S3，只返回触发；复用 `range_context` |
| `analysis/guidance.py` | `build_guidance`：P1 固定 `no_trade`，输出失败门槛、观察位与上下行情景；不产出交易卡 |
| `analysis/hypotheses.py` | H1/H3 注册表：假设、版本、状态、证据引用；不做触发 |
| `analysis/signal_scan.py` | `scan_signals`：把 S1/S2/S3 与 H3 翻译成统一的 `ChartSignal`，仅供图表标注，不判断好坏 |
| `analysis/zone_entry.py` | `ZoneEntrySpec` / `detect_zone_setups` / `simulate_zone_trade`：4h 多头下的 1h 回调区间入场，纯函数、只看已收盘 |
| `analysis/trade_card.py` | `build_trade_card`：TradeIntent → paper/live 交易卡；live 需要 Tier A/B |
| `analysis/paper_monitor.py` | 逐根模拟纸面交易，输出 outcome / R / MFE / MAE |
| `analysis/cases.py` | ETH 2026-10-27 case_study fixture；只生成 paper 卡 |
| `analysis/replay.py` | `poison_future` 污染未来 K 线；`assert_asof_invariance` 对全历史输入做逐点审计 |
| `analysis/decision_log.py` | `DecisionRecord` 与 append-only JSONL 日志；记录 `action / reason / snapshot_hash / evidence_refs` |

- `build_snapshot` 不 import `evaluation/` 或 `server/`；`analysis` 可依赖 L1/L3/L4a，但不得反向被 L1~L4a 依赖。
- `as_of_index` 是**最后一根已收盘 K 线**的下标。线上取 `len(df) - 2`；回放取任意历史下标。
- P0 只收 confirmed 折点，且必须 `confirm_index <= as_of_index`；未确认折点的价格可能被
  未来 K 线改写，不作为快照事实。
- 形态只保留 confirmed 且 `confirmed_at_index <= as_of_index`，并受 `pattern_max_age_bars`
  限制；forming 不进入 P0。
- P1 的 `Guidance.action` 恒为 `no_trade`：没有通过证据闸门的 setup，任何“买入/卖出”
  都是叙事而不是证据。`watch` / `trade` 只为后续阶段保留。
- `NO_TRADE` 必须给出理由：`no_validated_setup` 始终存在，其余按数据质量、结构是否
  可判、关键位是否可得追加。
- 情景树只描述“若价格触及某关键位，结构判断如何变化”，不写“建议在 X 买入”。
- `snapshot_to_dict` 是稳定契约，字段增删必须提升 `SnapshotSpec.version`；`snapshot_hash` 只对规范化 JSON 取 SHA-256。
- P2 的 setup 只做**离线证据**：`detect_setups` 只给触发，`evaluation/setup_samples.py` 才给收益；
  两者不得互相 import 反向逻辑。
- Setup 的基线必须是**同方向、同折点类型**的全部已判定 episode；没有方向匹配基线的 lift 不算证据。
- `evidence/setup_evidence.json` 是 P2 的唯一结论文件；没有 Tier A/B setup 时，
  P3-live 不得开始；P3-paper 只用于流程验证与 case fixture。

### evaluation/setup_*（L4.5c）

| 模块 | 职责 |
| --- | --- |
| `setup_samples.py` | 遍历已确认折点，调用 `detect_setups`，生成 `SetupSample` 与方向匹配基线 |
| `setup_report.py` | 读取 `.data/*.parquet`，计算分布/CI/lift/p/FDR/train-holdout/符号一致性，写 `evidence/setup_evidence.json` |
| `setup_registry.py` | 只做 Tier 判定与 BH-FDR；统计量由 `setup_report.py` 提供 |
| `range_ablation.py` | S2/S3 × range shape × location 的探索性分层报告；不改变 Tier/live |
| `playbook.py` | 假设说明书：把注册规则翻译成入场/出场/失效文本；参数读自 `setup-v1` / `zone-entry-v1` 常量或证据 `extras.params` |
| `samples.py` | 逐笔样本：`SampleRecord` + JSONL 读写 + 诊断视图计数；只描述当时发生了什么 |

P2 不接 `/api/analysis`、不改前端；它只回答“哪些 setup 有资格进入 P3”。

### evaluation/evidence.py（L4.5c 统一证据）

- `EvidenceTier` 是唯一结论词表（`REGISTERED/A/B/C/REJECTED/INSUFFICIENT`），
  `SetupTier` 与 `HypothesisStatus` 已删除，映射集中在一处。
- `EvidenceRecord` 是跨家族共用的一行证据；家族差异只能进 `extras`。
- `save_records` / `load_records` 负责带 `schema_version` 的稳定 JSON；
  `spec_hash_of` 对规范化 spec 取哈希。
- 本模块不 import 行情、指标或 server；只做数据契约。

### evaluation/ledger.py（L4.5c 试验台账）

- `TrialRecord` + `TrialLedger`：append-only `evidence/trials.jsonl`。
- `attempts()` 用 distinct `spec_hash` 计数，作为 FDR 的全局 M；`family_attempts()`
  供预算闸门使用。
- `guard_new_attempt()`：超出 family 预算的新 spec 直接抛错，防止自动化把搜索预算
  无限摊薄。
- `near_duplicates()`：按数值参数相对距离识别“只改了参数”的变体，只提示，不改 M。
- 台账只写不读回证据；证据细节仍以 `evidence/*.json` 为准。

### evaluation/spec.py + generator.py（假设生成，L4.5c）

- `HypothesisSpec` 是声明式规则（context / trigger / exit / direction / params），
  可序列化、可哈希、不含代码分支。
- `enumerate_specs` 只做笛卡尔积与去重；`apply_priors` 在跑数据前剔除不可能通过的
  组合（样本可达、成本可达、结构互斥）；`plan_batch` 与台账对齐，产出本批要跑的 spec。
- 生成器不计算收益、不写证据；它只把候选交给 `generic_runner`，由后者复用 Episode
  与 stats。

### P3-paper / P4

- ETH 2026-10-27 的案例是 **case_study fixture**，不是 P2 证据；它的 `evidence_tier` 为
  `INSUFFICIENT`，只能生成 `mode=paper` 的交易卡。
- `TradeCard` 的 live 分支由 `evidence_tier ∈ {A, B}` 硬门禁；P2 当前无 A/B，因此
  `/api/analysis` 仍只输出 `no_trade`。
- P4 的 `paper_monitor` 只消费交易卡与后续 K 线，不依赖证据层；它的输出用于观察
  fill/MFE/MAE/漂移，不构成 live 授权。
- 案例 fixture 放在 `analysis/cases.py`，不写进 `evaluation/` 的统计样本；否则会把
  “已经走出来的样本”混进证据。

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
| `binance.py` | Binance 公共 REST 行情拉取与解析：显式指定 `Market`（现货 / U 本位合约），`fetch_ohlcv` 缺省自动先现货后合约，`fetch_klines_range` 按闭区间分页（单页 ≤1000），统一抛 `BinanceError` |
| `cache.py` | 进程内 TTL 缓存 `TtlCache`：过期判断、容量上限、同 key 单飞（并发只允许一个调用者执行工厂），时钟可注入 |
| `keepalive.py` | 连接保活 `ConnectionKeepalive`：活跃期内每 4 秒 ping，`idle_timeout` 后自动停；时钟与 ping 可注入 |
| `klines_store.py` | 磁盘缓存 `KlineStore`：`.data/klines/{market}/{symbol}_{interval}.parquet`，只存已收盘 K 线，按相邻间距判定缺口，记录头部核实下界 |
| `quotes.py` | 行情读取编排 `load_ohlcv`：内存 → 磁盘 → 缺口补拉，缓存键为 `(symbol, interval, limit, market)` |
| `schemas.py` | API 层 Pydantic DTO（Bar / AlphaPoint / Pivot / Pattern / ChartResponse / AnalysisResponse / 研究面 DTO） |
| `app.py` | FastAPI 应用，`GET /api/chart`、`GET /api/analysis` 与研究面三个只读端点，参数校验 + 上游异常转 502 |
| `research.py` | 只读 `evidence/*.json`、`trials.jsonl` 与 `evidence/samples/*.jsonl`；整理看板/台账/样本，并按样本切行情窗口；不做统计 |

只读公开行情接口，不需要 API Key。行情源可替换：`app` 通过模块级 `load_ohlcv`
取行情，测试用 monkeypatch 注入假数据，不触网。

**行情读取三层**（`quotes.load_ohlcv`）：

1. 内存 `TtlCache`：键 `(symbol, interval, limit, market)`，10 秒；吸收突发与并行请求。
2. 磁盘 `KlineStore`：只存已收盘 K 线（`open_time + step <= now`），未收盘的当前 bar
   只存在于内存与响应中，绝不落盘。
3. Binance：只补缺口。覆盖不用 `min/max`，而是扫描相邻 `time` 的间距——`diff > step`
   即中间缺 `[prev+step, next-step]`。头部缺口可能是交易对上市前本无数据，故记录
   `earliest_verified`，核实一次后不再重复请求。

稳态成本：磁盘已覆盖窗口时，每次请求只拉 2 根（最后一根已收盘 + 当前未收盘），
而不是每次 500/1000 根。补拉后二次校验仍缺 → 502，不返回带洞数据；显式 `market`
时尾部请求失败且磁盘完整，降级为纯缓存响应。并发补拉按 `(market, symbol, interval)`
用 `KlineStore.session()` 串行化（单进程假设，多 worker 可能重复拉取但不会写坏文件）。

连接保活：Binance 前置 nginx 空闲约 5 秒即断开 keep-alive，而内存 TTL 是 10 秒，
不做保活时几乎每次缓存过期都要重做 DNS+TCP+TLS（实测 700–1400ms）。应用 lifespan 启动
`ConnectionKeepalive`，每 4 秒 ping 一次最近使用的市场；5 分钟无请求后停止 ping，
连接自然回收，下一次请求重新登记。请求路径仍复用进程级 `shared_client()` 连接池。

### web/

Vite + TypeScript 多页应用（`index.html` 图表页 + `research.html` 研究页），
`lightweight-charts` v5 渲染图表页：

- 主图：K 线
- 叠加：AlphaTrend 棘轮线（`alpha_value`）、zigzag 折线（折点连线）
- 折点：series markers，已确认/未确认用不同颜色
- 侧栏：「决策 / 形态」两个标签。决策面展示 `no_trade`、结构/regime、关键位、理由与
  情景；形态列表支持名称搜索与点击跳转，叠加区间高亮（series primitive）、
  颈线/上下轨（LineSeries）、关键点 marker
- 数据：`/api/chart` 与 `/api/analysis` 并行请求；图表失败才整体报错，分析失败只把
  决策面置为错误态，不影响图表与形态列表
- 控件：symbol、interval、加载按钮
- 图表右下角「回到最新」按钮：横向跳回最新 K 线（不改缩放），最新 K 线已在视口内时隐藏
- 研究页：只读假设看板、CI、train/holdout、分品种与台账流；按状态排序，不按均值；
  空态给出生成命令；不参与任何交易决策
- 样本视图：诊断筛选 → 样本列表 → 单个样本的 K 线窗口（入场/止损/目标、持仓区间、
  出场后遮罩、只看入场前）；键盘 ↑/↓ 切换样本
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
analysis/range.py ──→ 无（纯 range 分类）
analysis/snapshot.py ──→ zigzag.py + atr.py + patterns.py + analysis/range.py
analysis/setups.py ──→ analysis/snapshot.py + analysis/range.py
analysis/guidance.py ──→ analysis/snapshot.py
analysis/hypotheses.py ──→ 无（纯注册表）
analysis/zone_entry.py ──→ atr.py（纯核心；HTF 掩码由调用方传入）
analysis/trade_card.py ──→ analysis/hypotheses.py
analysis/paper_monitor.py ──→ analysis/trade_card.py
analysis/cases.py ──→ analysis/hypotheses.py + analysis/trade_card.py
analysis/replay.py ──→ analysis/snapshot.py
analysis/decision_log.py ──→ analysis/snapshot.py
evaluation/zone_entry_report.py ──→ analysis/zone_entry.py + evaluation/stats.py
evaluation/setup_samples.py ──→ analysis/setups.py + evaluation/episodes.py
evaluation/setup_report.py ──→ evaluation/setup_samples.py + evaluation/setup_registry.py + evaluation/stats.py
evaluation/range_ablation.py ──→ evaluation/setup_samples.py + evaluation/stats.py
server/app.py ──→ analysis/snapshot.py + analysis/guidance.py
legs.py ──→ structure.py ──→ L4b
```

反向依赖被禁止：L1/L2 不得 import zigzag，L1~L3.6 不得 import L4 与 server；
`analysis/` 不得被 L1~L4c 依赖，也不得 import `server/`；P0 的 `analysis/` 不 import
`evaluation/`，证据闸门接入是后续阶段的事。唯一例外：L4.5c setup 证据
（`evaluation/setup_*.py`）可消费 `analysis/setups.py`，因为证据层的职责就是验证 setup；
`analysis/setups.py` 不得反向 import `evaluation/`。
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

OHLCV + pivots + atr + ema + alpha + patterns
  └─ build_snapshot(as_of_index) ──→ MarketSnapshot
        ├─ build_guidance ──→ Guidance（P1 恒 no_trade）
        ├─ snapshot_to_dict / snapshot_hash ──→ DecisionRecord ──→ JSONL 日志
        └─ replay.assert_asof_invariance（全历史输入 + 未来污染）

server/app.py ──→ fetch_ohlcv ──→ snapshot_from_frame ──→ build_guidance
                                   └─→ GET /api/analysis（snapshot + guidance）

offline P2：
OHLCV + pivots + atr + ema
  └─ for each confirmed pivot: detect_setups(as_of=confirm_index)
        └─ SetupTrigger ──→ build_episode(direction) ──→ SetupSample
              └─ setup_r vs 同方向/同 pivot_kind 基线 → stats → setup_evidence.json
```

P0 只有事实快照与日志；`MarketSnapshot` 不计算 R、不产出 setup、不做入场判断。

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
- `MarketSnapshot` 的 as-of 边界是 `as_of_index`（最后一根已收盘 K 线）。任何字段
  在 `as_of_index` 处都必须与“把未来 K 线替换成极端值”后的结果完全一致；这条由
  `analysis/replay.py` 的逐点审计强制。
