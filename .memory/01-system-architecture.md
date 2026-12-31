# 系统架构

> 先读 `.memory/47-system-book.md`（总纲：结论、分层现状、下一步）；本文只写模块与代码入口。

## 定位

以 OHLCV K 线 DataFrame 为输入的技术分析指标库：产出可绘制曲线、交易信号与价格结构折点，
为后续形态识别提供结构化输入。

## 分层

| 层级 | 职责 | 实现 |
| --- | --- | --- |
| L0 输入 | OHLCV 行情（high/low/close/volume 必填，datetime 可选） | 调用方 DataFrame |
| L0.1 数据探测 | 只读探测 Binance 衍生品端点：可用性、时间范围、字段、鉴权；不写行情库 | `pipelines/data_probe.py` |
| L0.2 行情基础设施 | Binance 公共行情客户端、K 线 parquet 缓存、TTL 缓存、连接保活与市值快照；领域层唯一行情入口 | `market/`（`binance.py`、`quotes.py`、`klines_store.py`、`cache.py`、`keepalive.py`、`market_cap.py`） |
| L0.3 宇宙普查 | `exchangeInfo` + `ticker/24hr` → 合约目录/类别/上市日/状态/流动性；与本地缓存/市值/盘口 join，按市值分层输出覆盖与成本事实 | `derivatives/universe.py`、`evaluation/universe_census_report.py`、`evaluation/market_cap_census_report.py` |
| L0.4 标的池筛选 | 可交易性 → 流动性下限 → 容量上限 → 竞争密度（点差）四层漏斗；每个拒绝都记录原因，结果按成交额降序 | `derivatives/liquidity_screen.py` |
| L1 指标 | 波动率自适应趋势线与方向状态 | `core/alpha_trend_indicator.py` |
| L2 信号 | 单仓持仓状态机 entry/exit（含门禁与止盈止损） | `strategy/`（`SignalFrame` + 引擎持仓策略） |
| L3 结构 | 趋势段 → zigzag 折点 | `core/zigzag.py` |
| L3.4 市场结构框架 | MSF v1：折点/原始笔/三笔结构/重叠/破坏的术语、因果与级别 | `.memory/34-market-structure-framework.md` |
| L3.5 量化腿 | 折点 → 量化腿（过滤、合并、ATR 归一化）；不是 MSF 的原始笔 | `legs.py`（规划中） |
| L3.5b 市场结构对象 | MSF：原始笔 / 三笔结构 / 重叠区 / 结构突破；全部带 `known_at` | `analysis/market_structure.py` |
| L3.6 编码 | 腿序列 → 结构窗口（特征向量 + 符号串）；不是 MSF 的三笔结构 | `structure.py`（规划中） |
| L3.7 趋势K线 | AlphaTrend 翻转切段 → 每段聚合为一根 OHLCV；仅展示事实 | `core/trend_bars.py` |
| L4.0 评估 | 段 → Episode（三重屏障、MFE/MAE、regime），基线、lift、闸门；公共契约在 `research/`，研究脚本与报告在 `evaluation/` | `research/`、`evaluation/` |
| L4a 规则形态 | 基于折点 + ATR + 收盘价的确定性几何谓词（头肩/双顶/三角/楔形） | `core/patterns.py` |
| L4b 相似性 | 结构窗口 → kNN 历史类比与概率输出，需要语料库 | —（规划中） |
| L4c 交易计划 | 形态 + 入场决策 → 结构止损、分层止盈、跟踪退出与成交模拟 | `core/entries.py`、`core/exits.py` |
| L4d 贝叶斯前向 | 低频策略的三态判定：怀疑先验 + 每笔净 R 更新 `P(μ>0)`；`confirm/observe/reject`，替代固定 n 门槛 | `evaluation/bayes_forward.py` |
| L4.5a 快照 | 把折点/指标/形态折叠成 **as-of 市场状态快照** | `analysis/snapshot.py` |
| L4.5b Setup | 在 as-of 折点上判定可证伪的交易假设（趋势回撤/区间反转/区间突破） | `analysis/setups.py` |
| L4.5b 摆动点 | 5 根分形高低点，`confirm_index` 决定可知时刻；SMC 结构事实 | `analysis/swings.py` |
| L4.5b 结构事件 | 已确认摆动点的收盘突破；BOS/CHoCH 状态机，`level_confirm_index < break_index` | `analysis/structure_events.py` |
| L4.5b Zigzag 结构突破 | AlphaTrend 折点的收盘突破；只留最近高/低点、level 消费、破位距离/确认滞后/结构止损 | `analysis/structure_breakout.py` |
| L4.5b 结构健康度 | 笔被反向段侵蚀的状态分级：比例阈值 × ATR 幅度门槛；输出状态不输出信号 | `analysis/structure_health.py` |
| L4.5b 缠论结构 | AlphaTrend 腿作为笔 → 特征序列线段 → 线段中枢 → 走势/背驰/三类买卖点；全部带 `known_index`，只做结构标注 | `analysis/chanlun/` |
| L4.5b 成交区间 | 最近确认高/低点构成的 dealing range；premium / discount / equilibrium | `analysis/dealing_range.py` |
| L4.5b 流动性池 | 未扫摆动点 + 等高等低聚类；只做标注，不参与目标选择 | `analysis/liquidity.py` |
| L4.5b 流动性扫单 | 摆动点被插针突破后收盘收回；止损放扫针外侧，预注册假设 `SMC1` | `analysis/liquidity_sweep.py` |
| L4.5b LTH 折点 | 价格-only ATR ZigZag：回撤 `k×ATR` 且 close 确认；严格交替，用于老流动性尺度检验 | `analysis/price_zigzag.py` |
| L4.5b 订单块回踩 | 位移腿里最后一根反向 K 线，回踩区间入场；预注册假设 `SMC2` | `analysis/order_block.py` |
| L4.5b 背离 | 价格-only 折点上相邻同类折点的价格/振荡器关系；隐藏=延续、常规=反转；同几何对照；预注册假设 `H-DIVERGENCE-001/002` | `analysis/divergence.py` |
| L4.5b FVG | 三根无重叠缺口 + 收盘失效 + 年龄 + HTF/LTF 因果映射；只做结构事实 | `analysis/fvg.py` |
| L4.5b 趋势通道 | 最近两个已确认高点/低点的线性通道 + 顺势收盘破线标记；仅图表事实 | `analysis/trend_channel.py` |
| L4.5b 收敛内破 | 外层上升笔 + 递减高点/递增低点的收敛结构 + 跌破最近内部低点但守住外层低点的终低点；仅结构事实 | `analysis/convergent_spring.py` |
| L4.5b 区间收敛 | 已确认 zigzag 折点的 4 点预警 / 6 点确认对称三角、绝对时间边界、顶点到期与收盘突破；仅结构事实，不产生交易信号 | `analysis/convergence.py` |
| L5.2 收敛扫描 | 按 bar 收盘对齐的 tick 调度：选品、增量拉取、结构判定、候选与事件落 SQLite；不阻塞 API | `pipelines/convergence_jobs.py`、`analysis/convergence_store.py` |
| L4.5b 屏障模拟 | 入场/止损/目标 + 时间屏障的逐根成交模拟（R 按真实风险归一） | `analysis/barriers.py` |
| L4.5b 开盘区间突破 | 按会话时区构造 60 分钟开盘区间、首笔收盘突破与对侧区间止损；只做执行层事实与成交模拟 | `analysis/session_range.py` |
| L4.5c Setup 证据 | setup 样本、方向匹配基线、CI/置换检验/FDR/holdout 与 kill list | `evaluation/setup_*.py` |
| L4.5c 结构突破事件表 | Zigzag BOS/CHoCH × ATR 屏障 × 随机/flip 对照 × 分年/破位距离分层；block CI | `evaluation/structure_breakout_report.py` |
| L4.5c MSF 突破事件表 | 三笔结构 trend/range/counter × 同口径屏障 × 随机/flip 对照 × 预注册 7 条主判据 | `evaluation/msf_break_report.py` |
| L4.5c MSF 增量检验 | 以 level BOS 为基线、MSF trend 为条件；层内置换 + 时间块 bootstrap + 三态预注册 | `evaluation/msf_incremental_report.py` |
| L4.5c 回抽入场检验 | level 破位后的回抽守住 vs 破位收盘；同出场配对 + 符号翻转/块 bootstrap + 双三态 | `evaluation/retest_report.py` |
| L4.5c 压缩增量检验 | 破位前 10/40 区间宽度比 × tight/loose；分层标签置换 + 时间块 bootstrap + 双三态 | `evaluation/compression_report.py` |
| L4.5c BOS 方向审计 | 4h level BOS 多空拆分；多头/空头各自 6 条判据 + 时间块 bootstrap + 四态 | `evaluation/level_bos_direction_report.py` |
| L4.5c 永续资金费审计 | USDT-M 4h BOS 多空 × 毛利/手续费/真实资金费/净 R；覆盖门槛 + 6 条判据 | `evaluation/perp_bos_funding_report.py` |
| L4.5c 永续 BOS 独立品种复核 | 冻结 40 号规则搬到 19 个未参与品种（2023-11 → 2026-10）；6 条判据 + 三态（SURVIVES/FAILS/INCONCLUSIVE），M=1；结果 INCONCLUSIVE | `evaluation/perp_bos_indep_report.py` |
| L4.5c 前向 paper 台账 | 冻结后只记录新信号；已收盘 4h bar、1 ATR/2 ATR/60 根、真实资金费；JSONL 追加与幂等 | `research/perp_bos_forward.py` |
| L4.5c 扫单证据 | 8 品种 1h/4h × 三档 target × 同几何对照组；写 `evidence/liquidity_sweep.json` | `evaluation/liquidity_sweep_report.py` |
| L4.5c 订单块证据 | 8 品种 1h/4h × pool/2R × 同腿同色对照；写 `evidence/order_block.json` | `evaluation/order_block_report.py` |
| L4.5c 逐笔复盘 | 读样本与行情，重算入场前后结构、核对规则、归因盈亏，写 `.data/trade-review/` | `evaluation/trade_review.py` |
| L4.5c 出场对照 | 同一入场 × 多套止盈止损的诊断对照；不写证据、不改 Tier | `evaluation/exit_variants.py` |
| L4.5c 成本前沿 | 同一入场 × 止损宽度 × 盈亏比，毛/成本/净 R 曲面；描述性、无 p 值、不进台账 | `evaluation/cost_frontier.py` |
| L4.5c 形态共振 | S3 样本 × 触发根同向已确认形态；诊断 n/均值/train-holdout，n<30 标 INSUFFICIENT | `evaluation/pattern_confluence.py` |
| L4.5c MTF 回抽 | 1h H3 回调机会 × 15m CHoCH/HL 回抽入场与结构退出；诊断 | `evaluation/mtf_pullback.py` |
| L4.5c 结构基率 | 同一 1 ATR 止损 / 2R·3R 目标下比较 S1/S2/S3/H3 的命中率与超额 | `evaluation/structure_scan.py` |
| L4.5c 趋势突破回抽 | 4h 趋势 + 1h 整理突破 + 回抽确认；固定/结构止损 × 2R/3R 基率扫描 | `evaluation/trend_breakout_retest.py` |
| L4.5c 翻转上下文诊断 | AlphaTrend 翻转前 MACD/量能/OBV/MFI·MACD 背离/摆动结构 × 五分位/AUC/FDR/跨年稳定性；诊断不写证据 | `evaluation/alpha_flip_context.py` |
| L4.5c 翻转前兆链 | AlphaTrend 翻转前的 MFI 门控/收盘破 alpha/alpha 拐头 vs 同段随机对照 × 领先根数/ATR、翻转率、前向 MFE/MAE/固定 1 ATR 屏障；Phase 0 不写证据 | `evaluation/alpha_flip_lead.py` |
| L4.5c alpha 回踩诊断 | HTF alpha_value 首次回踩 vs 近失/随机对照 × 未来 MFE/MAE/±ATR 竞速/翻转止损距离；Phase 0 不写证据 | `evaluation/alpha_pullback_report.py` |
| L4.5c 候选 Beta 归因 | 候选逐笔净 R 对同窗口 8 主流等权篮子做 OLS：β、残差 α、R²；30 天块重采样 CI；前向 n 只取真实台账；诊断不写证据 | `evaluation/candidate_beta_audit.py` |
| L4.5c 突破过滤器 | 突破回抽的预声明维度分箱扫描；只标 PASS，不做全组合 | `evaluation/breakout_filters.py` |
| L4.5c 结构出场对照 | 同事件 × 前高前低/测量幅度/AlphaValue/4h 结构跟踪；诊断 | `evaluation/structural_exits.py` |
| L4.5c FVG 限价入场 | 突破根 FVG 上沿/50%/远边限价 vs 市价；maker/taker 双成本口径 | `evaluation/fvg_entry.py` |
| L4.5c FVG 触及概率 | 趋势向 FVG 首次触及后 ±1 ATR 对称竞速；同深度非 FVG 回抽作对照 | `evaluation/fvg_hold.py` |
| L4.5c 收敛内破统计 | 8 品种 5m × 终低点确认入场 × 可配置盈亏比（默认 1:1）无时间屏障；胜率/Wilson/成本 R/年份与品种广度；只写 `.data/trade-review/` | `evaluation/convergent_spring_report.py` |
| L4.5c ORB-NY 诊断 | 8 品种 5m × NY 09:30 + 3 个安慰剂时段；季度 block bootstrap、广度、2025/2026 分层与安慰剂 lift；仅诊断 | `evaluation/orb_report.py` |
| L4.5 行情概览 | 快照 + AlphaTrend/EMA200 → symbol 级固定五周期的事实矩阵 + 跨周期平铺关键位表（含被收盘突破折点的支撑/阻力翻转）；含 forming 折点的保证标签与 provisional 区间形状；不产生交易动作 | `analysis/overview.py`、`analysis/key_levels.py` |
| L4.5d 假设注册 | 注册多周期反转假设（H1），记录状态与证据引用 | `analysis/hypotheses.py` |
| L4.5d P3-paper | 把假设意图翻译成纸面交易卡；live 只允许 Tier A/B | `analysis/trade_card.py` |
| L4.6 P4 监控 | 对纸面交易逐根计算 target/stop/timeout 与 MFE/MAE | `analysis/paper_monitor.py` |
| L4.5e 决策日志 | 记录决策动作、理由与快照哈希；当前无 UI 生产者，保留审计层 | `analysis/decision_log.py` |
| L4.6 回放审计 | 用未来污染验证快照的 as-of 不变性 | `analysis/invariance.py` |
| L4.7 策略回测 | 策略注册表：信号+屏障 → 统一撮合（单仓/并发）→ 双口径统计；状态与证据 | `strategy/` |
| L4.8 审计 | 案件注册、产物指纹、校验状态、人工审计记录 | `research/manifest.py`、`research/reviews.py`、`server/audit.py` |
| L4.1 执行成本 | 盘口快照点差 + 止损 gap/盘中极值 + 三场景重定价；审计，不进台账 | `evaluation/execution_cost.py` |
| L5.0 组合 paper | 信号流 → 账户曲线：单笔风险、并发/同向/总风险上限、名义上限、回撤节流；已实现复利 | `evaluation/portfolio_paper.py` |
| L5.4 横截面研究 | 4h × 100 COIN 宽面板 → 周频横截面动量（做多赢家/做空输家）十等分多空；train/holdout、时间块 bootstrap、随机对照、资金费敏感度；预注册/台账 | `evaluation/xs_weekly_report.py` |
| L5.0 滚仓前沿 | 单仓位复利 × 四臂（风险恒定加仓/浮盈加仓/单层/随机对照）；首达概率与已实现回撤；描述性、不产候选 | `evaluation/roll_pyramid.py` |
| L4.10 逐根回放 | TradingView 式 K 线回放：市场视图（as-of 快照一次预计算 + 帧缓存）与持仓视图（步进器，手动/策略两种模式）合成逐帧输出 | `replay/` |
| L5 展示 | 行情获取、HTTP API、图表页面 | `server/`、`frontends/chart/` |
| L5.1 CLI | 只读命令行：缓存盘点/补齐、as-of 快照、折点/形态、终端 K 线、区间回放、形态统计 | `cli/` |
| L5.3 游戏竞技场 | AI 股神观赛：独立游戏库 + 只读 API + 独立前端（首页/详情/排行榜） | `arena/`、`server/arena/`、`frontends/arena/` |

## 模块职责

### pipelines/data_probe.py（L0.1）

只读探测 Binance 衍生品端点：`default_specs()` 给出 funding / OI / basis / premiumIndexKlines /
long-short / taker / aggTrades / forceOrders；`probe()` 发一次小样本请求，
记录 HTTP 状态、记录数、首末时间、字段、鉴权要求与错误；`run_probes()`
顺序执行并可注入 sleep；`render_markdown()` 输出可直接放进 `.memory` 的
可用性清单。不写行情库、不做分页、不做清洗；forceOrders 是 USER_DATA 且
需要签名，骨架只标记 `auth_required`，不发请求。清单见
`.memory/13-data-availability.md`。

### 宇宙普查（L0.3）

`derivatives/universe.py` 只解析两个公开端点：`/fapi/v1/exchangeInfo` 给出合约目录、
`underlyingType`/`underlyingSubType`、`contractType`、`status`、`onboardDate`、filters；
`/fapi/v1/ticker/24hr` 给出当前成交额、涨跌与高低价。它不判断收益、不写台账。
`evaluation/universe_census_report.py` 把快照与 `.data/klines/usdm/` 的本地缓存 join，
输出类别概览、上市年龄、流动性分桶、状态分布与“高成交额但未缓存”的补数清单。
口径与闸门见 `.memory/43-universe-census.md`。

### 标的池筛选（L0.4）

`derivatives/liquidity_screen.py` 在普查快照之上做筛选，回答“哪些品种既进得去、
又没人抢”。四层漏斗按固定顺序执行，第一个不满足的条件即拒绝原因：

1. **可交易性**：`TRADING` / `PERPETUAL` / `underlyingType=COIN` / `quoteAsset=USDT` / 上市满 `min_age_days`；
2. **流动性下限**：24h 成交额 ≥ `min_quote_volume`（跟单笔仓位走，不是固定值）；
3. **容量上限**：剔除成交额前 `exclude_top_n`（机构必争区）与超过 `max_quote_volume` 的品种；
4. **竞争密度**：`bookTicker` 点差落在 `[min_spread_bp, max_spread_bp]`；点差窄=做市商密集，
   点差过宽=真实流动性不足，两侧都排除。

可选闸门：`min_history_bars` 需调用方注入 `bar_counts` 才生效（筛选器不读磁盘）；
`max_avg_trade_usd` 默认关闭，仅用于事后排查刷量。

通过全部闸门后**不按成交额取前 N**，而是 `select_by_quota` 按成交额分档配额抽样
（<$2M 10% / $2–10M 42% / $10–50M 40% / ≥$50M 8%），同档内优先点差更窄的品种；
某档不足时剩余名额顺延给其它档。按成交额取前 N 会把最贵、机构最密集的品种
全部捡回来，等于抵消 L0.4 的设计。

`derivatives/universe.py` 提供 `BookTicker` 与 `spread_bp`，`evaluation/execution_cost.py`
复用同一实现，不再各自解析盘口。筛选结果带 `spec.fingerprint()`，池子规则变化可追溯。


### 交易系统基调（L0，2026-12-08）

- `.memory/44-trading-system.md`：五条基调（净 R 计、R 倍数取舍、先毛后仓、
  周期=止损尺度、分层验收）、L1–L7 分层与验收标准、仓位四约束。
- `.memory/45-cost-frontier.md`：`cost-frontier-v1`（指纹 `1837c834afee3068`）
  冻结的 5×4 止损×盈亏比曲面；`evaluation/cost_frontier.py` 只做描述，不做检验。

### L4 执行成本（2026-12-08）

- `evaluation/execution_cost.py`：`spread_bp` / `stop_fill` / `reprice_net_r` 纯函数，
  `fetch_quotes` 拉一次 `bookTicker` 快照落盘 `.data/execution/`。
- 只量化点差与跳空穿价；冲击不建模。口径与首跑见 `.memory/46-execution-cost.md`。

### L5 组合 paper（2026-12-08）

- `evaluation/portfolio_paper.py`：`run(spec, trades) -> PaperResult` 是纯函数，
  输入已结算的 `PortfolioTrade`（含 `stop_pct`），输出已实现权益曲线、回撤、
  跳过原因。不改信号、不写台账、不接 live。
- 口径：`.memory/44-trading-system.md` 第五节；对象见 `.memory/02-domain-model.md`
  的 PortfolioSpec 段。

### 横截面研究域（L5.4，2026-12-28）

- 契约：`.memory/86-cross-section-domain.md`；评估口径：`.memory/04-evaluation.md` 第三十五节；
  首个预注册：`.memory/87-preregistration-xs-weekly-momentum.md`。
- `evaluation/xs_weekly_report.py`：预注册 `xs-weekly-momentum-v1`（指纹 `681810cfd7a73af9`）——
  `load_panel`（复用 `coin_xs_report`）+ `eligibility`（`coin_panel_report`）→ 每 42 根 4h
  （7d）不重叠调仓；按过去 7d 收益做多 top 10%、做空 bottom 10%，等权美元中性；
  每腿 14bp 往返；同期随机 5+5 对照；train（<2024-01-01）/ holdout 分开；
  时间块 bootstrap CI 与三态判定；资金费仅 40/100 有缓存子集做描述性敏感度。
- 只读 `.data/panels/`、`.data/funding/`；写 `.data/trade-review/XS_WEEKLY_MOMENTUM.md/.json`、
  `evidence/xs_weekly_momentum.json`，追加 `evidence/trials.jsonl`（幂等）。
- 不 import `server/`、`strategy/`、`trading/`；不共用 Episode / R 语义。

### 永续 BOS 独立品种复核（L4.5c，2026-12-28）

- 预注册：`.memory/88-preregistration-perp-bos-independent-symbols.md`（指纹 `a4c075dc607d19e8`）。
- `evaluation/perp_bos_indep_report.py`：`IndepSpec`（19 品种、2023-11-01 → 2026-10-31、
  split 2025-05-01、6 条判据）→ `load_samples`（只读 `.data/klines/usdm/{symbol}_4h.parquet`
  与 `.data/funding/{symbol}.parquet`，缺缓存跳过、不联网）→ `side_stats` / `side_criteria` /
  `side_verdict`（SURVIVES→C / FAILS→REJECTED / INCONCLUSIVE→INSUFFICIENT）→
  `render_markdown` / `write_report` / `build_evidence` / `append_trial`
  （family `perp-bos-indep-symbols`，M=1）。
- 复用 `perp_bos_funding_report` 的 `Sample`、`simulate_trade`、`DirectionRow`；
  不改原 8 品种的 `perp_bos_funding_report.py`。
- 结果（2026-12-28）：空头 n=281 净 +0.008R、CI [−0.255,+0.262]，3/6 判据 FAIL →
  INCONCLUSIVE（`.memory/88` 第九节）。

### MSF v1（L3.4/L3.5b，已落地）

- 术语与对象框架：`.memory/34-market-structure-framework.md`（msf-v1.1，2026-12-06）。
- 实现：`analysis/market_structure.py` —— `build_raw_legs` / `build_structures` /
  `detect_structure_breakouts`；产出 `Leg`、`Structure`、`Overlap`、`StructureBreak`。
- 核心区分：MSF 的“原始笔 / 三笔结构”不等于 `legs.py` 的量化腿，也不等于
  `structure.py` 的相似性编码窗口。前者是市场结构事实，后两者是形态/相似性的加工层。
- 因果口径：所有对象带 `known_at`；末笔/末结构为 provisional，不参与信号。
- BOS/CHoCH 按形状趋势 `Structure.bias` 判定（RISING=+1 / FALLING=-1 / 收敛扩散=0，
  无趋势记 BOS），不是第一笔方向；每个结构只取首个边界突破。

### legs.py（L3.5，规划中）

- `build_legs(pivots, atr, spec) -> list[Leg]`
  纯函数核心：只吃折点与 ATR 数组。负责最小腿长过滤、小腿合并、ATR 归一化。
- ATR 由调用方传入；计算放在 `core/atr.py`（叶子工具），`legs.py` 与 `evaluation/` 共用它。

腿是形态识别与相似性匹配的原子单位；`core/zigzag.py` 保持"只找折点"的单一职责，不塞过滤开关。

### structure.py（L3.6，规划中）

- `encode_window(pivots, legs, atr, spec) -> StructureWindow | None`
  纯函数：把最近 N 条腿编码成定长特征向量 + 离散符号串。
- 是 L4b 相似性编码的契约；L4a 规则形态不经过此层（见下）。

### core/patterns.py（L4a）

`detect_patterns(pivots, atr, close, *, settled_index, spec) -> list[PatternMatch]`

- 纯函数：只读折点、ATR 与收盘价，不 import 指标层、`legs.py`、`structure.py`、
  `evaluation/` 或 `server/`。
- 直接消费**原始折点窗口**（3 / 5 / 6 个折点），不做腿合并：头肩的肩、颈线第二触点
  需要精确保留；末折点未确认时仍可作为「形成中」形态的候选顶点。
- 噪声用**谓词**过滤：窗口内每条腿必须满足 `min_leg_bars` 与 `min_leg_atr`，
  否则整窗丢弃。这与 `legs.py` 的合并算法是两种语义，不得复用。
- 只负责标注，不产出交易信号；所有时点判断使用 `confirm_index` 与 `settled_index`。

### analysis/（L4.5a / L4.5e / L4.6）

P0 只做**事实层**与**审计层**，不产生交易信号、不计算收益；除图表结构标注外不接前端。

| 模块 | 职责 |
| --- | --- |
| `analysis/snapshot.py` | `prepare_inputs` 组装指标/折点/形态与时间轴（`SnapshotInputs.times`，int64 秒，一次向量化）；`build_snapshot` 纯函数，只读 `<= as_of_index`，折点时间直接按下标取时间轴而不是逐个 `iloc`；`snapshot_from_frame` 为线上/回放包装器；`snapshot_to_dict` / `snapshot_hash` 为稳定序列化 |
| `analysis/range.py` | `RangeSpec` / `RangeContext` / `range_context`：区间形状、位置、宽度、边界触碰；snapshot 与 setups 共用 |
| `analysis/setups.py` | `detect_setups`：在单个 as-of 折点上判定 S1/S2/S3，只返回触发；复用 `range_context`；可选传入可见 facts 供批量扫描避免 O(P²) |
| `analysis/overview.py` | `OverviewSpec` / `build_timeframe_overview`：symbol 级固定 1d/4h/1h/15m/5m 的事实行；复用 snapshot，补 bar 涨跌/振幅、AlphaTrend 段状态与触及、EMA200×zigzag 交叉、关键位；`forming_label` 在 running extreme 越过前一个同类 confirmed 折点时提前给出 LL/HH，`RangeFact` 用 confirmed labels + 该 provisional 标签算区间形状，但不改 snapshot/形态/证据；`aggregate_key_levels` 跨周期平铺关键位表（5m as-of 收盘价为参考价）；不产出动作/理由/情景 |
| `analysis/key_levels.py` | `KeyLevelFact` / `KeyLevelRow` / `build_key_level_facts` / `aggregate_key_levels`：单周期关键位（confirmed Zigzag 折点含被收盘突破翻转 + AlphaValue + EMA200），600 根内全量、收盘突破不加 buffer、`break_time` 取确认时点起首次越过；跨周期按 5m as-of 收盘价算距离并平铺排序；只做事实，不参与策略/证据 |
| `analysis/hypotheses.py` | H1/H3 注册表：假设、版本、状态、证据引用；不做触发 |
| `analysis/zone_entry.py` | `ZoneEntrySpec` / `detect_zone_setups` / `simulate_zone_trade`：4h 多头下的 1h 回调区间入场，纯函数、只看已收盘 |
| `analysis/swings.py` | `SwingSpec` / `detect_swings` / `swings_visible_at`：5 根分形摆动点，`confirm_index = index + right_bars`，不重绘、不删除已确认点 |
| `analysis/divergence.py` | `DivergenceSpec` / `detect_divergences` / `spec_hash`：价格-only 折点上相邻同类折点的价格/振荡器关系判定；`DivergenceKind`（隐藏=延续 / 常规=反转）、`DivergenceRole`（本体 / 同几何对照）；可知时点 = `P2.confirm_index`；本体与对照各自独立去重；只做结构事实，不算收益 |
| `analysis/structure_events.py` | `StructureSpec` / `detect_structure_events` / `structure_events_visible_at`：已确认摆动点的收盘突破，BOS/CHoCH 状态机；`level_confirm_index < break_index` |
| `analysis/dealing_range.py` | `DealingRangeSpec` / `dealing_range`：最近确认高/低点构成的 dealing range，输出 premium/discount/equilibrium 分区与宽度 |
| `analysis/trend_speed.py` | `TrendSpeedSpec` / `trend_speed`：最近一段已确认 zigzag 高低点的对数回归速度、首末累计幅度与通道宽度变化；输出趋势/收敛/扩散/混合分类 |
| `analysis/structure_stats.py` | `StructureStatsSpec` / `classify_window` / `scan_containments` / `measure_forward` / `breakout_outcome`：三笔窗口四类结构（上升/下降/收敛/扩散）、包含事件、未来 N 笔结构与收盘突破；只做结构事实 |
| `analysis/convergent_spring.py` | `ConvergentSpringSpec` / `detect_convergent_springs` / `spec_hash`：外层上升笔 → 至少 2 个递减高点 + 2 个递增低点的收敛结构 → 跌破最近内部低点但守住外层低点的终低点；只做结构事实，不计算收益 |
| `analysis/structure_transition.py` | `TransitionSpec` / `build_transition_table` / `survival_probability` / `wilson_interval` / `table_to_dict`：笔幅度层 × Fib 比例桶 × 后续第 k 根同向笔的破位率转移表；样本低于 `min_trials` 拒绝出概率；纯函数，不含行情 |
| `analysis/volume_breakout.py` | `VolumeBreakoutSpec` / `scan_volume_breakouts`：已确认 zigzag 折点的收盘突破；每侧只保留最近一个未消费 level，陈旧 level 丢弃；放量 = 突破根量 / 前 `lookback` 根均量；度量后续第 k 个同向折点的极值与确认时离开幅度、右截尾；只做结构事实 |
| `analysis/fib_retrace_stats.py` | `FibRetraceSpec` / `scan_fib_retraces` / `bucket_for_ratio`：在已确认 zigzag 腿上度量反弹笔（或回调笔）相对前一笔的 Fibonacci 回撤比例并分桶，统计后续第 1/2/3 根同向笔的段内 `low`/`high` 是否影线刺破前一笔端点；右截尾显式标记，只做结构事实 |
| `analysis/time_patterns.py` | `TimePatternSpec` / `build_buckets` / `generate_candidates` / `settle_candidate`：北京时间 1h 小时桶、5 日同向候选、年龄与 14bp 成本结算；只做结构事实 |
| `analysis/trendline.py` | `TrendLineSpec` / `build_trendlines` / `detect_trend_events`：最近两个已确认同类折点的两点趋势线，回踩/突破事件；只做结构事实 |
| `analysis/liquidity.py` | `LiquiditySpec` / `build_liquidity_pools` / `untapped_pools`：未扫摆动点 + 等高等低聚类；只是展示事实，不参与目标选择 |
| `analysis/liquidity_sweep.py` | `LiquiditySweepSpec` / `detect_sweep_events`：首次刺破即消费、目标为未突破的对侧摆动点、附带同几何对照组 |
| `analysis/order_block.py` | `OrderBlockSpec` / `detect_order_block_events`：位移腿最后一根反向 K 线成区，首次回踩收盘入场，附带同腿同色对照 |
| `analysis/fvg.py` | `FvgSide` / `Fvg` / `detect_fvgs` / `active_fvgs_by_bar` / `select_fvg` / `map_ltf_to_htf_bar`：三根 FVG 的几何、收盘失效、年龄与 HTF/LTF 因果映射；不计算收益 |
| `analysis/barriers.py` | `BarrierSpec` / `simulate_barrier`：目标/止损/超时/未决四态，同根双触按止损，R 以 `entry-stop` 归一 |
| `analysis/session_range.py` | `SessionRangeSpec` / `detect_session_ranges` / `scan_breakouts` / `simulate_orb_trade`：`zoneinfo` 会话时钟（DST）、区间缺口、首笔收盘突破、0.5–3 ATR 风险过滤与 60 根 / 16:00 ET 屏障；不 import `server/` |
| `analysis/pools.py` | `PoolIndex` / `nearest_pool` / `resolve_target` / `TargetRule`：按价格排序的对侧摆动点池，目标价与"未被突破"判定共用 |
| `analysis/event.py` | `EventRole`：`primary` 本体 / `control` 对照，扫单与订单块共用 |
| `analysis/trade_card.py` | `build_trade_card`：TradeIntent → paper/live 交易卡；live 需要 Tier A/B |
| `analysis/paper_monitor.py` | 逐根模拟纸面交易，输出 outcome / R / MFE / MAE |
| `analysis/cases.py` | ETH 2026-10-27 case_study fixture；只生成 paper 卡 |
| `analysis/invariance.py` | `poison_future` 污染未来 K 线；`assert_asof_invariance` 对全历史输入做逐点审计（原名 `replay.py`，为避免与 `replay/` 包混淆而改名） |
| `analysis/decision_log.py` | `DecisionRecord` 与 append-only JSONL 日志；记录 `action / reason / snapshot_hash / evidence_refs` |

- `build_snapshot` 不 import `evaluation/` 或 `server/`；`analysis` 可依赖 L1/L3/L4a，但不得反向被 L1~L4a 依赖。
- `as_of_index` 是**最后一根已收盘 K 线**的下标。线上取 `len(df) - 2`；回放取任意历史下标。
- P0 只收 confirmed 折点，且必须 `confirm_index <= as_of_index`；未确认折点的价格可能被
  未来 K 线改写，不作为快照事实。
- 形态只保留 confirmed 且 `confirmed_at_index <= as_of_index`，并受 `pattern_max_age_bars`
  限制；forming 不进入 P0。
- 行情概览只描述事实：每周期独立 as-of（最后一根已收盘 K 线），固定
  1d/4h/1h/15m/5m，与图表当前周期解耦；不输出 action / entry / stop / target / size / 建议。
- 行情概览顶层返回跨周期平铺关键位表 `key_levels`（价格 / 周期 / 类型 / 来源 / 距现价 /
  形成时间 / 突破时间）：折点关键位包含被收盘突破的高/低点翻转（前高破→潜在支撑、
  前低破→潜在阻力），距离统一以 5m as-of 收盘价为参考价；5m 行失败时参考价为 None。
- `build_timeframe_overview` 必须先截断到 `as_of_index` 再 `prepare_inputs`；forming 折点只能
  作为“未确认、可能变化”的事实展示，不能进入 confirmed 结构/关键位。
- 周期行失败只影响该行：`BinanceError` / `ValueError` 转成 per-row error，不拖垮整个概览。
- 概览五周期行情加载并发执行（线程池），结果仍按固定周期顺序收集；避免五次网络补拉串行累加延迟。
- `snapshot_to_dict` 是稳定契约，字段增删必须提升 `SnapshotSpec.version`；`snapshot_hash` 只对规范化 JSON 取 SHA-256。
- P2 的 setup 只做**离线证据**：`detect_setups` 只给触发，`research/setup_samples.py` 才给收益；
  两者不得互相 import 反向逻辑。
- Setup 的基线必须是**同方向、同折点类型**的全部已判定 episode；没有方向匹配基线的 lift 不算证据。
- `evidence/setup_evidence.json` 是 P2 的唯一结论文件；没有 Tier A/B setup 时，
  P3-live 不得开始；P3-paper 只用于流程验证与 case fixture。

### evaluation/setup_*（L4.5c）

| 模块 | 职责 |
| --- | --- |
| `setup_samples.py` | 遍历已确认折点，调用 `detect_setups`，生成 `SetupSample` 与方向匹配基线；全历史 facts 只算一次，按 `confirm_index` 前缀复用 |
| `setup_report.py` | 读取 `.data/*.parquet`，计算分布/CI/lift/p/FDR/train-holdout/符号一致性，写 `evidence/setup_evidence.json` |
| `setup_registry.py` | 只做 Tier 判定与 BH-FDR；统计量由 `setup_report.py` 提供 |
| `range_ablation.py` | S2/S3 × range shape × location 的探索性分层报告；不改变 Tier/live |
| `trade_review.py` | 逐笔复盘：读 `evidence/samples/*.jsonl` 与 `.data/*.parquet`，以触发根为 as-of 重算结构、核对 S3 规则、给出盈亏归因；写 `.data/trade-review/{hypothesis}.md/.json` |
| `exit_variants.py` | 出场对照：同一入场分别跑固定/结构止损、固定/部分止盈、跟踪与收回退出；写 `.data/trade-review/{hypothesis}_exit_variants.md/.json`，仅诊断 |
| `pattern_confluence.py` | 形态共振：S3 触发根 + 同向已确认形态，输出 n / 均值 / 中位 / train-holdout / 形态分布；写 `.data/trade-review/{hypothesis}_pattern_confluence.md/.json`，n<30 标 INSUFFICIENT |
| `mtf_pullback.py` | MTF 回抽：H3 1h 机会 × 15m CHoCH / HL 回抽入场，固定 2R/3R 与 15m 结构退出；写 `.data/trade-review/MTF_PULLBACK.md/.json`，仅诊断 |
| `structure_scan.py` | 结构基率：同一 1 ATR 止损 + 2R/3R 目标比较 S1/S2/S3/H3 的命中率、超额、train/holdout；写 `.data/trade-review/STRUCTURE_SCAN.md/.json`，仅诊断 |
| `structure_stats_report.py` | 包含结构统计：8 品种 5m × 未来 3/5/7/9 笔结构分布、收盘突破、同端点基线与品种广度；写 `.data/trade-review/STRUCTURE_CONTAINMENT_{market}_{interval}.md/.json`，仅诊断 |
| `volume_breakout_report.py` | 放量突破诊断：8 品种 1h/4h × 突破根放量（默认 1.5× 前 20 根均量）vs 非放量对照 × 后续 1/2/3 条同向折线的同向离开率与幅度分位；写 `.data/trade-review/VOLUME_BREAKOUT_{market}_{interval}.md/.json`，仅诊断 |
| `convergent_spring_report.py` | 收敛内破统计：8 品种 5m × 终低点确认根收盘入场 × 可配置盈亏比（默认 1:1）无时间屏障；胜率、Wilson 区间、毛/净 R、成本/R、风险 ATR、年份与品种广度；写 `.data/trade-review/CONVERGENT_SPRING_{market}_{interval}[_R{reward_r}].md/.json`，仅诊断 |
| `orb_report.py` | ORB-NY 诊断：8 品种 5m × 4 个时段（NY 09:30 + 安慰剂 05:30/13:30/伦敦 03:00 ET）；季度聚类 bootstrap、广度、2025/2026 分层与安慰剂 lift；写 `.data/trade-review/ORB_NY_{market}_5m.md/.json`，仅诊断 |
| `fib_retrace_report.py` | Fib 反弹幅度统计：单品种（默认 ETHUSDT usdm 15m）× 反弹/回调比例分桶 × 后续 1/2/3 根同向笔影线刺破，输出生存式分布与各笔边际率；写 `.data/trade-review/FIB_RETRACE_{market}_{interval}.md/.json`，仅诊断 |
| `shi_transition_report.py` | SHI v2：建转移表 + 70/30 holdout 校准（Brier skill、可靠性斜率、评估样本门槛）；写 `.data/trade-review/SHI_{symbol}_{interval}.md/.json`，仅诊断，不接前端概率 |
| `shi_walkforward.py` | SHI v2 G4：expanding window 滚动建表，逐折检验 skill、可靠性与单调性，聚合成放行判断；写 `.data/trade-review/SHI_{symbol}_{interval}_wf.md/.json`，仅诊断 |
| `time_pattern_report.py` | 短时段规律：8 品种 1h × 北京时间小时桶 × 5 日同向候选；前向台账、同时段基线、年龄衰减、淘汰状态与每日候选板；写 `.data/transient-patterns/`，仅诊断/paper |
| `trendline_report.py` | 趋势线回踩/突破诊断：8 品种 × 1h/4h，事件根收盘入场、1 ATR 止损、2R/3R、随机对照与预注册门槛；写 `.data/trade-review/TRENDLINE.md/.json`，仅诊断 |
| `trendline_wide.py` | 趋势线宽括号消融：同一事件集比较 1 ATR / 10 ATR 止损与 2R/3R/5R 目标；写 `.data/trade-review/TRENDLINE_WIDE.md/.json`，仅探索性诊断 |
| `trend_breakout_retest.py` | 趋势突破回抽：4h 趋势 + 1h 整理突破 + 回抽确认；固定/结构止损 × 2R/3R；写 `.data/trade-review/TREND_BREAKOUT_RETEST.md/.json`，仅诊断 |
| `breakout_filters.py` | 突破回抽过滤器：宽度/趋势/斜率/回抽深度/根数/波动/方向/品种分箱；PASS 需 n≥100、train/hold 各≥30 且正、超额>0；写 `.data/trade-review/BREAKOUT_FILTERS.md/.json` |
| `squeeze_momentum_report.py` | 挤压动量基率扫描（`squeeze-momentum-scan-v1`）：只读 `.data/klines/{market}`，事件根收盘确认 → 未来 3/5/10 根 ATR14 扩张 / 涨跌；同口径基线、Wilson、lift Wald CI、品种广度、2025/2026 分段 lift、雷达候选；写 `.data/trade-review/SQUEEZE_MOMENTUM_{market}_{interval}[_tag].md/.json`，仅描述性探索（不写 evidence/trials/不进策略） |
| `structural_exits.py` | 结构出场对照：同一批事件比较固定 3R / 前高前低 / 测量幅度 / AlphaValue 反向 / 4h 结构跟踪；R 以结构止损归一；写 `.data/trade-review/STRUCTURAL_EXITS.md/.json`，仅诊断 |
| `fvg_entry.py` | FVG 限价入场：突破根三根 FVG 的上沿/50%/远边限价 vs 市价回抽/突破，maker 与 taker 双成本口径 + 同事件基准；写 `.data/trade-review/FVG_ENTRY.md/.json`，仅诊断 |
| `fvg_hold.py` | FVG 触及概率：趋势向缺口首次触及后 ±race_atr 对称竞速，同深度非 FVG 回抽作对照，输出反弹率、缺口守住率与 lift；写 `.data/trade-review/FVG_HOLD.md/.json`，仅诊断 |
| `liquidity_sweep_report.py` | 扫单证据：8 品种 1h/4h × pool/2R/3R 三档目标 × 同几何对照组，BH-FDR 与 Tier 判定；写 `evidence/liquidity_sweep.json` 与逐笔样本 |
| `smc_lth_report.py` | LTH 尺度检验：价格 ZigZag（k=3.5）+ 扫单 × fixed_2r × 同折点回踩对照；写 `evidence/smc_lth.json` 与逐笔样本 |
| `order_block_report.py` | 订单块证据：8 品种 1h/4h × pool/2R × 同腿同色对照，BH-FDR 与 Tier 判定；写 `evidence/order_block.json` 与逐笔样本 |
| `rule_stats.py` | 通用聚合：分布 / 对照 lift / 时间切分 / 广度 / 周期一致性 / 风险成本 / 重叠率，并调用 `classify_tier` |
| `pct_brackets.py` | 诊断：同一入场 × 固定百分比括号（3/1、5/2、10/3）与结构 2R 的美元账本；写 `.data/trade-review/PCT_BRACKETS.md/.json` |
| `trailing_exits.py` | 诊断：同一入场 × 固定止盈 vs 移动止损（2/4/6 ATR），输出实现盈亏比与美元账本；写 `.data/trade-review/TRAILING_EXITS.md/.json` |
| `samples.py` | 逐笔样本：`SampleRecord` + JSONL 读写；只描述当时发生了什么（供复盘脚本使用） |

P2 不接 `/api/overview`、不改前端；它只回答“哪些 setup 有资格进入 P3”。

### evaluation/trade_review.py（L4.5c 复盘）

- 只读样本与行情，**不写证据、不改 Tier、不增加 M**；输出是 `.data/trade-review/` 下的
  Markdown 与 JSON，供人工复盘。
- 样本只提供 `trigger_time / direction / entry / stop / target / outcome`；结构、区间、
  折点、ATR、EMA 全部由 `.data/*.parquet` 在 `trigger_index` 处重算，防止样本派生字段漂移。
- 每个样本必须核对九项：S3 复现、state、区间宽度、突破位置、突破缓冲、入场价、
  1/2 ATR 屏障几何、触发根锚定、样本 extras 与重算区间一致。
- 低周期 = 下一档周期（1h→15m，4h→1h），高周期 = 上一档（1h→4h）。低周期只用于观察
  止损是否落在更小级别的噪声内；高周期只用于标注结构/EMA 是否逆向。
- 归因是**描述性**的：影线止损、先收回区间、无跟随、追突破、止损落在区间内、
  区间过旧/过宽、目标短于测量幅度。不得据单样本归因修改 `setup-v1` 参数。

### evaluation/exit_variants.py（L4.5c 出场对照）

- 同一入场、同一行情，只替换止盈止损，回答“2 ATR 目标 / 1 ATR 止损是否太早太紧”。
- 所有变体共用 `max_bars` horizon 与“同根先止损”假设；超过原段末的持仓也继续算，
  因此**只做机制对照，不是 P2 证据**。
- 变体包括：固定 1/2、固定 1.5/2、固定 1/3、固定 1/2 + 收回退出、结构止损（边界 ∓0.25 ATR）、
  结构止损 + 风险上限、固定/结构 + 半仓 2 ATR + 1 ATR 跟踪。
- 结构止损的 `cap` 会跳过风险超过上限的样本，报告必须同时给出“交易/跳过”数，
  不能只看均值。
- 不写 `evidence/`、不追加台账、不增加 M。

### evaluation/pattern_confluence.py（L4.5c 形态共振）

- 定义：S3 触发根同时存在同向、已确认、`confirmed_at_index <= trigger` 且
  `trigger - confirmed <= max_age_bars`、`score >= min_score` 的形态；
  形态 `end_index` 不得晚于触发根。
- 只做**筛选诊断**：比较共振子集与全部 S3 的均值/中位/胜率/train-holdout，
  不做显著性检验；子集与全量嵌套，`lift` 不能当独立样本证据。
- n < 30 一律 `INSUFFICIENT`；不写 `evidence/`、不追加台账、不增加 M。
- 形态检测按 `symbol × interval` 缓存；`settled_index = len(bars) - 2`。

### evaluation/mtf_pullback.py（L4.5c MTF 回抽）

- 样本单位 = 一个 H3 1h 回调机会；15m 只决定是否成交，不重复计数。
- 入场变体：15m CHoCH 突破、15m HL 回抽；15m 止损，可选 0.75×1h ATR 下限。
- 出场：固定 2R、固定 3R、15m 结构退出（LH 后跌破最后一个 HL）。
- R 以入场风险距离归一；必须报告 `risk_atr` 与 `cost/R`，否则“小止损”会掩盖成本。
- n 是成交数，不是机会数；fill rate 必须同时给出。只做诊断，不写证据、不占 M。

### evaluation/structure_scan.py（L4.5c 结构基率）

- 同一口径：所有结构都用 `entry ∓ 1 ATR` 止损、`entry ± 2/3 ATR` 目标、72 根 horizon，
  同根先止损；目的是比较**结构本身**的命中率，而不是各结构的原始出场。
- 输出 `2R/3R 均值、中位、命中率、超额（命中率 − 盈亏平衡胜率）、train/holdout`。
- 超额 ≤0 的结构直接淘汰；不要先优化入场/出场再去救一个负基率结构。
- 只读样本与行情，不写 `evidence/`、不追加台账、不改变 Tier。

### evaluation/trend_breakout_retest.py（L4.5c 趋势突破回抽）

- 4h 趋势（EMA200 方向）→ 1h 突破前 20 根整理区间（宽度 1.5–6 ATR）→ 20 根内回抽
  0.5 ATR 并收盘守住突破位 → 入场。
- 结构止损 = 回抽低点/突破位外侧 0.25 ATR；对照固定 1 ATR 止损。
- 目标 2R/3R；R 以入场风险距离归一；必须同时给毛均值、净均值、cost/R、fill rate。
- 一个突破只取一次回抽；未回抽则跳过该突破窗口，避免同一水平重复计数。

### evaluation/breakout_filters.py（L4.5c 突破过滤器）

- 维度预声明：整理宽度、4h 趋势强度、EMA 斜率、回抽深度、回抽根数、波动比、方向、品种；
  二维只测 `width×trend`、`depth×vol`、`direction×width`。
- PASS 门槛：n≥100、train/holdout 各≥30 且均值>0、超额>0；否则只展示。
- 多 cell 扫描有选择偏差，报告必须明示；PASS 不等于证据，仍需新窗口/新品种验证。
- 只读 `.data`，不写 evidence、不追加台账。

### evaluation/structural_exits.py（L4.5c 结构出场对照）

- 复用 `trend_breakout_retest.scan_timeframes` 的事件，入场固定为回抽收盘，另有突破收盘对照。
- 出场：固定 3R、前高/前低（`confirm_index <= entry_index`）、整理宽度测量幅度、
  AlphaValue 反向穿越、4h 结构跟踪（收盘破最后 HL / 升破最后 LH）。
- R 以入场到结构止损归一；输出胜率、净均值、中位、train/holdout、MFE 捕获。
- 同一事件只换出场，差异只能来自目标位与退出规则。

### evaluation/fvg_entry.py（L4.5c FVG 限价入场）

- FVG = 突破根与 index-2 无重叠：多头 `low[i] > high[i-2]`，空头镜像。
- 限价位置：上沿（首触）、50%（CE）、远边；止损在缺口远边外侧 0.25 ATR。
- **成交根只判止损、不判目标**：OHLC 无子根路径，允许同根止盈会造出 0.3R 假优势。
- 成本双档：taker（0.05%+0.02% 双边）与 maker（0.02% 入场 + taker 出场）；
  同一模式两档毛值相同，净差恒等于成本差。
- 另给“同事件基准”：只在有 FVG 成交的样本上比较市价突破，避免用全样本冒充。

### evaluation/fvg_hold.py（L4.5c FVG 触及概率）

- 缺口 = 趋势方向上的三根无重叠（多头 `low[i] > high[i-2]`）；60 根内首次进入算触及。
- 结局一：从触及收盘起 ±race_atr 对称竞速，先到顺势方算反弹，同根先算失败（保守）。
- 结局二：收盘先回到近边上方算守住、先跌破远边算击穿——**只描述几何，不是胜率**。
- 对照必须同趋势、同深度、非 FVG 触及；缺少对照时 50% 的对称竞速本身没有意义。
- 结论看 lift，不看单边百分比；lift 必须在 0 附近才说明“FVG 没有方向信息”。

### analysis/fvg.py（L4.5b）

- 只读 `high/low/close/atr`，输出 `Fvg(side, formed_index, expires_index, gap_low,
  gap_high, height_atr)`；看涨 `low[i] > high[i-2]`，看跌镜像。
- 失效 = 形成后第一根收盘越过远端（看涨 `close < gap_low`，看跌 `close > gap_high`）；
  年龄 `max_age_bars` 按 HTF 根数计；`expires_index` 是开区间上界。
- `map_ltf_to_htf_bar` 只映射到**严格早于** LTF 收盘的 HTF，避免同刻收盘前视。
- 不计算收益；`strategy/builtins/alpha_double_break_fvg.py` 只消费它做入场过滤。

### analysis/trend_channel.py（L4.5b）

- 上沿 = 最近两个已确认 HIGH，下沿 = 最近两个已确认 LOW；**线性**价格插值，
  只用 `confirmed` 折点，`valid_from = second.confirm_index`。
- `TrendChannel.lines` 返回 `valid_from <= settled_index` 的**全部 epoch**（先 lower 后 upper），
  每条线带 `valid_until`（被同角色下一条线替换的前一根；最新线为 `None`）。
  展示层用 `latest_channel_lines(per_role=N)` 取最近 N 条，破线仍从窗口起点遍历全部 epoch。
- 破线只看顺势：下沿斜率 > 0 才允许收盘跌破做空；上沿斜率 < 0 才允许收盘升破做多；
  无 ATR 缓冲、无过期、无回踩。
- 破线还必须得到 AlphaTrend 同向确认（`trend-channel-v4`）：
  A. 破线当根方向已同向 → 突破根标记（`trigger=break`）；
  B. 破线时方向不符，但收盘一直守在破线外侧，期间 AlphaTrend 转向同向 →
     确认根标记（`trigger=trend_confirm`）；先回到线内则本次破线作废。
  C. 线在 `valid_from` 已在线外（出生即破）→ 出生根不标记，但进入候选；
     之后 AlphaTrend 转向同向且价格仍在线外 → 转向根标记（B 的变体）。
  同根转向按 A 处理；出生即破即使在出生根已同向也不标记。
- 状态机：线在 `valid_from` 时若收盘已在线外 → 出生即破，开候选而非 armed；
  否则 armed；armed 且前收在线内、当根收盘严格在线外 → 进入破线候选；
  收盘回到线内再武装；新线启用时丢弃旧线尚未确认的候选。
- 只供图表 study 展示，不产生策略信号、不计算收益、不写证据；与
  `analysis/trendline.py`（`trendline-v1` 对数线性 + ATR 缓冲研究对象）互不复用。
- `server/studies.py` 以 `settled_index = len(df) - 2` 构造通道（与图表默认口径一致），
  返回该实例自己的 AlphaTrend 点、Zigzag 折点、最近 N 条上下沿线与全部破线事件。

### analysis/chanlun/（L4.5b 缠论结构）

- 纯分析包：`pipelines/pipeline.py` 把 `zigzag_indicator` 的折点依次送入 `bi.py` → `segment.py` →
  `zhongshu.py` → `signals.py`，输出 `ChanlunResult`；不 import server / FastAPI。
- 笔 = 相邻 `ZigzagPivot` 的腿；线段 = 笔的特征序列划分（067/077 第一/第二种情况 +
  “线段必须被线段破坏”校验 + 反向段极值守卫：反向段确认前的新低/新高会刷新终点，
  `known_index` 推迟到反向段候选确认）；中枢 = 3 条 confirmed 线段的 `[max(low), min(high)]` 重叠；
  走势 = 相邻中枢的 `up_trend/down_trend/expansion` 关系；背驰 = MACD 柱面积 A/C 比较；
  买卖点 = 趋势背驰终点、2 买/2 卖首次笔回调、3 买/3 卖首次线段回试。
- 只用 confirmed 笔/线段；末笔与未完成线段为 provisional，不进入上层。
  所有对象带 `known_index`；扩展未来 K 线不改变已确认对象（中枢只允许 end 变长与 GG/DD 更新）。
- 口径与测试清单见 `.memory/55-chanlun-indicator-spec.md`。

### analysis/convergence.py + pipelines/convergence_jobs.py（L4.5b / L5.2 区间收敛扫描）

- `analysis/convergence.py`：纯结构层。`evaluate_convergence(pivots, close, atr, times,
  *, interval, settled_index, spec)` 只消费已确认且 `confirm_index <= settled_index` 的
  折点，在最近 4 / 6 个折点上拟合对称三角：
  - 4 点（2 高 + 2 低）= `warning_4pt`，只作形成中预警；
  - 6 点（3 高 + 3 低）= `confirmed_6pt`，才是可交易候选；
  - 硬条件：高点严格递减、低点严格递增、宽度收缩不超过 `max_width_ratio`、末顶点
    仍在两条轨道之间、顶点必须在未来；评分只用于排序与最低门槛，不改变几何谓词。
  - 边界一律用绝对时间（UTC epoch 秒）表达，禁止存窗口下标：扫描窗口每 tick 都会
    滑动，下标不可跨进程复用。
- `structure_state(structure, close, now, interval)`：对已存结构续判收盘突破；
  顶点过后**不再**判过期，`bars_to_apex <= 0` 只影响展示。突破等级由
  `breakout_stage` 独立累计：从 `structure.known_at` 起扫描已收盘 bar，收盘越过
  尚未突破的折点价格就 +1，等级只升不降；事件时间取该 bar 的开盘时间。
- `analysis/convergence_store.py`：SQLite。`convergence_candidates` 一行 = 一段结构
  （episode），不是一次扫描；`convergence_events` append-only。结构身份为
  `(market, symbol, interval, known_at)`，数据库以部分唯一索引
  `WHERE known_at > 0` 兜底（旧库 `known_at = 0` 行按首锚点重叠兜底并原地补写）。
  同一 `known_at` 原地更新（4 点只能升级为 6 点，禁止降级）；`known_at` 更晚才是新
  结构，同槽位此前所有未终结的旧候选（含已处理 / 已忽略 / 已关注 / 已归档）自动写
  `expired` 并追加 `expired` 事件；更早的旧结构直接忽略。`invalidated` / `expired`
  为终结状态，`broken_out` 可继续更新突破等级。`archived_at` 为手动清理的软删除列：
  列表与计数排除，`latest` 仍可见以防同一结构复活；事件不删除，SSE 游标单调。
- 结构状态与人工处置是两个正交字段：`state` ∈ forming / approaching / broken_out /
  invalidated / expired，`disposition` ∈ none / handled / ignored；用户点「已处理」
  不覆盖之后的失效事实。`invalidated` 表示结构不再被识别，`expired` 表示被同槽位
  更新的结构取代。
- `convergence_settings` 单行表保存标的池数量（默认 100）与周期数组；扫描器每轮读取，
  标的池数量变化立即失效宇宙缓存，周期变化保留已选周期进度、新增周期自动补扫。
- 候选板排序：**关注置顶 → 活跃优先 → 排序键 → 距顶点升序（终结按更新时间倒序）**。
  排序键由 `GET /candidates?sort=` 选择：`volume`（默认，24h 报价成交额降序）或 `time`
  （`known_at` 确认时间倒序）；前端与服务端使用同一顺序。成交额来自宇宙快照，
  随 `upsert` 写入候选行；老库由 `_ensure_column` 补 `volume` / `favorite` 列。
  关注由 `PUT /candidates/{id}/favorite` 独立维护，写入处置时在存储层同一事务里清零。
  候选 DTO 暴露 `known_at`，前端卡片事实行展示「确认 MM-DD HH:MM UTC」。
- `POST /cleanup` 只归档 `handled / ignored` 的候选；不提供物理删除，避免事件孤儿与
  SSE 游标回退。
- `pipelines/convergence_jobs.py`：tick 调度器。到期条件是该对的最后一根已收盘 bar 比上次处理的
  新，因此 400 品种的 1h 增量每根 bar 只处理一次，与轮询频率无关；`fetch` / `detect` /
  `universe` 可注入，测试不触网；单对失败只计数、不中断整轮。`--once` 不限批次，
  用于全量回补；重复 `--once` 幂等（只更新已有候选，不产生重复事件）。
- **自适应限速**：`market/binance.py` 暴露 `RateLimitSnapshot`（`x-mbx-used-weight-1m`
  + `retry-after`）与 `set_rate_limit_observer`，默认不注册、原有调用零开销。
  `convergence_jobs.AdaptiveLimiter` 在每轮 tick 内注册观察者、结束后注销：
  3 对/秒起步；权重 >1800 降到 1、>1200 不超过 2、>800 不超过 3、低于 800 每次 +0.1，
  上限 `ScanSpec.requests_per_second`（默认 6）；收到 `retry-after` 整体暂停并降到 1。
  当前速率写入心跳，前端状态栏显示为「x.x 对/秒」。
- 权重口径：U 本位 klines `limit` 1–100 → 1、101–500 → 2、501–1000 → 5、1001–1500 → 10；
  上限 2400 权重/分钟/IP，滚动一分钟计。实测无节流的 14 对/秒（约 5000 权重/分钟）
  会立即触发 `418` 并封 IP 约 12 分钟，期间图表页也拉不到新 K 线。
- 出现 `418/429` 时 `_fetch_batch` 立即停止提交后续批次，`TickReport.rate_limited=True`，
  常驻循环额外退避 120 秒——封禁期间继续请求会延长封禁。
- 交易所目录里存在非 ASCII 交易对（如 `牛来USDT`），`rank_usdm` 逐个跳过非法 symbol，
  不能因为一条脏数据让整个宇宙拉取失败。
- 本层只做结构标注与候选排序，不产生入场信号；4 点预警在策略层不得当作入场依据。

- **历史回放与突破统计（evaluation/convergence_replay.py / convergence_breakout.py /
  convergence_breakout_report.py）**：`convergence_replay.replay_frame` 逐 bar 镜像
  `ConvergenceScanner._handle` 与 `ConvergenceStore`（`_allow_first_seen`、`known_at` 身份、
  4→6 原地升级、新结构过期旧候选、`structure_state` 续判、折点突破等级）；折点确认或结构顶点
  过期当根才重跑 `evaluate_convergence`（zigzag 与 ATR 前缀一致），其余 bar 只按当根收盘重算
  状态；输出不可变 `ReplayEpisode`（`BreakoutEvent` 首次越界、`StageEvent` 折点突破、
  `expired` / `invalidated` 终态）。不模拟人工处置、关注、归档。回放用全量历史、不截 500 根
  窗口；与实时库的已知偏差来自宇宙轮换与 `known_at = 0` 旧行。
  `convergence_breakout.py` 给单样本口径：主口径 = `source == "boundary"` 的收盘越界突破，
  分组 `4pt / 6pt / 4to6`；固定窗口 1/3/5/10/20 根（带方向 % 与区间高度倍数）；20 根视界
  事件指标（MFE/MAE、1× 区间高度、假突破、反向突破、stage 演进）；对照组 = 未突破即终结的
  `expired / invalidated`（ATR 尺度）；基准 = 同周期全体 bar。`convergence_breakout_report.py`
  是离线 CLI：只读 `.data/klines/{market}`，写 `.data/trade-review/CONVERGENCE_BREAKOUT_<market>.md/.json`，
  不触网、不写候选库。
- **反向突破统计（evaluation/convergence_reverse_break.py / convergence_reverse_break_report.py）**：
  口径 = 收敛结构第一次折点突破（`stage_events[0]`，`stage 1`）后，触发根起第一、第二根反向
  Zigzag 线段（腿首根 `>=` 触发根；向上突破数下降腿，向下突破数上升腿）各自 bar 区间内
  收盘价是否严格越过对侧内部顶点（向上突破看低点锚点最高价，向下突破看高点锚点最低价）。
  `ReverseOutcome` 三态：`success`（第 1/2 根任一根内达成）、`failed`（两根走完未越过）、
  `censored`（数据末不足两根已确认反向腿，不计入成功率分母）；中间回抽腿与窗外 bar 不算。
  去重 = 同方向、同内部顶点价且落在已采纳样本观察窗（触发根 → 第二根反向腿确认前一根）内的
  触发视为被相邻/升级结构重复记录而剔除；不同顶点/方向各自独立。`convergence_reverse_break_report.py`
  离线 CLI 按 `all / 4pt / 6pt / 4to6` × 方向聚合 + 全周期合计，写
  `.data/trade-review/CONVERGENCE_REVERSE_BREAK_<market>.md/.json`；`--workers` 用进程池按文件并行，
  不触网、不写候选库。
- **顺势三笔结构统计（evaluation/convergence_follow_structure.py / convergence_follow_structure_report.py）**：
  同一触发（`stage_events[0]`）下，取「突破内部极点的那一笔」为第 1 笔、加之后两笔共 3 笔
  （4 个折点）：腿 k 覆盖 `[pivots[k-1].confirm_index, pivots[k].confirm_index - 1]`，包含
  触发根的腿即突破腿（与 `ZigzagSegment` 的段区间一致），窗口 = `pivots[k-1 : k+3]`；分类直接
  复用 `structure_stats.classify_window`（上升 / 下降 / 收敛 / 扩散 / 持平无结构）。向上突破后
  为上升、向下突破后为下降 → `FollowOutcome.SUCCESS`，其余 `FAILED`；第 3 笔终点折点未确认
  或触发根早于第一段 / 落在未确认末腿内 → `CENSORED`（不进成功率分母）。去重规则同反向突破
  统计（同方向同顶点价且 `trigger_bar <= 观察窗末根`）。报告按 `all / 4pt / 6pt / 4to6` × 方向
  给出顺势率与上升 / 下降 / 收敛 / 扩散 / 无结构分布 + 全周期合计，写
  `.data/trade-review/CONVERGENCE_FOLLOW_STRUCTURE_<market>.md/.json`；`--workers` 进程池并行。
- **收敛候选交易模式探索（evaluation/convergence_setups.py / convergence_setups_report.py）**：
  在 stage 1 内部顶点突破（触发根）、顺势三笔确认根（`follow_confirm`）、反向突破命中根
  （`reverse_confirm`）与边界突破根（`boundary_break`）上展开 8 个候选臂（4 对同入场根反向
  对照：`stage_break/stage_fade`、`follow_confirm/follow_fade`、`reverse_confirm/reverse_cont`、
  `boundary_break/boundary_fade`）。统一屏障模型：信号根收盘入场，1×ATR(8) 止损，rr×ATR(8)
  目标（rr = 2/3），72 根时间屏障，同根先止损，往返 14bp 成本；`simulate_barrier` 单笔模拟、
  `build_trades` 展开、`analyze_frame` 回放（含 `convergence_breakout` 的边界突破样本）。
  `convergence_setups_report.py` 离线 CLI 按周期 × 臂 × rr 聚合（n / 胜率 / 止损 / 超时 /
  净均值 R / 30 天块 bootstrap 95% CI / 平均根数）+ 全周期合计 + 分突破方向，写
  `.data/trade-review/CONVERGENCE_SETUPS_<market>.md/.json`；`--workers` 进程池并行。
  纯描述性探索，不写 evidence。

### research/base_rates.py + evaluation/base_rate_report.py（Phase 0 基率池，2026-12-29）

契约 `.memory/89-base-rate-pool.md`（`base-rate-v4`）。描述性事实层：把各评估报告里已经
算过的条件频率统一成「情况 × 结果 × 测量窗 → 计数/频率/CI/基线」的格，供假设雷达与候选
排序使用；**不是策略、不是信号**。

- `research/base_rates.py`：`BaseRateSpec(version="base-rate-v4", min_samples=30)`、
  `BaseRateFamily`（`structure_containment / convergence_follow / convergence_reverse_break /
  convergence_breakout / volume_breakout / structure_atlas / squeeze_expansion`）、
  `BaseRateStatus`（`ok / insufficient`）、`BaseRateCell(family, market, interval, condition,
  outcome, window, n, successes, baseline_n, baseline_rate, breadth=None,
  leave_one_out_lift=None, discovery_lift=None, holdout_lift=None, source="")`、`BaseRatePool`；
  `cell_id` = sha256(family/market/interval/condition/outcome/window)[:16]（不含计数、诊断字段与来源）；
  派生 `rate / wilson / lift / lift_ci / status / probability`，`n < min_samples` 拒绝出概率；
  `rank_candidates(pool, min_breadth=0.5)` → `BaseRateCandidate(cell, lift_ci_low, lift_ci_high,
  unchecked)`（n≥30 且 lift 的 Wald 95% 下限 > 0；广度已知须 ≥ 0.5，广度不可测（None）时
  用 `leave_one_out_lift > 0` 替代核验，两者都缺记 unchecked；分段 lift 反号排除）；
  `STRATEGY_FIELDS` + `assert_no_strategy_fields` 拒绝止损/目标/持有期/成本/仓位等策略字段；
  `cell_to_dict/from_dict`、`pool_to_dict/from_dict`、`candidate_to_dict`；只依赖 `research/stats.py`
  （`wilson_interval`）与标准库，不 import 行情/evaluation/server。
- `evaluation/base_rate_report.py`：只读 `.data/trade-review/` 下既有报告 JSON（不重算行情、
  不触网）适配 7 类源报告：`STRUCTURE_CONTAINMENT_{market}_{interval}.json` → 包含结构族 3 个
  结果（顺势结构带广度，前两者带同端点基线），`CONVERGENCE_FOLLOW_STRUCTURE_{market}.json`
  → 收敛顺势「顺势三笔」，`CONVERGENCE_REVERSE_BREAK_{market}.json` → 收敛反破「反向突破对侧
  内部顶点」，`CONVERGENCE_BREAKOUT_{market}.json` → 收敛边界突破（方向化 hit + 全 bar 方向化基线），
  `VOLUME_BREAKOUT_{market}_{interval}.json` → 放量/非放量突破（放量格以同键非放量格为基线），
  `STRUCTURE_ATLAS_{market}_{interval}.json` → 结构图谱（只收 n≥30；基线 n 按同组全格聚合校验；
  带广度与 discovery/holdout 分段 lift），`SQUEEZE_MOMENTUM_{market}_{interval}.json`（仅默认口径，
  `_bb*` / `_k*` 等参数变体不读）→ 挤压扩张（只收 `family == "squeeze_expansion"` 的 OK 格：
  挤压释放 / 持续 ≥ 8 根 × 未来 3/5/10 根，结果 ATR14 上升；基线为源报告无条件 ATR14 上升率，
  带广度与分段 lift；方向类 4 族留在描述层、不入池）；写 `.data/trade-review/BASE_RATES.md/.json`
  （口径 → 候选表（JSON 顶层 `candidates`）→ 按 family 分组表，大家族截断前 30 格）。
- `evaluation/base_rate_checks.py`（核验 sidecar，2026-12-29）：读 `.data/klines/{market}` 重算
  `convergence_breakout` 的品种广度、留一品种 lift 下限与 2025/2026 分段 lift（基线口径与
  `baseline_summary` 一致，`tally_frame` 按 UTC 年 / 品种切分；没有任何品种达到
  `breadth_min_n=10` 时广度记 None，`eligible_symbols=0`；`leave_one_out_lift` 为逐个剔除
  一个有事件的品种（事件与同窗口 bar 同步扣除）后 lift 的最小值）；写
  `.data/trade-review/BASE_RATES_CHECKS_{market}.json`（`base-rate-checks-v2`）。
  `base_rate_report.build_pool` 只在 sidecar 行的 `n` / `hit_rate` 与池格完全一致时回填
  （`_checks_match_cell`，防后台采集导致的快照漂移）；sidecar 不是来源报告，不进 `sources`。
- `research/base_rate_gate.py` + `evaluation/base_rate_prereg.py`（唯一出口，Step 3）：
  `Preregistration(hypothesis_id, cell, frozen_at, min_forward_n, min_breadth, min_lift_ci_low)`，
  `spec_hash = spec_hash_of(spec)`（六元组 + 前向判据，改判据即新指纹）；只接受
  `rank_candidates` 且 `unchecked == ()` 的候选（`CandidateRequiredError` /
  `UncheckedCandidateError`）。`declare_preregistration` 查重 registry（同 `cell_id`）与
  `evidence/trials.jsonl`（同 `spec_hash`）、过 `TrialLedger.guard_new_attempt` 预算后原子追加
  `.data/trade-review/BASE_RATES_PREREGS.json`。预注册（2026-12-30，三条含一条作废）：
  - `R-BASE-ATLAS-5M-001`（cell `40b4cfd15097454e`，spec `b216904687b6873e`，结构图谱 5m，
    由 `jobs` 前向任务自动刷新 5m 缓存并采样，`.memory/90-preregistration-base-rate-atlas-5m-staircase.md`）；
  - `R-BASE-SQUEEZE-4H-LONG-001`（cell `cef37372b596e086`，spec `895d7a09fd420de1`，
    usdm 4h 挤压释放·持续≥8根 → ATR14上升·未来5根；**审查修复后已作废**：绑定旧 2.0 口径与
    旧时间语义，修复时尚未产生前向样本；旧记录仅留 registry 作历史，不得用于前向判据，
    `.memory/92-preregistration-squeeze-usdm-4h-long-future5.md`）；
  - `R-BASE-SQUEEZE-4H-LONG-002`（cell `cef37372b596e086`，spec `4b020dfa5928787c`，
    usdm 4h 挤压释放·持续≥8根 → ATR14上升·未来5根，修复后 1.5 默认口径、冻结日 2026-12-31；
    由 `jobs` 4h 前向任务自动采样，`.memory/93-preregistration-squeeze-usdm-4h-long-future5-v2.md`）。
- `research/base_rate_forward.py`（前向采样与判据，`base-rate-forward-v1`）：读 registry 的
  `Preregistration` → `parse_frozen_definition`（结构图谱 → `FrozenPattern`；挤压释放 →
  `FrozenSqueeze`）→ 8 品种对应周期 klines 回放：
  - 结构图谱：`structure-atlas-v1` 口径 → `ForwardSample`；
  - 挤压释放：`squeeze-momentum-scan-v1` 默认口径（指纹 `f001775d9d0b1304`）回放
    `squeeze_momentum()` + `atr_series(14)` → 释放根事件与 `atr[i+k] > atr[i]` →
    `SqueezeForwardSample`；事件/对照基线均剔除未收盘末根，时间字段为对应 bar 收盘时刻；
  - 样本写 `.data/forward/base_rate_{hypothesis_id}.jsonl`（append-only，按
    `(symbol, confirm_time)` 去重；同品种结果窗重叠跳过）→ `evaluate_forward`（n / 冻结基线 lift 的
    Wald 95% CI 下界 / 广度；挤压释放的广度对照基线 = 同品种冻结后所有有效 bar 的无条件 ATR14
    上升率，结构图谱 = 同 group 全部 patterns）→ `.data/trade-review/BASE_RATE_FORWARD_{hypothesis_id}.md/.json`；
    终态（passed→C，killed→REJECTED）写 `evidence/base_rate_forward_*.json` 并追加 `trials.jsonl`。
  - `update_prereg` 复用上述扫描/追加/报告/落账逻辑并返回 `ForwardUpdate` 摘要，CLI 与 jobs 共用；
    `update_active(now, intervals=("4h",))` 遍历 active 预注册，void 与非当前 intervals 记录返回 skipped，
    单个预注册失败返回 error 且不阻断其它记录；重复运行按 append-only 去重，终态 evidence 由台账幂等。
  - jobs 接入：`jobs._update_forward` 先 `perp_bos_forward.update(now, fetch=True)` 刷新增量 4h K 线，
    再调用 `refresh_base_rate_5m(now)` 用 `load_ohlcv_range(..., cache_dir=.data/klines)` 从缓存末端补齐
    8 个冻结品种的 5m 已收盘 K 线（空缓存回看 30 天），最后
    `update_active(now=now, intervals=("4h","5m"))` 同时采样 4h 与 5m 预注册；5m 刷新失败时仍完成
    4h 采样并把 forward 标记失败；4h 触发时刻与心跳结构不变。
- 池不写 `evidence/`、不入 `trials.jsonl`、不占多重检验 M、不做 Tier 判定、不碰 holdout；
  进入策略必须走「预注册 → evidence/trials」唯一出口。

### evaluation/squeeze_momentum_report.py（挤压动量基率扫描 `squeeze-momentum-scan-v1`，2026-12-30）

探索计划 `.memory/91-squeeze-momentum-exploration-plan.md`。只读行情缓存，只写
`.data/trade-review/SQUEEZE_MOMENTUM_{market}_{interval}`（默认即原 Pine 口径 1.5；
显式改 `--bb-multiple 2.0` 走 `_bb2` 后缀）；不写 evidence、不追加 trials、不进策略、不改前端。

- `ScanSpec(version, bb_length=20, bb_multiple=1.5, kc_length=20, kc_multiple=1.5,
  use_true_range=True, atr_period=14, windows=(3,5,10), long_squeeze_bars=8,
  min_samples=30, min_breadth_n=10, discovery_year=2025, holdout_year=2026)`；
  `fingerprint()` = 全部参数 JSON 的 sha256 前 16 位（默认 `f001775d9d0b1304`）。
- 规则原语：`momentum_quadrants(momentum)` → `MomentumQuadrant` 四态 int8（亮绿 `UP_RISE` /
  深绿 `UP_FALL` / 红 `DOWN_FALL` / 暗红 `DOWN_RECOVER`，首根 prev=0 对齐 Pine `nz(val[1])`）；
  `squeeze_runs(state)` → `SqueezeRun(start, end, released)`；`release_events(state)` →
  释放根 `run.end+1` 与持续时长。
- `build_facts(symbol, bars, spec)` → `SymbolFacts(time, close, atr, momentum, state, quadrant)`：
  `squeeze_momentum()` + `atr_series(period=14)` + 四态；逐点因果（known_at = 事件根收盘）。
- `tally_facts(facts, spec)` → `SymbolTallyResult`：每格 `SymbolCellTally(n, successes, by_year)`；
  五种 `ScanFamily`：`squeeze_expansion`（挤压释放 / 持续≥8 根 → 未来 k 根 ATR14 上升，基线
  ATR 上升率）、`squeeze_release_direction`（释放根动量 ± → 涨/跌，基线全样涨/跌率）、
  `squeeze_quadrant`（四态 → 顺动量方向涨/跌）、`squeeze_flip`（四色翻转）、
  `squeeze_zero_cross`（动量上/下穿零轴）；有效区间 `i >= 首个有限动量下标(38)` 且
  `i+k < n-1`（剔除未收盘末根），状态画像 `runs` 只统计动量有效区间相关段。
- `aggregate(market, interval, spec, tallies)` → `ScanResult(symbols, state, cells, radar,
  insufficient_cells)`：`RateCell` 派生 `rate / wilson_low/high（research.stats.wilson_interval）/
  lift / lift_ci_low/high（Wald，与 research/base_rates.py::lift_ci 同式）/ breadth（单品种
  n≥min_breadth_n 且命中率>该品种基线）/ discovery_lift / holdout_lift`；`n < min_samples` 只报
  计数（derived 字段全 None）；雷达 = OK + lift CI 下界>0 + 广度≥0.5 + 2025/2026 同正。
- 渲染：`render_markdown` 五段（口径/样本 → 状态画像 → 雷达候选 → 全部 OK 格按族 → 样本不足 +
  纪律）；`build_payload` JSON（spec+指纹、symbols、state、cells、radar、notes）；CLI
  `--data-dir --output-dir --market --intervals --symbols --bb-multiple --windows --long-squeeze-bars`，
  缺缓存/脏 symbol 自动跳过，原子写 `.md/.json`。

### research/evidence.py（L4.5c 统一证据）

- `EvidenceTier` 是唯一结论词表（`REGISTERED/A/B/C/REJECTED/INSUFFICIENT`），
  `SetupTier` 与 `HypothesisStatus` 已删除，映射集中在一处。
- `EvidenceRecord` 是跨家族共用的一行证据；家族差异只能进 `extras`。
- `save_records` / `load_records` 负责带 `schema_version` 的稳定 JSON；
  `spec_hash_of` 对规范化 spec 取哈希。
- 本模块不 import 行情、指标或 server；只做数据契约。

### research/ledger.py（L4.5c 试验台账）

- `TrialRecord` + `TrialLedger`：append-only `evidence/trials.jsonl`。
- `attempts()` 用 distinct `spec_hash` 计数，作为 FDR 的全局 M；`family_attempts()`
  供预算闸门使用。
- `guard_new_attempt()`：超出 family 预算的新 spec 直接抛错，防止自动化把搜索预算
  无限摊薄。
- `near_duplicates()`：按数值参数相对距离识别“只改了参数”的变体，只提示，不改 M。
- 台账只写不读回证据；证据细节仍以 `evidence/*.json` 为准。

### research/manifest.py + reviews.py（L4.8 审计层）

- `CaseSpec` 来自 `evidence/cases.json`：只声明 `case_id`、规则文件、数据文件模板、
  冻结窗口、复现命令与产物，不计算收益、不写证据。
- `build_manifest(case, root, git, environment, created_at)` 冻结当前产物：
  - `git`：commit + dirty + dirty 文件；
  - `spec`：规则文件 SHA-256 与其声明的 `spec_hash` 集合；
  - `data`：冻结窗口内每个数据文件的规范化 OHLCV 指纹、行数、缺口率；
  - `outputs`：产物语义哈希（JSON 忽略 `generated_at`、JSONL 忽略 `recorded_at`）；
  - `manifest_hash` 只覆盖稳定字段，`created_at` 不参与哈希。
- `verify_manifest(manifest, root, git)` 只重算与比对，不执行研究命令。状态固定为
  `OK / CODE_CHANGED / DIRTY_WORKTREE / SPEC_CHANGED / DATA_CHANGED / OUTPUT_CHANGED`。
- `AuditReview` 是 append-only `evidence/audits.jsonl`；`review.manifest_hash` 与
  最新 manifest 不一致即 `expired`，过期是读取时推导，不写死。
- 不自动重跑：复现命令与冻结窗口由 manifest 给出，由人工在终端执行；前端只做
  hash-only 校验，避免 API 长任务与写盘。
- 本层不 import `server/app.py`、`strategy/` 或行情层；`server/audit.py` 单向依赖它。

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
  `/api/overview` 只输出事实行，不产生交易动作。
- P4 的 `paper_monitor` 只消费交易卡与后续 K 线，不依赖证据层；它的输出用于观察
  fill/MFE/MAE/漂移，不构成 live 授权。
- 案例 fixture 放在 `analysis/cases.py`，不写进 `evaluation/` 的统计样本；否则会把
  “已经走出来的样本”混进证据。

### core/entries.py（L4c 入场）

`build_entry_plan(pattern, bars, atr, pivots, alpha_value, trend, is_breakout, mode, spec)
-> EntryPlan | None`

- 五种入场：突破、颈线回抽、回抽后延续、AlphaTrend 回抽、AlphaTrend 回落。
- 纯函数：只吃形态与行情数组；不 import `server/`、`evaluation/`。
- 只返回已触发的入场；未触发返回 `None`，调用方用 `None` 计 fill rate。
- 所有入场必须发生在 `pattern.confirmed_at_index` 之后；回抽/延续只用已收盘 K 线。

### core/exits.py（L4c 出场）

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

### core/indicators.py（指标算术核心）

`wilders_atr(high, low, close, period) / sma_seeded_ema(close, period) /
money_flow_index(high, low, close, volume, period) / relative_strength_index(close, period) /
macd(close, fast, slow, signal)`，
以及 Squeeze Momentum 用的窗口原语 `simple_moving_average / rolling_stdev /
rolling_max / rolling_min / linear_regression_value / true_range`，全部纯 Python（numpy）实现。

- 只覆盖项目实际用到的指标与窗口原语（ATR / EMA / MFI / MACD / 挤压动量），
  不自建通用的指标框架。
- 算术口径按 TA-Lib 逐位对齐：种子按输入顺序从 0.0 累加后除以 period；ATR 递推与
  EMA 递推用 `math.fma` 做单次舍入；MFI 窗口先出后进，且带 1e-14 相对死区与
  “连续零资金流填满窗口就把累加和清零”。这些细节写进模块 docstring，改动即破坏
  conformance。
- 不做 cumsum 之类的向量化优化：滑动窗口的加减顺序决定尾数，优化会直接打破逐位一致
  （200k 根实测 60~234ms，可以接受）。
- TA-Lib 已从运行时依赖降为 dev 依赖，只用于 `tests/test_indicators_conformance.py`
  的参照校验；参照版本锁死在 0.8.2——实测 0.8.3 的 EMA 与 0.8.2 最多差 11 ulp，
  「标准答案」只能是某个确定构建。

### core/atr.py（叶子工具）

`atr_series(high, low, close, period=8) -> NDArray[np.float64]`，算术委派给
`core/indicators.py` 的 `wilders_atr`，本模块只做维度/有限值校验与类型适配。
指标层不输出 ATR，但归一化与止损距离都需要它；放在叶子位置让 L3.5 与 L4.0 共用，
避免二者互相依赖，也避免各写一份。

### core/squeeze_momentum.py（叶子工具）

Squeeze Momentum（LazyBear SQZMOM_LB）的 Python 实现，算术原语在 `core/indicators.py`，
本模块只做入参校验、拼装与状态判定；与 `core/atr.py` 同级，不 import 上层任何模块。

- `bollinger_bands(close, length=20, mult=2.0) -> (lower, upper)`：中轨 = SMA(close, length)，
  偏移 = mult × 总体标准差（Pine `stdev`，除以 N）；首根有效值在 index = length - 1。
- `keltner_bands(high, low, close, length=20, mult=1.5, *, use_true_range=True) -> (lower, upper)`：
  中轨 = SMA(close, length)，半宽 = mult × SMA(range, length)；`use_true_range=False` 时 range = high - low。
- `classify_squeeze(bb_lower, bb_upper, kc_lower, kc_upper) -> NDArray[np.int8]`：
  返回 `SqueezeState` 编码（ON=1 / NONE=0 / OFF=-1）。BB 完全在 KC 内 → ON，完全在外 → OFF，
  其余（含任一轨道为 NaN 的 warmup 区）→ NONE。
- `squeeze_momentum_value(high, low, close, length=20) -> NDArray[np.float64]`：
  `close - avg(avg(highest(high, len), lowest(low, len)), sma(close, len))` 的 length 根线性回归
  当前值（Pine `linreg(..., len, 0)`）；首根有效值在 index = 2 × length - 2。
- `squeeze_momentum(high, low, close, *, bb_length=20, bb_mult=1.5, kc_length=20, kc_mult=1.5,
  use_true_range=True) -> SqueezeMomentum`：汇总四步，返回 `momentum / state / bb_lower /
  bb_upper / kc_lower / kc_upper` 等长数组。

口径说明：LazyBear 原始 Pine 脚本把 BB 偏移写成 `multKC * stdev(...)`，声明的 `mult`
（默认 2.0）实际是死参数；本实现默认 `bb_mult=1.5`（即 `bb_mult == kc_mult`）逐值复现
原脚本，同时保留 `bb_mult` 显式覆写（例如传 2.0 使用声明值）。默认参数下两条中轨同为 SMA(close, 20)，
`squeezeOn` 与 `squeezeOff` 互为反条件，NONE 只在轨道恰相等的边界出现；长度不同才有中间态。

### pipelines/pipeline.py（拼装层）

`build_dataset(df, symbol, interval, *, atr_multiple, period, episode_config) -> EvaluationDataset`
把 `zigzag_indicator → atr_series → build_episodes` 串成一次调用，返回行情副本、折点、
ATR 与 Episode 列表。**只拼装，不重复任何一层逻辑**；回测、报告、组合统计都从这里取输入。

### research/ 与 evaluation/（L4.0）

`research/` 是公共研究契约层，供 `strategy/`、`evaluation/`、`server/` 单向复用；
`evaluation/` 只保留研究脚本、报告、诊断与专门统计（如 `rule_stats.py`、`setup_registry.py`）。

| 模块 | 所在层 | 职责 |
| --- | --- | --- |
| `episodes.py` | `research/` | 段 → Episode 表；纯函数，输入 df + pivots + atr |
| `stats.py` | `research/` | 分布 / bootstrap CI / lift / 置换检验；纯函数，只吃浮点序列 |
| `evidence.py` / `ledger.py` / `manifest.py` / `reviews.py` | `research/` | 统一证据、试验台账、审计指纹与人工复核 |
| `episodes.py` / `samples.py` / `setup_samples.py` | `research/` | 公共 Episode、样本与 setup 基线构造 |
| `history.py` | `evaluation/` | 分页拉取 + parquet 缓存；唯一有 IO 的模块，行情客户端走 `market.binance` |

### core/alpha_trend_indicator.py（L1，项目自有）

`alpha_trend_indicator(df, atr_multiple=1.0, period=8) -> DataFrame`

- 计算 ATR 通道、MFI、棘轮趋势线，只输出 `alpha_value / trend / is_breakout`。
- 前 `period` 根为 NaN，`trend` 符号即方向，`is_breakout` 标记方向翻转根。
- **不产出任何交易信号**，不感知 zigzag。这是 L1 的唯一事实来源。

### 信号层（L2）已并入 strategy/

原 `alpha_trend_indicator_v2.py` 在 L1 三列之外还输出 `ema200` 与一套单仓状态机
（`long_entry / long_exit / ...` 和 `*_event` 门禁列）。那套逻辑是**策略**而非指标：
它决定何时开仓、何时平仓、浮盈浮亏如何区分，而且不走 `engine.run_backtest`，
没有费用、滑点、屏障、冷却口径。该文件与其测试已删除，等价语义分别由
`strategy/builtins/` 的 `alpha_breakout_flip`（突破翻转）、`alpha_ema200_pyramid`
（EMA200 门禁 + 分层）、`alpha_htf_pyramid`（LTF/HTF 双周期门禁）承担。
指标层只保留 L1 三列，不再输出任何交易信号。

### core/zigzag.py

- `build_zigzag(high, low, trend, is_breakout, datetimes=None) -> list[ZigzagPivot]`
  纯函数核心：只吃数组，不依赖 AlphaTrend 计算过程。
- `build_zigzag_segments(...) -> list[ZigzagSegment]`
  同一核心的段视图：`ZigzagSegment(start_index, end_index, pivot)`，`end_index` 含端点，
  段区间为 `[start_k, start_{k+1}-1]`；`build_zigzag` 是它的折点投影。
- `zigzag_indicator(df, atr_multiple=1.0, period=8) -> ZigzagResult`
  包装器：调用 `alpha_trend_indicator`，在副本上追加 `zigzag` 折线列，返回折点列表与段列表。

### core/trend_bars.py（L3.7，展示事实）

`build_trend_bars(high, low, close, volume, is_breakout, *, settled_index) -> tuple[TrendBar, ...]`

- 纯核心：只吃数组；包装器 `trend_bars_indicator(df, period=8, atr_multiple=1.0,
  settled_index=None)` 调用 `alpha_trend_indicator` 作为唯一事实来源。
- 翻转根归前一段，段区间为 `(anchor, end]`；open/close 取两端翻转根的收盘价，
  high/low 取段内原始极值并用 open/close 夹取，volume 为段内求和。
- 只有 `settled_index` 及之前的 `is_breakout` 才确认；最后一个未完成段延伸到最新一根，
  `is_complete=False`。不产生交易信号、不写证据。
- **与 `zigzag.TrendSegment` 相差一根**：`TrendSegment` 是 `[f_k, f_{k+1}-1]`
  （突破根归新段，供 zigzag/策略）；`TrendBar` 是 `(f_{k-1}, f_k]`
  （翻转根归旧段，供展示）。两者不得互相替换。

### strategy/（L4.7）

| 模块 | 职责 |
| --- | --- |
| `contracts.py` | `ParamSpec` / `ExitMode`（动态/静态/混合离场）/ `SignalFrame`（四个布尔数组 + `cooldown_bars` + `max_concurrent` + `max_per_direction` + 可选 `PyramidPlan`）/ `LimitFills`（首触成交事件：long/short 标志 + 成交价）/ `Barriers`（止损/止盈/到期/`TrailingStop`/逐根结构下限 `trail_stop`）/ `PyramidPlan`（逐层加仓：首层/加仓名义、层数上限、层数计数累计/同时持有、价格模式任意/更优/更不利、可选单层百分比止损与止盈、组合净止盈与净止损）/ `CostModel` / `StrategyTrade`（含 `notional` 与 `pnl`）/ `OpenPosition` / `BacktestOutcome` / `Strategy` Protocol（含 `exit_mode`）/ `validate_exit_mode`（声明与信号一致性校验） |
| `account.py` | 账户模拟展示派生层：`AccountConfig`（初始资金、`fixed_notional`/`strategy_notional`、每笔名义、多空杠杆）、`AccountCurve`、`CurvePoint`、`PnLBreakdown`、`trade_pnl_u` / `trade_notional_u` / `open_position_pnl_u`、`build_pnl_breakdown`、`bar_equity`、`build_account_curve`：按已平仓成交逐根计算已实现权益、回撤与保证金占用，并把已实现损益与帧末浮动损益拆分为含浮动总损益（纯函数）；不进入 `spec_hash`、台账与证据 |
| `analytics.py` | 回测展示派生分析：`build_analytics` 由全量已平仓成交 + 行情帧 + 账户层派生 `BenchmarkStats`（买入持有/超额/相关性/周期序列）、`PeriodicalStats`（CAGR/夏普/Sortino/日周季年盈亏）、`GrowthDeclineStats`（涨势/回撤分段与比较）、`TradeAnalysis`（分布直方图/连续/时间形态/波动幅度）；纯函数，不进入 `spec_hash`、台账与证据 |
| `levels.py` | 策略层共用关键位工具：`visible_pivot_series`（逐 bar 最近已确认同类折点价格）、`visible_pivot_pair_series`（同时给出最近与上一个已确认同类折点，用于 LH/HL 结构过滤）与 `select_key_level_target`（满足 `min_rr` 的最近对侧折点目标） |
| `engine.py` | `run_backtest`：先出场后入场、反向信号同根平旧开新、单仓、收盘成交、固定 1 单位名义；`LimitFills` 非空时在信号出场后、市价入场前按限价成交（要求空仓且该根 low/high 触及限价）；支持可选移动止损（到达 breakeven_r 倍 R 后移保本、按 trail_r 追踪，R 始终以入场止损为分母）与逐根结构止损下限（`trail_stop[i]` 从 i+1 起生效、只收紧）；支持 `cooldown_bars` 按方向冷却、`max_concurrent` 总并发上限与 `max_per_direction` 同方向并发上限（仅 `INDEPENDENT`，0=不限，屏障先处理后释放名额，`INDEPENDENT` 允许多空同时在场）；`PyramidPlan` 非空时由引擎独占管理逐层状态（首层/加仓名义、价格模式过滤、`max_layers` 按累计或同时持有计数、可选单层止损/止盈、收盘组合净止盈/净止损、全平后重置），策略只输出候选信号；返回已平仓成交 + 帧末未平仓 `open_positions`。`run_backtest` 只是 `BacktestStepper.step_to(n-1).outcome()` 的便利封装：`BacktestStepper` 把同一套每根处理顺序（止损→组合止损→逻辑离场→到期→止盈→组合止盈→限价→市价入场→手动动作）做成可逐根推进的状态机，每步返回 `StepResult`（本根开/平仓、在场持仓按收盘估值、已实现/未实现/权益）；`ManualAction`（OpenLong/OpenShort/CloseLong/CloseShort/CloseAll/SetStop/SetTarget）是回放里的手动动作，同样按当根收盘成交，手动平仓记为 `ExitKind.MANUAL`。逐根推进与整段回测必须逐笔一致，由 `tests/test_engine_stepper.py` 守门 |
| `path.py` | `PathMetrics` / `measure_path`：单笔路径统计。行情偏移 `mfe/mae` 取 `[entry, exit]` 极值；持仓偏移 `mfe_pct/mae_pct` 与 `mfe_r/mae_r` 从入场根下一根起算，止损/止盈触发侧截断到出场价，R 口径再按初始止损归一；输出 `bars_to_mfe/bars_to_mae` 与 `path_shape`。无止损时单笔 R 为空，聚合用持仓百分比 |
| `stats.py` | `BacktestStats`、`summarize_trades`（复用 `research/stats.py`）、`equity_curve`；路径分布聚合（R/百分比自适应、MAE 取正热度、capture、giveback、形态计数） |
| `registry.py` | `STRATEGIES` 注册表、`resolve_params` 参数校验（中文报错） |
| `data.py` | `load_corpus`：只读 `.data/klines/{market}/{symbol}_{interval}.parquet`，缺语料抛 `CorpusNotFoundError` |
| `service.py` | 编排：加载 → 70/30 切分 → 跑引擎 → 统计 → 台账；不 import FastAPI |
| `status.py` | 从证据行 + 台账推导研究台状态（draft/pending/failed/passed/retired） |
| `report.py` | 把一次 suite 汇总成 `EvidenceRecord`（R 口径）并写 `evidence/strategies.json` |
| `money_management.py` | 资金管理纯计算：固定风险 / 连胜加码阶梯、并发约束、walk-forward 切分 |
| `money_report.py` | 资金管理对比报告：固定 vs 阶梯 × 并发 1/3/5 × 70-30 切分 × 打乱对照，写 `.data/trade-review/MONEY_MANAGEMENT.md` |
| `alpha_double_break_fvg_report.py` | 2×2 预注册回测：5m→15m、4h FVG、四臂汇总；写 `.data/trade-review/ALPHA_DOUBLE_BREAK_FVG.md/.json`，不写 evidence |
| `alpha_zigzag_fvg_pullback_report.py` | 2×2 预注册回测：AlphaTrend 段确认后回撤到段内首个 FVG 的限价入场 × 回调段首个 FVG 止盈；四臂、净百分比口径；写 `.data/trade-review/ALPHA_ZIGZAG_FVG_PULLBACK.md/.json`，不写 evidence |
| `alpha_breakout_no_overlap_report.py` | 2×2 诊断：正向/反向 × 三线无重叠过滤开/关；v2 出场为折点极值止损 + 固定 3R 止盈；1h/14bp 主检验 + 2021–2024 确认窗口 + 1m 零成本诊断；写 `.data/trade-review/ALPHA_BREAKOUT_NO_OVERLAP_V2*.md/.json`，不写 evidence |
| `alpha_breakout_no_overlap_levels_report.py` | 描述性水平位研究：无重叠确认后中间腿 `P1` 的触及/收盘突破生存率、趋势时长与 MFE/MAE，按距离分层对比 f1/f0；写 `.data/trade-review/ALPHA_BREAKOUT_NO_OVERLAP_LEVELS*.md/.json`，不写 evidence |
| `alpha_fvg_break_report.py` | `alpha_fvg_break` v2 的 5m + 1d HTF 探索性回测：8 主流 + 8 低市值 USDM 永续，14bp、1 天块 bootstrap、70/30 切分；写 `.data/trade-review/ALPHA_FVG_BREAK_5M_1D.md/.json`，不写 evidence |
| `builtins/alpha_flip.py` | `alpha_breakout_flip`（`is_breakout` 翻转，单仓） |
| `builtins/alpha_accel_rebound.py` | `alpha_accel_rebound`：前一段 `|trend| >= min_prior_trend`（默认 8）的 AlphaTrend 翻转根收盘做反弹；止损取翻转确认的前段折点（多前低/空前高），止盈 `reward_multiple` R（默认 1:1）；反向翻转平旧仓，单仓 |
| `builtins/alpha_trend_pyramid.py` | `alpha_trend_pyramid` v1.1.0（AlphaTrend 同向突破逐层加仓；首层 10U、后续每层 100U；同时最多 10 层，层离场释放名额；每层 1% 止损 / 10% 止盈，同根止损优先；只在更有利价格加仓；反向信号忽略；本轮扣成本净盈亏收盘 ≥10U 全平；层状态由引擎 `PyramidPlan` 维护） |
| `builtins/alpha_fade_pyramid.py` | `alpha_fade_pyramid`（AlphaTrend 反向信号逐层加仓；多信号做空、空信号做多；每层 100U；只在更不利价格加仓；每层 +1% 盘中止盈；无单层止损；本轮扣成本净亏损收盘 ≥10U 全平；最多 10 层） |
| `builtins/alpha_fade.py` | `alpha_fade_flip`（S1 结构趋势下逆翻转信号；止损取最近已确认前高/前低，无效跳过；反向翻转根平仓，单仓） |
| `builtins/alpha_flip_risk_sizing.py` | `alpha_flip_risk_sizing` v1.3.0（AlphaTrend 趋势翻转根收盘顺向入场；结构过滤：空头翻转要求当前已确认高点为 LH（低于上一个已确认高点），多头翻转要求当前已确认低点为 HL（高于上一个已确认低点），不满足或缺少上一确认折点则跳过；止损取当时最近已确认前低/前高，不在正确一侧或缺位则跳过；`SignalFrame.sizing=RiskSizingPlan(initial_capital, risk_pct/100, reward_multiple)`：含成本风险距离 d = 价差 + 入场价 × 往返成本率，名义 =（初始资金 + 已实现平仓盈亏）× `risk_pct` × 入场价 ÷ d，使止损净亏损恰为可用资金 `risk_pct`（默认 1%）；引擎按 `reward_multiple × d + 入场价 × 往返成本率` 计算目标价，使止盈净利润恰为风险金额的 `reward_multiple` 倍（默认 10R）；移动止损 `trail_start_r=3` 启动、`trail_distance_r=1` 回撤追踪（R 以含成本 d 计，0=关闭）；时间屏障 `max_hold_bars=500` 到期收盘平仓（0=关闭），兜底目标价 ≤0 的不可达空单，避免无限期持仓；`INDEPENDENT` 不限并发、可多空同持） |
| `builtins/alpha_double_break.py` | `alpha_double_break`（段内 alpha 棘轮二次跌破/升破；alpha 须严格同向推进；止损取段极值，反向突破平仓，单仓）；`alpha_double_break_v2`（同一状态机 + 事件须仍处于段起点有利一侧：多头段 `close > 起点收盘`、空头段 `close <`，不合格事件不计数）；`alpha_double_break_v3`（V2 + `risk_reward=3.0`，按入场到段极值止损的距离定义 1R，止盈放 3R；`exit_on_reversal=False` 关闭 V2 的反向突破出场）；`alpha_double_break_v4`（V2 入场/止损 + 无止盈 + 1R 保本移动止损，关闭反向突破出场） |
| `builtins/alpha_double_break_fvg.py` | `alpha_double_break_fvg`（V3 + 同向 4h FVG 过滤；`fvg_enabled`/`target_rr` 覆盖 2×2；段极值止损，单仓；`requires_htf=True`，默认 `htf_minutes=240`） |
| `builtins/alpha_fvg_break.py` | `alpha_fvg_break` v2.0.0：看多段内看跌 FVG 与收盘跌破 `alpha_value` 在 ±1 根缓冲内同时成立时做空（看空段镜像做多）；**HTF AlphaTrend 趋势过滤**（`requires_htf=True`，`htf_minutes` 默认 0=自动上一级）：信号根收盘时取最后一根已收盘 HTF bar 的 `trend`，`>0` 只做多、`<0` 只做空、`==0` 多空都不做；只过滤入场，不改止损/离场/持仓；止损 = 当前趋势段极值（做空段内最高 high / 做多段内最低 low，含入场根，无缓冲）；无固定止盈，下一次反向翻转根收盘离场；`INDEPENDENT`，`max_concurrent=2`、`max_per_direction=1`（1 多 + 1 空）；口径见 `.memory/60-preregistration-alpha-fvg-break-htf-v2.md` |
| `builtins/htf_pullback.py` | `htf_pullback`（上位周期 HH/LL 锚点 + 执行周期回调衰竭 HL/LH；锚点极值止损、结构出场，单仓）；`htf_pullback_v2`（V1 + 上位周期状态翻转为 HH+HL/LH+LL 时锚点立即失效 + 入场到最近对侧折点距离 ≥ `min_reward_risk` × 止损距离）；`htf_pullback_v3`（V1 入场 + 执行周期回调极值与 HTF 最近确认摆动点取更宽者为止损 + 结构出场仅在浮盈时生效；`risk_pct` 仅用于回测响应的单标的账户模拟，初始 10,000U、按当前权益百分比下注） |
| `builtins/setups.py` | S1/S2/S3：复用 `analysis/setups`，1/2 ATR 屏障，下个折点到期 |
| `builtins/zone.py` | H3：4h 趋势掩码 + 1h 回撤区间，无期限、帧末按收盘计入 |
| `builtins/smc.py` | SMC1 扫单 / SMC2 订单块：结构止损，pool/固定 R，200 根超时 |
| `builtins/smc_structure_fvg.py` | `smc_structure_fvg`：BOS/CHoCH 收盘突破后，突破根或下一根形成同向 FVG 时市价入场；入场价 ∓1% 止损、+1R 后保本并按 1R（1%）追踪、无固定止盈；每笔独立，最多同时 3 笔（`max_concurrent=3`） |
| `builtins/trendline.py` | 趋势线突破关键位：确认 Zigzag 趋势线收盘突破；止损破线 ±0.5 ATR，目标最近对侧关键位，要求 min_rr；不固定 R |
| `builtins/breakout_trend.py` | `breakout_trend_long`：1h 收盘破前 20 根高点 + 收盘 > EMA200 且 EMA200 上行；止损/追踪 = 最近确认 swing low − 0.5 ATR；48 根到期；单仓 + 冷却 24 根；只做多 |
| `builtins/symmetric_triangle.py` | `symmetric_triangle_breakout`：4h 已确认对称三角形按突破方向入场；确认根收盘成交；`stop_atr`（默认 1）止损、`target_r`（默认 3R）目标、72 根到期；每笔独立持仓（`INDEPENDENT`）；形态参数用 `DEFAULT_PATTERN_SPEC`，`min_score` 可由参数覆盖；同根多空冲突整根放弃；口径见 `.memory/27-preregistration-symmetric-triangle.md` |
| `builtins/daily_bias_structure.py` | `daily_bias_trend_pullback` / `daily_bias_countertrend_retest`：5m 执行、1d 前一日日K实体定偏向（`requires_htf=True`，`htf_minutes=1440`）。顺势回踩 = 结构同向 + 回抽 EMA200 + AlphaTrend 重新同向且收盘越过 `alpha_value`；逆势转折 = 结构反向 + 首次 LH/HL 确认后回抽该折点 + AlphaTrend 重新同向且收盘越过 `alpha_value`。止损取关键位 ± `stop_buffer_atr`，止盈取满足 `min_rr` 的最近对侧已确认折点；日偏向反转平仓；单仓。口径见 `.memory/28-preregistration-daily-bias-structure.md` |
| `builtins/alpha_zigzag_fvg_pullback.py` | `alpha_zigzag_fvg_pullback`：线段确认后做已确认段方向（base `invert=1`）；段内首个同向 FVG 近端边缘挂限价，首触成交；止盈放回调段首个反向 FVG；无 FVG 回退到反转根收盘；下一反转收盘出场、无价格止损；单仓 |
| `builtins/alpha_breakout_no_overlap.py` | `alpha_breakout_no_overlap`：折点确认根做新段方向；仅当最近三条折点腿（折点价格区间）没有共同价格区域时入场；止损取最近反向确认折点极值并固定不动，止盈按 `risk_reward`（默认 3）倍 R；取消反向突破平仓、单仓；`require_no_overlap=0` 关闭过滤器；`invert=1` 为镜像 |
| `builtins/smc_zigzag_sweep_choch.py` | `smc_zigzag_sweep_choch`：外层价格 ZigZag 最近两个高点/低点近似等高/等低（`eq_tolerance_atr`）→ 反向刺破池线（扫流动性）→ 内层价格 ZigZag 最后抬升/降低折点（缺失回退外层中间折点）被收盘突破（看跌/看涨 CHoCH）且位移 ≥ `min_drop_atr` → 并行等待两类回踩区：破位点区（CHoCH 参考位本身，支撑阻力转换，默认 `sr_retest=1` 开启）或 `fvg_bars` 内形成的同向 FVG 区（默认直接以 FVG 为回踩区；`require_ob_overlap=1` 时要求与 OB 有正宽度重合交集）→ 任一区被首次回踩触及且未收盘击穿各自远端时市价入场；可选 RSI 背离与 RSI 50 中轴过滤；止损为扫盘极值 ∓ `stop_buffer_atr`×ATR，目标 pool/2R/3R 且满足 `min_rr`；`STATIC` + `SINGLE` + `DROP`，支持全部周期、多空可切；口径见 `.memory/94-strategy-smc-zigzag-sweep-choch.md` |

策略是**向量化布尔信号**而不是 `on_bar` 对象：可纯函数测试、与指标层同构、天然无前视；
持仓状态机只在 `engine.py` 出现一次。

**限价成交（`LimitFills`）是成交事件，不是逐根活动挂单**：策略只在「首触根」置位，
价格即限价；引擎校验该根必须空仓、且 `low <= 限价`（多）/ `high >= 限价`（空），
然后按限价记账。成交根不判止盈（引擎跳过入场根本身），同一根不得同时有成交事件与
市价信号。成交事件无订单状态，因此没有「止盈后同一挂单再次成交」的问题。

**逐层加仓（`PyramidPlan`）是引擎级状态，不是策略内的第二套状态机**：策略只输出
同向候选信号，`PyramidPlan` 声明首层/加仓名义、层数上限、价格模式（任意/更优/
更不利）、可选单层百分比止损与止盈、组合净止盈与净止损；引擎负责层数、最后成交价、
已实现盈亏与在场合计净盈亏。反向候选信号在一轮内直接忽略；全部层离场后本轮结束，
下一次信号重新按首层名义开仓。与 `Barriers` / `LimitFills` / `cooldown_bars` 互斥，
避免两套止损或成交语义叠加。

**风险定仓（`RiskSizingPlan`）同样是引擎级状态**：与 `PyramidPlan` 互斥，不替代
固定 1 单位名义的默认口径；策略声明 `SignalFrame.sizing=RiskSizingPlan(initial_capital,
risk, reward_multiple?)`。引擎在每次入场当根用「初始资金 + 已实现平仓盈亏」作为可用
资金，并把往返成本折成价格距离并入风险单位：`d = |入场价 − 止损价| + 入场价 ×
round_trip`；名义价值 = 可用资金 × `risk` × 入场价 ÷ d，使触发止损时净亏损恰为风险
金额。`reward_multiple` 非空时引擎以 `reward_multiple × d + 入场价 × round_trip`
取代 `Barriers.target` 计算目标价，使止盈净利润恰为 `reward_multiple` × 风险金额；
交易 R 口径以 d 为单位（止损 -1R、止盈 +reward_multiple R）。同根出场先结算，因此
当根新入场能看到当根已实现盈亏；在仓浮盈亏与保证金不占用可用资金；可用资金 ≤ 0 时
跳过新入场，已有持仓不受影响。启用 `sizing` 的每个入场根必须有有效价格止损（缺失
或距离为 0 报错）；`TrailingStop` 的 R 追踪在存在 `risk_basis` 时以含成本距离 d 为
风险单位，否则沿用 |entry − initial_stop|。

**离场类型（`ExitMode`）是策略声明的一部分，不只是文档分类**：

| 模式 | 含义 | 契约约束 |
| --- | --- | --- |
| `dynamic` | 入场时不预设价格止损/止盈，行情条件不再支持持仓时离场 | 必须输出 `exit_*`；不得声明 `Barriers` 的价格止损/止盈/移动止损或 `PyramidPlan` |
| `static` | 入场时定好止损/止盈，只等价格触发 | 不得输出 `exit_*`；每个入场根（含限价成交根）必须有价格止损或止盈；金字塔策略须有 `stop_pct` 或 `take_profit_pct` |
| `hybrid` | 预设止损/止盈，同时按行情条件动态离场 | 不额外限制，但行为上应同时具备两类离场机制 |

`validate_exit_mode(strategy.exit_mode, signals)` 在 `service.run_query` 生成信号后、
撮合前调用；声明与实际信号不符直接 `ValueError`，避免「声明是静态、实际偷偷动态」
或「声明动态、却永远不离场」。同一根内的离场优先级固定为：
**止损（含移动/结构止损）> 金字塔组合止损 `max_loss_net` > 逻辑离场 `exit_*` >
到期 > 止盈 > 金字塔组合止盈 `target_net`**。止损先于一切是风控要求；逻辑离场先于
止盈是因为「趋势不再支持」比价格目标更早失效；到期先于止盈是时间屏障优先。


**最大并发（`SignalFrame.max_concurrent` / `max_per_direction`）同样是引擎级状态**：
`0` 表示不限，只对 `INDEPENDENT` 生效（`SINGLE` 天然最多 1 笔）。`max_concurrent`
限制总持仓笔数；`max_per_direction` 限制同一方向（多/空各自计数）的同时持仓笔数，
两者可同时设置（如 `max_concurrent=2` + `max_per_direction=1` 表示最多 1 多 + 1 空）。
引擎在每根收盘先处理屏障与显式出场，再处理新入场，因此当根止损/止盈释放的名额可被
同一根收盘的新信号使用；达到任一上限时新入场直接丢弃，不排队。`INDEPENDENT` 允许
多空同时在场。`PyramidPlan` 用 `max_layers`（`slot_mode=concurrent`）表达并发上限，
与二者互斥，避免计数口径叠加。

`alpha_double_break_fvg_report.py` 是**研究诊断**，不接 API：同一份 15m 信号跑
`FVG 开/关 × 3R/无目标` 四臂，5m 缓存重采样 15m、4h 缓存做 FVG/ATR；写
`.data/trade-review/`，不写 evidence、不追加台账。预注册见
`.memory/18-preregistration-alpha-double-break-fvg.md`。

### replay/（L4.10 逐根回放）

把「某一根收盘时能看到什么」和「此时账户怎么样」分开，再由 server 合成一帧。

| 模块 | 职责 |
| --- | --- |
| `replay/session.py` | `ReplaySession`：市场视图。构造时对整段行情做一次 `prepare_inputs`（`settled_index = n-2`，最后一根未收盘不参与回放），时间轴为 numpy；`frame(i)` 返回 `ReplayFrame(index, time, snapshot)`，内部 LRU 缓存；`seek(ts)` 按「不晚于 ts 的最后一根」把时间戳映射为下标，切周期靠它而不是靠 bar 下标。`length = settled_index + 1` 是可回放的根数 |
| `replay/trader.py` | `ReplayTrader`：持仓视图，包住 `BacktestStepper`。`ReplayMode.MANUAL` 只接受手动动作、`STRATEGY` 只按策略信号自动推进，一个会话只能是一种模式。行情与信号都先裁到 `length` 根；`step(manual)` 推进一根、`step_to(i)` 跨多根（手动模式下等价于空仓等待，止损止盈照常触发）、`account()` 不推进只读当前估值；输出 `ReplayAccount`（已实现/未实现/权益 U、在场持仓、本根开平仓），所有金额按 `unit_notional` 从「单位名义」换算成 U |

接入面：`server/replay.py` 把两层拼成一帧（`index` 与 `manual` 互斥，同给即 422；手动动作按
「会话所在根」的收盘价生效），会话过期/被淘汰时删除返回 404。前端 `frontends/chart/src/replay.ts` 是与 DOM
解耦的播放器状态机（1/4/10 根每秒、在途不重发、`play()` 立即推进第一根、`seek` 先暂停），
`replayChart.ts` 在每帧把整窗行情裁到游标并清空带未来信息的结构（折点/形态/SMC/趋势速度），
`replayPanel.ts` 负责开平仓按钮、账户/持仓/成交与权益曲线；`ChartView.setReplayPinned` 让 `render`
走「只换数据、贴住右边缘、不写视图缓存」的回放分支。

三道门禁（`tests/test_replay_session.py`）：① 预计算路径的每一帧必须与 `snapshot_from_frame(df, as_of_index=i)` 的物理截断逐位一致（`snapshot_hash` 相等）；② 同一下标两次取帧结果相同；③ 左端截断反例——EMA 有无穷记忆，只算最近 W 根得不到同一结果，钉死「必须整段预计算、不能滑窗」。

### 行情身份（L0 叶子层）

`src/chart_pattern_recognition/core/instruments.py` 是 `Market` 与 `Instrument` 的唯一来源，
不依赖任何项目模块，供 `server` / `strategy` / `evaluation` / `cli` 共同导入：

- `Market = SPOT | USDM | COINM`；本版本只支持 `SPOT`、`USDM`，`COINM` 仅保留枚举与解析入口。
- `Instrument(market, symbol)`，`symbol` 必须是 Binance 官方 symbol；规范键为
  `binance:{market}:{symbol}`。
- `.P` 只是输入/展示别名：`BTCUSDT` → spot、`BTCUSDT.P` → usdm 永续、
  `BTCUSD.P` → coinm 的 `BTCUSD_PERP`（暂不支持）。别名只在前后端/CLI 输入边界解析，
  不得写入缓存、spec、台账或 API 参数。
- 后端 API 必须显式传 `market` + 官方 `symbol`，不再自动“先现货后合约”。

### server/

| 模块 | 职责 |
| --- | --- |
| `binance.py` | Binance 公共 REST 行情拉取与解析：显式指定 `Instrument`（现货 / U 本位永续），不再自动回退；`fetch_klines_range` 按闭区间分页（单页 ≤1000）；`fetch_ticker_24hr` 拉取指定市场 24hr 全量 ticker，统一抛 `BinanceError` |
| `tickers.py` | 自选列表批量行情：`TickerService` 拉取 24hr ticker 全量快照、解析为 `TickerQuote(symbol, price, change)`，按市场做 5s `TtlCache`；现货与 U 本位分别缓存，币本位拒绝；不参与图表/结构计算 |
| `ticker_schemas.py` | 批量 ticker DTO：`TickerResponse(market, at, tickers[])`，`change` 为小数（0.01 = 1%） |
| `cache.py` | 进程内 TTL 缓存 `TtlCache`：过期判断、容量上限、同 key 单飞（并发只允许一个调用者执行工厂），时钟可注入 |
| `keepalive.py` | 连接保活 `ConnectionKeepalive`：活跃期内每 4 秒 ping，`idle_timeout` 后自动停；时钟与 ping 可注入 |
| `klines_store.py` | 磁盘缓存 `KlineStore`：`.data/klines/{market}/{symbol}_{interval}.parquet`，只存已收盘 K 线，按相邻间距判定缺口（固定周期用向量化比较，避免长缓存 Python 逐对循环），记录头部核实下界 `earliest_verified`；`continuous_start` 定位最后一个空洞之后的可用起点 |
| `quotes.py` | 行情读取编排 `load_ohlcv`：内存 → 磁盘 → 缺口补拉，缓存键为 `(instrument, interval, limit, include_forming)`；`include_forming=False` 只返回已收盘 K 线，缓存已含最新应收盘 bar 时不触网，仅收盘边界且缺失时补拉；尾部失败时返回 `stale/last_bar_time/age_seconds/warning`；`load_cached_ohlcv` 只读磁盘缓存（全部连续已收盘 K 线，`continuous_start` 裁头部缺口，不触网），供回测 `all_history` 使用 |
| `market_cap.py` | USDT-M 合约对应币种市值：主源 `openInterestHist` 的 `CMCCirculatingSupply` × 隐含价格（`sumOpenInterestValue/sumOpenInterest`，`1000PEPE`/`1MBABYDOGE` 等乘数合约统一换算回基础币单价与基础币供应量）；CoinGecko Demo 兜底 `/coins/markets`（API Key 从 `COINGECKO_DEMO_API_KEY` 读取，缺失时匿名）；UTC 日快照落 `.data/market_cap/{symbol}.parquet`（同一 UTC 日覆盖、内存 5 分钟 TTL 负缓存）；`resolve_market_cap` 主源→兜底，`current_market_cap` 失败返回 `None`，`backfill_market_cap_history` 用 `market_chart/range` 回补历史日快照 |
| `schemas.py` | API 层 Pydantic DTO（Bar / TrendBar / AlphaPoint / Pivot / Pattern / SmcDTO / TrendSpeedDTO / ChartResponse / Study 系列 / MarketOverviewResponse / 研究面 DTO） |
| `studies.py` | 纯组装层：给定同一窗口的 DataFrame 与 `StudySpec`（常规 `{kind, period, atr_multiple}`；`squeeze_momentum` 另带 `SqueezeSpec(bb_length, bb_multiple, kc_length, kc_multiple, use_true_range)`）列表，按 `spec.key` 去重计算 AlphaTrend/Zigzag/趋势通道/缠论结构/squeeze_momentum，输出带标签折点、最近 N 条通道线、缠论结构或挤压动量数据集；`daily_ohlc` 从额外传入的 1d 帧裁剪与窗口首尾 UTC 自然日相交的日线 OHLC，`squeeze_momentum` 直接调 `squeeze_momentum()` 只保留动量有效样本，两者都不触发 zigzag；不 import FastAPI |
| `convergence.py` | 收敛监控 API：`GET /api/convergence/{candidates,events,status,stream}`、`POST /candidates/{id}/disposition`、`PUT /candidates/{id}/favorite`、`GET/PUT /settings`、`POST /cleanup`；SSE 以 0.5s 轮询 SQLite 实现，边界价按请求时刻重算；只读写候选库，不触发扫描 |
| `convergence_schemas.py` | 收敛监控 DTO：候选、锚点、事件、心跳、设置、处置请求与状态 |
| `social.py` | 发帖队列 API：`POST /api/social/outbox` 接收前端确认的文案 + PNG，`GET /outbox` 查询，`POST /outbox/{id}/{sent,failed}` 由 Agent 回写结果；只读写 `.data/social/outbox`，不直接操作浏览器 |
| `social_schemas.py` | 发帖队列 DTO：创建请求、队列项、发送成功/失败回写请求 |
| `replay.py` | 逐根回放会话编排：`ReplaySessionStore`（TTL 1800s + LRU 上限 16，淘汰即关闭会话）、`create_session`（钉住图表窗口、策略参数解析、手动模式 `unit_notional=1`）、`step`（按 index 跨步或推进一根并应用手动动作）、`to_manual_action`（字段白名单：`open_*` 必须 `notional`，`set_*` 必须 `price`）、`delete_session`；账户 DTO 在此换算成 U |
| `replay_schemas.py` | 回放 API 的 Pydantic DTO：会话请求/响应、手动动作、单步请求、持仓、成交、账户、帧响应 |
| `app.py` | FastAPI 应用，`GET /api/chart`（bars/pivots/patterns/smc/trend_speed；`start` 单独给出时覆盖到最新，`start`+`end` 闭区间上限 5000 根）、`GET /api/ticker`（按市场批量返回自选最新价与 24h 涨跌幅）、`GET /api/trend-bars`（AlphaTrend 翻转切段后的趋势 K 线，横轴为段序号）、`POST /api/studies`（与 chart 同窗口，批量计算指标实例数据）、`GET /api/overview`（symbol 级固定五周期事实行；单周期失败为该行 error）、`GET /api/strategies`、`POST /api/backtest`、`POST /api/replay/session`、`POST /api/replay/step`、`DELETE /api/replay/session/{id}`、`GET /api/research/strategies`、`/overview`、`/trials`，参数校验 + 上游异常转 502 |
| `research.py` | 只读 `evidence/*.json`、`trials.jsonl` 与 `evidence/samples/*.jsonl`；整理看板/台账/样本，并按样本切行情窗口；不做统计 |
| `query_api.py` | 服务器只读查询面：`/api/health`（开放）与 `/api/query/*`（Bearer token）；衍生品 parquet、前向 JSONL、交易账本与 jobs 运行记录统一 `limit + cursor` 分页；`capabilities` 给出每个数据集的行数/首末时间/保留窗口 |

只读公开行情接口，不需要 API Key。行情源可替换：`app` 通过模块级 `load_ohlcv`
取行情，测试用 monkeypatch 注入假数据，不触网。

**行情读取三层**（`quotes.load_ohlcv`）：

1. 内存 `TtlCache`：键 `(instrument, interval, limit, include_forming)`，10 秒；吸收突发与并行请求。
2. 磁盘 `KlineStore`：只存已收盘 K 线（`open_time + step <= now`），未收盘的当前 bar
   只存在于内存与响应中，绝不落盘。
3. Binance：只补缺口。覆盖不用 `min/max`，而是扫描相邻 `time` 的间距——`diff > step`
   即中间缺 `[prev+step, next-step]`。头部缺口可能是交易对上市前本无数据，故记录
   `earliest_verified`，核实一次后不再重复请求。只有"窗口起点早于已知最早 K 线"的缺口
   才算上市前空档；窗口起点落在已有数据区间内时，起点处的缺口是缓存漏拉的真实空洞，
   必须补拉，否则会返回残缺窗口（limit=1000 只回几根）。

   交易所自身的历史空洞（如 Binance 2018-02-08、2019-08-15、2020-02-19 的全站停机）
   补拉必然为空。此时不报错、也不合成：窗口起点自动后移到**最后一个**空洞之后的
   第一根真实 K 线（`continuous_start`），更早的 K 线不再返回，保证序列连续。原始
   parquet 保留全部真实数据，不做删除；`cache_inventory` 与数据指纹仍按原始 parquet
   统计，缺口率保留真实空洞。`OhlcvResult.trimmed_start` 暴露后移后的起点（未后移为
   None）。离线 `--offline` 与 `strategy.data.load_corpus` 使用同一规则。

稳态成本：`include_forming=True`（默认）且磁盘已覆盖窗口时，每次请求只拉 2 根
（最后一根已收盘 + 当前未收盘），而不是每次 500/1000 根。`include_forming=False`
只返回已收盘 K 线：按 `now` 计算最新应收盘 bar
`shift_open(interval, bar_open(interval, now), -1)`；磁盘已覆盖目标窗口时完全不触网
（内存 TTL 过期后重读磁盘也不补拉），只有新 bar 已收盘且缓存缺失/历史窗口有缺口时
才通过 `fetch_klines_range` 补齐。补拉后仍缺的内部空洞按上述规则后移起点；窗口内没有任何
可用 K 线 → 502；显式 `market`
时尾部请求失败且磁盘完整，降级为纯缓存响应，并在响应中返回
`stale / last_bar_time / data_age_seconds / warning`。缓存最后一根已收盘 K 线
滞后超过 2 个周期即标记 `stale=true`，前端在对应面板头部状态与错误框提示“缓存数据”，
不再静默展示旧 K 线。并发补拉按 `(market, symbol, interval)`
用 `KlineStore.session()` 串行化（单进程假设，多 worker 可能重复拉取但不会写坏文件）。

连接保活：Binance 前置 nginx 空闲约 5 秒即断开 keep-alive，而内存 TTL 是 10 秒，
不做保活时几乎每次缓存过期都要重做 DNS+TCP+TLS（实测 700–1400ms）。应用 lifespan 启动
`ConnectionKeepalive`，每 4 秒 ping 一次最近使用的市场；5 分钟无请求后停止 ping，
连接自然回收，下一次请求重新登记。请求路径仍复用进程级 `shared_client()` 连接池。

### social/

`social/outbox.py`：文件系统发帖队列。每条请求一个目录（`request.json + card.png`），
临时目录 + rename 原子写入；状态 `pending -> sent | failed`，failed 允许人工重试为 sent。
队列只负责落盘与状态流转，不调用浏览器、不发网络请求。图片限制 8MB 且必须是 PNG；
symbol/market/interval 复用 `Instrument` 与 `SUPPORTED_INTERVALS` 校验。

### frontends/chart/

Vite + TypeScript 单页应用（`index.html`），`lightweight-charts` v5 渲染图表终端：

- 分享卡片与发帖队列（2026-12-15）：`shareCard.ts` 负责尺寸/布局/文案纯逻辑，
  `chart.takeScreenshot(true)` 导出含 primitives 的画布，`shareCardRender.ts` 合成品牌卡片；
  `contentDraft.ts` 从确认折点/形态/趋势速度/收敛候选生成结构、收敛、复盘三种草稿；
  `socialPost.ts` 校验并生成队列载荷，弹窗经 `ConfirmDialog` 人工确认后
  `POST /api/social/outbox`，由 Agent 处理队列并回写结果；`socialPanel.ts` 是侧栏队列视图，
  展示 pending/sent/failed、卡片缩略图与帖子链接，面板打开时 15s 轮询刷新。
- 运行态分层（2026-12-15）：`main.ts` 只做组合根与事件转接；`elements.ts` 集中声明页面元素；
  `chartController.ts` 负责加载/刷新/模式切换与请求守卫，`activeChartSession.ts` 保存活动面板上下文，
  `panePresenter.ts` 与 `activeViewSync.ts` 分离单面板渲染和活动面板联动，`chartModeUi.ts`
  负责时间/趋势头部与容器显隐；`indicatorController.ts` + `legendView.ts` 负责指标与图例，
  `strategyDesk.ts` 负责策略回测、结果抽屉与覆盖层。跨控制器只通过注入的回调协作。
- 顶部：symbol、周期分段、时间/趋势模式切换、加载按钮，「指标 / 策略 / 复盘」入口，以及「自动刷新」下拉（30 秒 / 60 秒 / 不刷新）
- 图例区：一行一个指标实例/策略，支持显隐、参数弹窗、移除；指标行右侧显示该实例的
  实时读数（跟随十字光标，移出后回到最新一根），策略行显示运行状态与总损益
- 读数条：右上角只保留标的/周期 + OHLC + 涨跌幅/振幅；指标值按 `instanceId` 聚合到
  对应图例行，趋势通道显示当前下沿/上沿，Zigzag 显示最近折点与标签，缠论显示最近笔方向
  与幅度、线段方向、中枢区间和最近信号，挤压动量显示动量与挤压状态，成交量显示 Vol；
  纯逻辑在 `frontends/chart/src/indicatorReadouts.ts`，由 `ChartView` 推送、`frontends/chart/src/legendView.ts`
  写回图例行 DOM
- 指标实例：每个实例有稳定 `instanceId`，同类型可添加多次，参数互不影响（TradingView 模型）。
  AlphaTrend / Zigzag / 趋势通道 / 结构健康度 / 缠论 / 日线 OHLC / Squeeze Momentum 走
  `POST /api/studies` 的服务端 study 数据；EMA/成交量由前端从已加载 K 线计算。
  `SMC` / `Volume` / `Squeeze Momentum` / `日内日线 OHLC` / `结构健康度` 是单例，其余可多实例。
  实例状态存 `cpr.indicators.v2`，旧 `cpr.indicators.v1` 读取后迁移并删除
- 趋势 K 线模式：图表页顶部的「时间 / 趋势」切换复用同一份 symbol/interval 上下文；
  趋势模式只读展示 `/api/trend-bars`，`ChartView` 与 `TrendChartView` 实例分开，
  横轴用固定步长合成时间戳实现等宽序数轴，刻度/十字光标只显示段号，真实时间在读数里；
  未完成段用空心蜡烛 + LIVE 标记，`period` / `multiple` 与「未完成段」开关持久化；
  点击「时间」切回主图，趋势模式不改变任何指标、策略或证据。
- SMC 结构标注：`/api/chart` 的 `smc` 字段提供 BOS/CHoCH、dealing range 与未扫流动性池；
  `frontends/chart/src/smcLayer.ts` 用 series primitive 绘制，作为「SMC 结构」指标可显隐；
  只做结构标注，不产生交易信号
- 交易时段：`frontends/chart/src/sessions.ts` 按纽约时钟生成 ICT killzone 窗口（亚洲 20–00、
  伦敦 02–05、纽约 07–10、伦敦收盘 10–12），自动处理夏令时；`frontends/chart/src/sessionLayer.ts`
  用 series primitive 绘制背景色带与最近亚洲区间高低点。作为「交易时段」单例指标可显隐，
  `showAsiaRange` 只影响展示；不产生交易信号
- 日内日线 OHLC：`/api/studies` 的 `daily_ohlc` study 返回与当前窗口相交的 UTC 自然日
  日线 OHLC（服务端按窗口首尾 UTC 日加载 1d 行情，1d 及以上周期不额外请求、返回空 bars）；
  `frontends/chart/src/dailyOhlc.ts` 负责自然日归一与配色（开/收按日线涨跌：上绿、下红、平灰，
  最高/最低统一灰色），`frontends/chart/src/dailyOhlcLayer.ts` 用 series primitive 在每个自然日
  区间的整段 K 线上画四条水平虚线；仅日内周期显示，1d 及以上自动隐藏，回放期清除，
  只做价位标注不产生交易信号
- 挤压动量（Squeeze Momentum）：`/api/studies` 的 `squeeze_momentum` study 用
  `core/squeeze_momentum.py` 计算，返回动量有效段逐根 `{time, momentum, state}`（−1 释放 /
  0 无挤压 / 1 挤压中）；参数 `bbLength` / `bbMultiple` / `kcLength` / `kcMultiple` /
  `useTrueRange` 全部进入 study key（`squeeze_momentum:bbLength:bbMultiple:kcLength:kcMultiple:useTrueRange`），
  改动任一都会重新请求，与后端 `StudySpec.key` 逐字符一致。
  `frontends/chart/src/indicatorRender.ts` 生成柱体四态配色（亮绿/深绿/红/暗红，对齐 Pine 的
  lime/green/red/maroon，首根用 `nz(val[1]) = 0`）和逐根出现的零轴状态圆点
  （逐根绘制；挤压中亮白、无挤压蓝、已释放灰；Pine 黑色在深色主题换成亮白）与「动量」图例读数
  （预格式化 `x.xx · 挤压中/已释放/无挤压`）。`ChartView.setSqueezeMomentum` 在独立副图渲染：
  柱体 HistogramSeries + 不可见的零值 LineSeries 挂 `createSeriesMarkers` 让圆点落在零轴；
  与成交量同时可见时固定成交量在 pane 1、挤压动量在 pane 2，
  副图组合变化时整组移除并按序重建（轻量图表会在最后一个 series 移除后自动删空 pane），
  数据更新只就地 `setData`。只做展示，不产生交易信号
- 趋势速度：`/api/chart` 的 `trend_speed` 字段提供最近一段高低点的速度事实；
  `frontends/chart/src/trendSpeedLayer.ts` 绘制高点/低点两条拟合轨道线，右侧「趋势速度」抽屉
  展示结构分类、速度、累计幅度、通道宽度与 R²。轨道线随抽屉开合显隐，不进入指标系统
- 趋势通道：复合 study，自带自己的 AlphaTrend + Zigzag 计算与骨架。study 返回该实例的
  AlphaTrend 点、带 HH/HL 标签的 Zigzag 折点、最近 N 条上/下沿线与顺势破线事件；
  `frontends/chart/src/indicatorRender.ts` 生成骨架、通道线与 marker 描述，`frontends/chart/src/chart.ts` 按实例 id
  upsert 叠加层。与独立 Zigzag/AlphaTrend 实例互不影响，可同时显示多套折点结构；
  `lineCount`（默认 2）与 `showBreaks` 只影响展示，不触发重新计算；只做图表展示，不产生交易信号
- 结构健康度（SHI）：`/api/studies` 的 `structure_health` study 逐根返回当前笔的侵蚀等级
  （pending/invalid/healthy/watch/alert/failed、side、ratio、amplitude_atr）；规则在
  `src/chart_pattern_recognition/analysis/structure_health.py`（纯函数），服务端只做逐根推进，
  不做任何统计推断。`frontends/chart/src/structureHealthLayer.ts` 用 series primitive 画整高背景色带，
  作为「结构健康度」单例指标默认关闭。只做状态标注，不产生交易信号；
  六档口径与验证门见 `.memory/33-indicator-structure-health.md`
- 缠论结构：`/api/studies` 的 `chanlun` study 返回笔/线段/中枢/走势/背驰/三类买卖点；
  `frontends/chart/src/chanlunLayer.ts` 为每个实例挂载独立 series primitive 画中枢矩形，笔走单色
  overlay polyline（未确认末笔虚线），线段逐段生成 overlay 并按方向取色（向上绿
  `#34d399`、向下玫红 `#fb7185`），买卖点/背驰走 markers；图例读数显示最近笔方向与
  幅度、线段方向与笔数、中枢 `[ZD, ZG]` 与最近信号。`showBi` / `showSegments` / `showZhongshu` /
  `showSignals` / `showDivergence` 只是展示开关，不改变 study key；实例隐藏或进入回放时
  销毁 primitive，退出回放后按渲染计划重建。选区报告中的「Zigzag 折线段」是相邻确认
  折点腿，不是缠论线段。只做结构标注，不产生交易信号；
  口径见 `.memory/55-chanlun-indicator-spec.md`
- 分型线段原型（实验）：`frontends/chart/src/fractalSegments.ts` 从 `chanlun` study 的已确认笔本地
  计算「全局特征序列分型 + 顶底交替」线段，作为「分型线段原型」单例指标以橙色虚线
  叠加；不新增 API、不参与正式线段/策略，只用于与正式线段对照。
- 策略：`/api/strategies` 读取注册表；添加后按当前 symbol/interval 调 `/api/backtest`，
  交易标记按策略颜色叠加；帧末仍未平仓的持仓单独返回 `open_positions`，图上画入场箭头
  与最后一根的「持」标记，`exit_kind=open` 的估值成交不再画伪造的出场方块；
  图下方结果抽屉「概览」按 TradingView 结构重组：顶部为 `表现 / 回撤` 视图与 `$ / %`
  单位切换、图例开关（累计损益 / 买入和持有 / 追加保证金），主图由 `backtestCharts.ts`
  的纯 SVG 生成器绘制（表现含策略+基准曲线与保证金标记，回撤为回撤面积）；摘要卡 6 张
  （已实现损益 / 浮动损益 / 总损益（含浮动）三张账户 U 卡 + 最大回撤 / 盈利交易 / 盈利因子；
  盈亏拆分来自 `pnl_breakdown`：已实现排除 `exit_kind=open`，浮动按帧末 `open_positions`
  最后收盘估值并扣往返成本，研究统计仍只按已有 `trades` 口径）；
  「所有指标」含 5 个子页签：明细（毛利润 / 毛亏损 / 盈利因子 / 手续费与滑点 / 单笔极值 /
  利润和亏损按方向 / 盈亏归因 / 胜负结构）、期刊（CAGR / 总回报 / 夏普 / Sortino +
  日周季年周期盈亏图）、基准（策略 / 买入持有 / 超额 / 相关性 + 周期对比图）、保证金使用
  （效率 / 平均占用 / 追加保证金 / 总清算量 / 杠杆 + 利用率图）、增长与衰退（平均持续时间 /
  最大回撤 / 当前状态 / 比较 + 分段图）；展示行与格式化在 `backtestMetrics.ts` 纯函数中，
  DTO 类型见 `frontends/chart/src/types.ts` 的 `BacktestAnalytics`；交易清单、路径、研究记录页签保留；
  新增「交易分析」页签：分布（预期 / 异常值损益 / 胜率 / 盈亏平衡点 / 平均与最大盈亏 +
  全部/做多/做空收益分布直方图）、连续（最长/平均连胜连败 + 连胜连败图 + 涨幅榜/跌幅榜）、
  时间形态（最佳入场时间/日期/月份 / 平均持仓时长 + 小时/日/个月柱状图）、波动幅度
  （最大/平均有利与不利偏差 / 比值 + 逐笔 net/mfe/mae 交易波动图），展示行在
  `backtestMetrics.ts`、图表在 `backtestCharts.ts`；
  交易清单列：编号（沿用后端全量 `number`，兼容 2000 笔截断）/ 方向 / 入场与出场时间价格 /
  净收益 / U 盈亏 / 累计净收益 / MFE / MAE / 持仓时长 / 复制，另提供「导出交易清单 CSV」与
  「导出策略报告 JSON」（`backtestExport.ts` 纯文本生成 + Blob 下载，无付费门槛）；
  帧末未平仓持仓追加为清单最后一行（`MARK_OPEN` 的估值成交已在内，不重复）；
  「研究记录」页签展示本次口径、本族 Holdout 尝试预算进度和本族历史记录；
  交易清单每行提供「复制」，把该笔交易连同运行上下文导出为自包含文本，供外部复查；
  点击交易时若超出当前窗口，按「入场前 300 根 → 最新」补历史
  （`/api/chart?start=`，上限 50000 根）；
  策略设置弹窗按「策略参数 / 回测设置」两页签组织（指标弹窗仅参数）：策略参数只放
  策略目录输入；回测设置按 4 组展示——回测区间（合并原有根数与测试期：最近 N 根可填
  任意正整数 / 过去 7/30/90/365 天 / 当前图表可见区间 / 整个历史 / 自定义日期，条件
  字段只在对应模式显示）、统计口径、交易成本（含实时往返成本提示）、账户模拟
  （初始资金、仓位模式、每笔名义仅固定名义显示、多空杠杆）。统一模型
  `backtestSettings.BacktestRange`（判别联合）与 `BacktestSettings`
  （区间/口径/成本/账户）由 `resolveBacktestWindow` 换算为 `bars` / `start+end` /
  `all_history`；每个策略各自保存一份公共设置（`ActiveStrategy.backtest`），
  随策略工作区持久化并兼容旧缓存迁移；账户参数只影响展示派生，不改变 `spec_hash` 与台账
- 折点：series markers，已确认/未确认用不同颜色；形态列表在右侧抽屉，支持搜索、跳转、
  区间高亮、颈线与轨道
- 十字光标：价格轴提示由 `frontends/chart/src/priceAxisTip.ts` 的 DOM 叠加层绘制，跟随鼠标纵向位置
  显示所在行价格与相对最新收盘价的涨跌幅；关闭 LWC 自带的水平标签，保留垂直时间标签
- 右键菜单：图表区右键打开 `frontends/chart/src/chartContextMenu.ts` 的浮动菜单，只提供「复制价格」
  「复制时间」；价格按鼠标纵坐标经主图（pane 0）价格轴换算，时间按横坐标经时间轴换算，
  无法换算的项禁用；时间统一按 UTC 显示（与图例读数同格式），复制结果用 toast 提示
- 价格精度：`frontends/chart/src/priceFormat.ts` 从最近 200 根 K 线 OHLC 推断最大小数位（上限 8），
  写入蜡烛系列 `priceFormat`，价格轴、价格轴提示、右键复制与图例读数共用；
  切换标的/周期时随 `render` 重新计算
- 绘图（P0）：左侧绘图栏（与右侧图标栏对称、占用独立宽度）提供做多仓位、做空仓位、
  测量、线段、射线、延长线、水平射线、水平线、垂直线、十字线、箭头、矩形；两点工具统一两次
  单击定点（第一次定起点、移动预览、第二次完成），单点工具一次单击。测量标签显示区间根数、
  时长、价差与相对起点价的百分比，根数按当前周期步长换算，切换周期后随绘图重新渲染。
  `frontends/chart/src/drawings.ts` 定义工具与屏幕几何，`frontends/chart/src/timeAxis.ts` 负责跨周期的
  时间→横坐标映射（含 K 线内插值与留白区外推），`drawingLayer.ts` 用 series primitive 绘制，
  `drawingController.ts` 管理工具模式、选择、锚点拖动与删除；清空全部走
  `frontends/chart/src/confirmDialog.ts` 的页面内确认弹窗，不使用浏览器原生 confirm；
  OHLC 磁吸默认开启、可切换并持久化，落点/预览/拖动会吸附到最近 K 线的 O/H/L/C 与 K 线时间；
  绘图按 `market:symbol` 共享（v2），每张绘图可设置「全部周期」或 6 个周期多选；
  读取时自动把 v1 的按周期绘图合并迁移为全部周期可见；与「区间」框选模式互斥
- 做多 / 做空仓位（P0，对齐 TradingView 的 Long/Short Position）：三点工具，依次单击入场、
  止盈、止损；止盈盈亏盒（绿）与止损亏损盒（红）共用入场虚线，右侧标签显示止盈价与百分比、
  止损价与百分比，入场标签附盈亏比（`止盈距离 / 止损距离`，风险为 0 时显示「盈亏比 —」）。
  右边界由止盈锚点的时间决定，止损锚点只贡献价位，落点/拖动/读取都会归一化止损时间，
  盒子始终保持矩形；拖动整块盒体、拖止盈（同时改右边界）、拖止损（只改价位）语义分明。
  `frontends/chart/src/positionTool.ts` 只做纯计算（点数、百分比、盈亏比与文案），
  `drawings.ts` 的 `positionGeometry` 产出屏幕几何并兼顾命中检测，
  `drawingLayer.ts` 负责填充与标签排版。与测量一样共用 v2 存储和「可见周期」过滤
- 跨周期观察：`区间` 工具采用两次单击定矩形：第一次定角点，移动鼠标实时预览，
  第二次定对角。矩形包含时间与价格，但周期选择只取时间范围；框选时用透明捕获层
  接管 click/pointermove，避免与 chart 内部手势冲突。主图矩形由 DOM 叠加层按
  时间/价格定位，并随缩放/平移重算；浮窗用 series primitive 绘制全高时间带。
  周期菜单按目标周期预估根数，超过 4500 根禁用；菜单底部提供「复制 Zigzag 结构」，
  前端按选区时间过滤确认折点并生成 TSV。图表 API 的 `pivots` 附带结构标签
  （HH/HL/LH/LL/EQH/EQL/NA），由共享 `analysis/labels.pivot_label` 基于 ATR(8)
  和前一个同类确认折点计算。选择周期后打开可拖动/缩放浮窗，
  显示目标周期 K 线 + Zigzag，并叠加主图周期已确认折点；浮窗先取 120 根 warmup
  计算指标，再用 `setVisibleRange` 锁定选区；选区过短时至少展示 6 根目标周期 K 线
- 收敛监控：右侧图标栏「收敛监控」打开后台扫描候选表格（抽屉宽 520px，`table-layout: fixed`，
  7 列：标的 / 状态 / 距顶点 / 评分 / 成交额 / 确认 / 展开，表头 sticky）。一行 = 一个「市场 + 原始
  symbol」标的（`market:symbol` 分组，spot 与 usdm 同代码不合并）；同一 symbol 被扫到多个周期时
  合并为同一行，symbol 单元格两行展示：第一行别名（+ 关注 ★），第二行命中周期 chips（按
  1d → 4h → 1h → 30m → 15m → 5m，代表候选周期高亮 `is-active`）+ 代表候选级别短标签（6点 / 4点）；
  行其余列（状态 / 距顶点 / 评分 / 成交额 / 确认时间）与列排序均取该组「代表候选」=
  当前筛选结果内按综合排序第一的候选。顶部两行筛选栏：
  搜索（标的别名或原始 symbol）、结构完整度分段（全部 / 6 点 / 4 点预警）、状态、周期（选项来自
  当前候选集合）、处置（默认全部）、仅关注、清除筛选、清理。状态默认「监控中」，只有状态筛选变化
  （含清除筛选导致的状态变化）才重新请求：`active → activeOnly + limit 100`，
  `broken_out / closed → activeOnly=false + states + limit 500`，`all → activeOnly=false + limit 500`；
  摘要显示 `显示 N 个标的 · M 个周期 · 已达上限 L（命中 limit 时） · 监控中 / 已突破 / 总 / 事件 #id`。
  表头点击按列排序：升序 → 降序 → 回到综合排序（关注置顶 → 活跃优先 → 成交额降序 →
  距顶点升序 / 终结按更新时间降序 → 评分降序 → id 降序）；显式列排序只按代表候选的该列 + id 兜底，
  不再关注置顶。点击整行（或行尾按钮 / Enter / Space）手风琴展开详情行：顶部为横向时间周期 tab
  （`role=tablist`，每 tab 含周期 label、状态色点、6点/4点级别；同一标的同一周期并存多条结构时
  label 加序号 `1h·1` / `1h·2`，未终结的排前），**默认选中 tab 与行内代表候选一致**；点击 tab 或
  ←/→/Home/End 切换（焦点跟随选中 tab，只本地重渲染不发请求）。tab 下复用 12 项事实（级别、状态、
  突破等级、收缩比、边界区间、距顶点、顶点 / 确认 / 过期 / 突破时间、当前处置、市场）+ 高 / 低锚点 +
  「在图表查看 / 关注 / 已处理 / 忽略」动作（作用于当前选中 tab 的候选）；「在图表查看」把图表切到
  该 `symbol + interval`，关注与处置只写人工字段，不改变结构状态。列表刷新沿用 15s 兜底轮询与
  `/api/convergence/stream` 订阅（300ms 防抖）；刷新按分组键复用 `<tr>` 与详情行，保留展开分组、
  选中 tab（失效则回落代表候选）与键盘焦点，筛选/排序决定哪些周期进入 tab 与行顺序；组内任一
  候选为新 id / 突破等级提升时行用 4s 闪烁提示。筛选、分组、代表候选、组排序、详情视图与查询映射
  纯函数在 `convergenceModel.ts`，`convergencePanel.ts` 只负责 DOM 与交互。
  只做注意力管理，不产生交易信号
- 右侧图标栏提供「自选 / 行情概览 / 收敛监控 / 趋势速度 / 形态」五个抽屉，默认收起；研究页、审计页已退役。
  自选列表按市场分组批量调用 `/api/ticker`（24hr ticker 全量快照，服务端 5s 缓存），
  一次拿回最新价与官方 24h 涨跌幅；不再逐品种请求 `/api/chart`。点击行切换 symbol，
  列表持久化在 localStorage，默认 8 个主流 USDT 交易对、上限 20 个。
  策略结果抽屉的「研究记录」页签读取 `/api/research/trials` 并按 family 过滤；
  `/api/audit/*` 保留为只读 API，但前端不再提供独立审计入口
- 数据：`/api/chart` 与 `/api/overview` 相互独立；概览按 symbol 级固定五周期请求，
  打开面板或切换 symbol/market 时刷新，切换图表周期不请求；单周期失败只把该行置为错误态
- 行情概览面板顶部渲染跨周期关键位表（平铺行，列：价格 / 周期 / 类型 / 来源 / 距现价 /
  形成时间 / 突破时间），表格由 `frontends/chart/src/overviewModel.ts` 的 `buildKeyLevelTable` /
  `sortKeyLevelRows` / `toggleKeyLevelSort` 纯函数格式化与排序，`overviewPanel.ts` 只负责
  DOM 与排序状态；表头点击切升/降序、默认保持后端顺序、空值置后；空表显示「无」
- 自动刷新：顶部下拉控制每 30 秒 / 60 秒拉一次 `/api/chart` 或关闭（默认 30 秒，选择存
  `cpr.auto-refresh.v2`）；按钮上的数字逐秒倒计时，每轮刷新结束后播放旋转 + 闪亮动画
  （`autoRefreshMenu.ts`）。以当前窗口首根 K 线为固定起点向右延伸到最新（固定起点避免
  后端对齐余量让窗口逐轮变长），因此折点索引与形态 id 稳定；不重跑策略回测、不刷新
  行情概览面板（概览只在打开/切换 symbol 时刷新）。重绘时保持视口：右边缘贴住最新则继续跟随，停在历史则按时间锚定，
  全览（fitContent）则继续全览。复盘模式、页面切到后台、绘图/框选进行中、手动加载
  进行中都会跳过本轮
- 本地缓存（localStorage，`frontends/chart/src/prefs.ts`）：上次的 `{market, symbol, interval}`；
  旧裸 symbol 读取时按 spot 迁移；自选列表 `cpr.watchlist.v1` 存 `{market, symbol}`；
  指标工作区 `cpr.indicators.v2` 按顺序保存 `{instanceId, defId, params, visible}`，
  旧 `cpr.indicators.v1` 懒迁移，从未保存用默认集合，用户清空后保持空集合；策略工作区 `cpr.strategies.v1` 保存
  `{selectedId, strategies: [{id, color, params, bars, segment, feePercent, slippagePercent, visible}]}`，
  不保存回测结果，刷新后按当前行情重跑；目录里已下线的 id 恢复时丢弃，参数按当前定义
  补默认并夹取范围；Holdout 策略恢复后不自动消费；恢复发生在策略目录返回之后，
  目录请求失败时不写缓存，避免空列表覆盖旧配置；
  按 `market:symbol:interval` 分别保存时间轴视图（barSpacing + rightOffset），
  刷新、点加载后回到各自的缩放与横向位置；同标的同周期重绘（自动刷新、改形态严格度、
  补历史）沿用当前实时视野，同标的切换周期则沿用当前视野
  （保持缩放精度与右边缘时间），不跳回最新。缓存不可用时静默降级
- API 通过 Vite `server.proxy` / `preview.proxy` 转发到 `127.0.0.1:8000`，不引入 CORS

#### 多图工作区（2026-12-02 落地）

图表页从单图升级为「工作区 + 面板」：

- 布局固定为 1×1 / 2×1 / 1×2 / 2×2 四挡，最多 4 个面板，稳定 slot（pane-1 ~ pane-4）。
- 所有面板共用同一标的，各自持有独立周期、时间轴、缩放与 `ChartView` 实例；
  不使用 lightweight-charts 的 pane API（它共享时间轴，无法承载不同周期）。
- 活动面板决定顶栏 symbol/周期、右侧抽屉、指标面板、策略回测、绘图与交易台的作用对象；
  非活动面板只渲染 K 线、Zigzag、形态、SMC、时段等 `/api/chart` 自带结构。
- 根数/折点/形态、加载中/失败、缓存数据等状态不再放顶栏，而是显示在每个面板头部
  （趋势模式为图内全局标题第二行）的状态点旁，各面板按自己的数据独立更新（`chartStatus.ts`）。
- 指标配置为工作区级：添加/调参一次，所有可见面板按各自周期分别请求 study 并叠加；
  策略回测只在活动面板运行与显示，避免一次布局切换触发多份回测。
- 十字光标默认跨面板联动（按各面板 K 线就近吸附时间）；时间轴联动默认关闭，
  开启后按可见时间窗口同步而不是 logical range，避免不同周期根数不同导致错位。
- 绘图按 `market:symbol` 共享，活动面板可编辑，其他同标的面板只读渲染。
- 每个面板左下角提供「加载更多」按钮：每次按 `start` 向前扩展 1000 根 K 线，
  重绘时保留当前视野；返回首根不早于当前首根时标记为「已到最早历史」并禁用按钮。
- 趋势模式与复盘模式使用当前活动面板全屏展示，退出后恢复原布局。
- 工作区状态存 `cpr.workspace.v1`（布局、slot 配置、活动面板、联动开关）；
  面板缩放/位置继续按 `market:symbol:interval` 复用 `cpr.view.v1`，视图 key 带 pane 命名空间，
  避免两个同周期面板互相覆盖。

### cli/（L5.1）

命令行是**展示与编排适配器**，不复制 L0–L4 的业务逻辑：

- `cli/app.py`：只用 `argparse` 注册子命令与全局选项，负责异常到退出码的映射；
  不计算指标、不拼业务 dict。
- `cli/loader.py`：`load_window` 在线走 `market.quotes.load_ohlcv_range`（复用
  `.data/klines` 缓存、缺口补齐与并发锁）；`--offline` 只读 `KlineStore`；
  `cache_inventory` 只读扫描缓存并报告覆盖/缺口，不触网。
- `cli/view.py`：用 `analysis.snapshot.prepare_inputs` + `build_snapshot` 生成
  as-of 视图；形态明细直接来自 `PatternMatch`，不重算几何；`to_dict` 是 CLI 的
  稳定 JSON 契约，时间同时给 epoch 秒与 ISO UTC，禁止 NaN。
- `cli/render.py`：纯函数返回字符串；负责 CJK 对齐表格、终端 K 线、成交量与
  折点/价位标注；不打印、不读盘、不感知 argparse。`--engine plotext` 时惰性导入
  `cli/plotext_chart.py`，失败自动回退 plain；plotext 是 optional extra，默认路径不依赖。
- `cli/commands.py`：每个子命令只做“解析参数 → loader → view → render”；
  只读，不写 `evidence/`、不追加台账、不修改策略状态。
- `cli/social_commands.py`：发帖队列取件与状态回写适配器；`list/next/show` 只读，
  `sent/failed` 只更新 `.data/social/outbox`，供 Agent 在浏览器发送后回报结果。
- `cli/triangle.py`：对称三角形首次/二次跌破的样本提取、屏障模拟与 R 汇总；
  纯函数，供 `cpr study triangle` 与未来评估复用。
- 文本输出固定 section 顺序；`--json` 返回
  `{"command","ok","data","warnings"}`，空结果不是错误。
- 时间口径：内部 epoch 秒；输入默认 UTC，`--tz` 只改展示；所有“当时可知”的判断
  必须用 `confirm_index <= as_of_index`。
- 退出码：0 成功；2 参数错误；3 数据不可用/区间为空；4 指标 warmup 不足；
  1 未预期异常。

### CLI 命令面

| 命令 | 用途 |
| --- | --- |
| `cpr data status` | 盘点缓存：品种/周期/覆盖/缺口/文件大小 |
| `cpr data fetch` | 补齐指定区间，复用 `load_ohlcv_range` |
| `cpr data show` | 打印 OHLCV 明细（text/json/csv） |
| `cpr analyze` | as-of 快照：regime、结构、折点、关键位、形态与终端图 |
| `cpr chart` | 只输出终端 K 线图，可叠加折点与价位 |
| `cpr patterns` | 形态明细：关键点、轨道、确认时点 |
| `cpr episode` | 以 `--at` 为 as-of 回放一段行情，显示前后文与当时结构 |
| `cpr study triangle` | 三角形首次/二次跌破的胜率、盈亏比、PF、期望与分组统计 |
| `cpr trader run` | 交易运行时（账本唯一写者） |
| `cpr jobs run [--once]` | 服务器常驻任务：衍生品 1h 采集 + 前向 paper / 基率前向 4h+5m 更新 |
| `cpr scan run [--once]` | 区间收敛扫描：Top N 流动性过滤 × 多周期，候选与事件写 `.data/convergence/` |
| `cpr pull derivatives\|forward` | 从服务器只读接口增量拉回本地，合并只增不删，写 watermark |
| `cpr social outbox list\|next\|show` | 发帖队列只读取件，供 Agent 获取文案与图片路径 |
| `cpr social outbox sent\|failed` | Agent 发送后回写帖子链接或失败原因 |

CLI 只读；写操作仅限 `data fetch` 补 K 线缓存、`jobs` 写采集/前向产物、
`pull` 合并本地数据、`trader` 写交易账本与 `social outbox` 状态流转。

## 依赖方向

```
web (TypeScript) ──HTTP──→ server/app.py ──→ core/patterns.py ──→ core/zigzag.py ──→ core/alpha_trend_indicator.py
                                  │                                │
                                  └──→ core/atr.py ─────────────────────┘
server/studies.py ──→ core/zigzag.py + analysis/trend_channel.py + analysis/chanlun/pipeline.py + analysis/snapshot.py + core/atr.py

core/patterns.py ──→ core/entries.py ──→ core/exits.py ──→ evaluation/entry_exit_matrix.py
                              └──→ evaluation/pattern_exits.py（单入场 × 多出场）
pipelines/pipeline.py ──→ core/zigzag.py + core/atr.py + research/episodes.py
analysis/range.py ──→ 无（纯 range 分类）
analysis/snapshot.py ──→ core/zigzag.py + core/atr.py + core/patterns.py + analysis/range.py
analysis/setups.py ──→ analysis/snapshot.py + analysis/range.py
replay/session.py ──→ analysis/snapshot.py（只组合，不含快照逻辑）
replay/trader.py ──→ strategy/{engine,contracts}.py（只组合，不含撮合逻辑）
analysis/overview.py ──→ analysis/snapshot.py + analysis/range.py + core/atr.py + core/patterns.py
analysis/hypotheses.py ──→ 无（纯注册表）
analysis/zone_entry.py ──→ core/atr.py（纯核心；HTF 掩码由调用方传入）
analysis/swings.py ──→ core/zigzag.py（仅取 PivotKind 值对象）
analysis/trendline.py ──→ core/zigzag.py（仅取 PivotKind / ZigzagPivot）
analysis/trend_channel.py ──→ core/zigzag.py（仅取 PivotKind / ZigzagPivot）
analysis/convergent_spring.py ──→ core/zigzag.py（仅取 PivotKind / ZigzagPivot）
analysis/convergence.py ──→ core/intervals.py + core/zigzag.py（仅取 PivotKind / ZigzagPivot）
analysis/convergence_store.py ──→ analysis/convergence.py + core/instruments.py + core/intervals.py
server/convergence.py ──→ analysis/{convergence,convergence_store}.py + server/convergence_schemas.py
frontends/chart/src/convergencePanel.ts ──→ convergenceApi.ts + convergenceModel.ts + instrument.ts
pipelines/convergence_jobs.py ──→ analysis/{convergence,convergence_store}.py + core/atr.py + core/zigzag.py + derivatives/universe.py + market/{binance,quotes}.py
cli/commands.py ──→ pipelines/convergence_jobs.py + analysis/convergence_store.py（`cpr scan`）
evaluation/convergence_replay.py ──→ analysis/convergence.py + core/atr.py + core/zigzag.py + core/intervals.py
evaluation/convergence_breakout.py ──→ evaluation/convergence_replay.py + analysis/convergence.py + core/atr.py
evaluation/convergence_breakout_report.py ──→ evaluation/{convergence_breakout,convergence_replay}.py + core/instruments.py + analysis/convergence.py
evaluation/convergence_reverse_break.py ──→ evaluation/{convergence_replay,convergence_breakout}.py + analysis/convergence.py + core/zigzag.py
evaluation/convergence_reverse_break_report.py ──→ evaluation/convergence_reverse_break.py + core/instruments.py + analysis/convergence.py
evaluation/convergence_follow_structure.py ──→ evaluation/{convergence_replay,convergence_reverse_break}.py + analysis/structure_stats.py + core/zigzag.py
evaluation/convergence_follow_structure_report.py ──→ evaluation/convergence_follow_structure.py + core/instruments.py + analysis/{convergence,structure_stats}.py
evaluation/convergence_setups.py ──→ evaluation/{convergence_replay,convergence_follow_structure,convergence_reverse_break,convergence_breakout}.py + core/atr.py + core/zigzag.py
evaluation/convergence_setups_report.py ──→ evaluation/convergence_setups.py + research/stats.py + core/instruments.py
research/base_rates.py ──→ research/stats.py（仅 wilson_interval）
research/base_rate_gate.py ──→ research/base_rates.py + research/evidence.py（spec_hash_of）+ research/ledger.py
evaluation/base_rate_report.py ──→ research/base_rates.py（只读 trade-review 既有报告 JSON + 核验 sidecar）
evaluation/base_rate_checks.py ──→ evaluation/convergence_breakout.py + analysis/convergence.py + core/instruments.py
evaluation/base_rate_prereg.py ──→ research/base_rate_gate.py + evaluation/base_rate_report.py
research/base_rate_forward.py ──→ research/base_rate_gate.py + research/base_rates.py + research/evidence.py + research/ledger.py + analysis/structure_atlas.py + evaluation/squeeze_momentum_report.py + core/squeeze_momentum.py + core/atr.py + core/zigzag.py + core/instruments.py
analysis/structure_stats.py ──→ core/zigzag.py（仅取 PivotKind / ZigzagPivot）
analysis/time_patterns.py ──→ 无（纯时间桶与开收盘）
analysis/barriers.py ──→ 无（纯屏障模拟）
analysis/event.py ──→ 无（纯枚举）
analysis/pools.py ──→ analysis/swings.py + core/zigzag.py（PivotKind）
analysis/liquidity_sweep.py ──→ analysis/swings.py + analysis/barriers.py（纯核心）
analysis/price_zigzag.py ──→ analysis/swings.py + core/zigzag.py（纯核心）
analysis/order_block.py ──→ analysis/swings.py + analysis/barriers.py（纯核心）
analysis/divergence.py ──→ analysis/swings.py（Swing）+ analysis/labels.py（pivot_label）+ core/zigzag.py（PivotKind）；振荡器与 ATR 由调用方传入
core/indicators.py ──→ 无（纯算术，叶子；ATR / EMA / MFI / MACD 的唯一实现）
analysis/chanlun/ ──→ core/zigzag.py（PivotKind / ZigzagPivot）+ core/indicators.py（macd）；不依赖 server
core/atr.py ──→ core/indicators.py（wilders_atr / sma_seeded_ema；叶子，不反向依赖）
core/oscillators.py ──→ core/indicators.py（money_flow_index / relative_strength_index；叶子；与 core/atr.py 同级）
core/squeeze_momentum.py ──→ core/indicators.py（simple_moving_average / rolling_stdev / rolling_max / rolling_min / linear_regression_value / true_range；叶子；与 core/atr.py 同级）
evaluation/squeeze_momentum_report.py ──→ core/squeeze_momentum.py + core/atr.py + research/stats.py（wilson_interval）+ core/instruments.py + evaluation/corpus.py（market_path）；不 import server/strategy
evaluation/divergence_report.py ──→ analysis/divergence.py + analysis/price_zigzag.py + analysis/barriers.py + core/oscillators.py + core/atr.py + research/{evidence,ledger,stats}.py + evaluation/{rule_stats,setup_registry}.py
analysis/fvg.py ──→ 无（纯几何；ATR 由调用方传入）
evaluation/liquidity_sweep_report.py ──→ analysis/liquidity_sweep.py + research/{evidence,ledger,samples,stats}.py + evaluation/setup_registry.py
evaluation/smc_lth_report.py ──→ analysis/price_zigzag.py + analysis/liquidity_sweep.py + research/{evidence,ledger,samples,stats}.py + evaluation/{setup_registry,rule_stats}.py
evaluation/order_block_report.py ──→ analysis/order_block.py + research/{evidence,ledger,samples,stats}.py + evaluation/{setup_registry,rule_stats}.py
analysis/trade_card.py ──→ analysis/hypotheses.py
analysis/paper_monitor.py ──→ analysis/trade_card.py
analysis/cases.py ──→ analysis/hypotheses.py + analysis/trade_card.py
analysis/invariance.py ──→ analysis/snapshot.py
analysis/decision_log.py ──→ analysis/snapshot.py
evaluation/zone_entry_report.py ──→ analysis/zone_entry.py + research/stats.py
research/setup_samples.py ──→ analysis/setups.py + research/episodes.py
evaluation/setup_report.py ──→ research/setup_samples.py + evaluation/setup_registry.py + research/stats.py
research/manifest.py ──→ research/evidence.py（仅 spec_hash_of）
research/reviews.py ──→ research/evidence.py（仅 spec_hash_of）
server/audit.py ──→ research/{manifest,reviews}.py + server/schemas.py
server/app.py ──→ server/audit.py（只注册路由）
evaluation/range_ablation.py ──→ research/setup_samples.py + research/stats.py
evaluation/trade_review.py ──→ research/samples.py + analysis/setups.py + analysis/snapshot.py + analysis/range.py
evaluation/exit_variants.py ──→ evaluation/trade_review.py + research/samples.py + research/episodes.py
evaluation/pattern_confluence.py ──→ evaluation/trade_review.py + research/samples.py + core/patterns.py
evaluation/mtf_pullback.py ──→ evaluation/zone_entry_report.py + research/setup_samples.py + evaluation/trade_review.py
evaluation/structure_scan.py ──→ research/samples.py + evaluation/trade_review.py + research/episodes.py
evaluation/structure_stats_report.py ──→ analysis/structure_stats.py + core/zigzag.py + core/atr.py + evaluation/corpus.py
evaluation/convergent_spring_report.py ──→ analysis/{convergent_spring,barriers}.py + core/zigzag.py + core/atr.py + evaluation/corpus.py
evaluation/time_pattern_report.py ──→ analysis/time_patterns.py + evaluation/{corpus,stats}.py
evaluation/trendline_report.py ──→ analysis/trendline.py + analysis/barriers.py + core/atr.py + core/zigzag.py
evaluation/trendline_wide.py ──→ evaluation/trendline_report.py + analysis/trendline.py + analysis/barriers.py
evaluation/trend_breakout_retest.py ──→ analysis/zone_entry.py + core/atr.py + episodes.py
evaluation/breakout_filters.py ──→ evaluation/trend_breakout_retest.py
server/app.py ──→ analysis/snapshot.py + analysis/overview.py
server/app.py ──→ strategy/service.py + strategy/registry.py
strategy/contracts.py ──→ 无（纯值对象）
strategy/levels.py ──→ core/zigzag.py（PivotKind / ZigzagPivot）
strategy/engine.py ──→ strategy/contracts.py
strategy/stats.py ──→ strategy/contracts.py + research/stats.py
strategy/account.py ──→ strategy/contracts.py + numpy（纯计算，不触网不读盘）
strategy/analytics.py ──→ strategy/{account,contracts,stats}.py + numpy（纯计算，不触网不读盘）
strategy/data.py ──→ market/klines_store.py（仅 continuous_start 纯函数；只读 parquet）
strategy/service.py ──→ strategy/{engine,registry,data,stats,account,analytics}.py + research/{ledger,evidence}.py
strategy/money_management.py ──→ 无（纯值对象 + numpy 可选）
archive/money_report.py ──→ strategy/{money_management,engine,registry,data}.py + builtins/alpha_double_break.py
strategy/builtins/alpha_flip.py ──→ core/alpha_trend_indicator.py + strategy/contracts.py
strategy/builtins/alpha_fade.py ──→ core/zigzag.py（指标+折点）+ analysis/snapshot.py（structure_state_series）+ core/atr.py + strategy/contracts.py
strategy/builtins/alpha_flip_risk_sizing.py ──→ core/zigzag.py（指标+折点）+ strategy/{levels,contracts}.py
strategy/builtins/alpha_double_break.py ──→ core/alpha_trend_indicator.py + strategy/contracts.py
strategy/builtins/alpha_double_break_fvg.py ──→ analysis/fvg.py + core/alpha_trend_indicator.py + strategy/contracts.py
strategy/builtins/alpha_fvg_break.py ──→ core/alpha_trend_indicator.py + analysis/fvg.py + core/atr.py + core/intervals.py + strategy/contracts.py（HTF 对齐：按 frame/htf 时间列自行推导收盘时刻，不依赖 server）
evaluation/alpha_double_break_fvg_report.py ──→ strategy/{data,engine,stats,registry,builtins/alpha_double_break_fvg}.py + research/{evidence,stats}.py
evaluation/alpha_fvg_break_report.py ──→ strategy/{data,engine,registry,builtins/alpha_fvg_break}.py + research/{evidence,stats}.py
strategy/builtins/alpha_zigzag_fvg_pullback.py ──→ core/zigzag.py + analysis/fvg.py + core/atr.py + strategy/contracts.py
strategy/builtins/daily_bias_structure.py ──→ core/alpha_trend_indicator.py + core/zigzag.py + analysis/snapshot.py + core/atr.py + strategy/{htf,levels,contracts}.py
evaluation/alpha_zigzag_fvg_pullback_report.py ──→ strategy/{data,engine,stats,registry,builtins/alpha_zigzag_fvg_pullback}.py + research/{evidence,stats}.py
cli/app.py ──→ cli/commands.py
cli/commands.py ──→ cli/{loader,view,render,triangle}.py
cli/loader.py ──→ market/{quotes,klines_store,binance}.py
cli/view.py ──→ analysis/snapshot.py + core/patterns.py + core/zigzag.py
cli/triangle.py ──→ core/patterns.py + core/zigzag.py + core/atr.py
legs.py ──→ structure.py ──→ L4b
core/trend_bars.py ──→ core/alpha_trend_indicator.py（只读指标输出，不反向依赖）
```

反向依赖被禁止：L1/L2 不得 import zigzag，L1~L3.6 不得 import L4 与 server；
`analysis/` 不得被 L1~L4c 依赖，也不得 import `server/`；P0 的 `analysis/` 不 import
`evaluation/`，证据闸门接入是后续阶段的事。唯一例外：L4.5c setup 证据
（`evaluation/setup_*.py`）可消费 `analysis/setups.py`，因为证据层的职责就是验证 setup；
`analysis/setups.py` 不得反向 import `evaluation/`。
`legs.py` / `structure.py` 不得 import 指标层（ATR 由调用方传入）。
`core/patterns.py` 只依赖 `zigzag` 的值对象、numpy 与标准库，不得 import `legs.py` /
`structure.py` / `evaluation/` / `server/`。
`core/exits.py` 依赖 `core/patterns.py` 的值对象与 numpy，不得 import `server/` 或 `evaluation/`。
`core/entries.py` 依赖 `core/patterns.py` 与 numpy，`core/exits.py` 可被 `core/entries.py` 的评估引用；
反向依赖仍被禁止。

基础设施与分层规则（2026-12-18 边界重构）：

- `market/` 是行情基础设施层（Binance 客户端、K 线缓存、TTL 缓存、保活），只依赖
  `instruments`/`intervals` 与标准库；`server/`、`cli/`、`arena/`、`trading/`、
  `evaluation/`、`strategy/` 统一从 `market/` 读取行情，领域层**不得 import `server/`**。
- `research/` 是公共研究契约层（证据、台账、统计、Episode、样本、审计指纹），只依赖
  `analysis/`、`core/zigzag.py`、`core/instruments.py` 与标准库；**不得 import `evaluation/`、
  `strategy/` 或 `server/`**。
- `strategy/` 可 import `research/{stats,ledger,evidence,setup_samples}`、`analysis/`
  的只读检测与状态函数（`barriers.py`、`zone_entry.py`、`snapshot.py` 的
  `structure_state_series`）与 L1 指标；**不得 import `evaluation/` 或 `server/`**
  （行情由 `data.py` 直接读本地 parquet）。
- `evaluation/` 保留研究脚本、报告与诊断入口，可单向依赖 `strategy/`、`research/`、
  `analysis/` 与 `market/`；不得被 `strategy/` 或 `research/` 反向依赖。
- `server/` 只做 FastAPI 装配、router、DTO/presenter，可单向依赖领域层；`analysis/`、
  `core/patterns.py`、L1~L3.6 与 `research/` 均不得 import `strategy/` 或 `server/`。
- `cli/` 是 L5.1 终端适配层，可单向 import `market/`、`server/` 只读 API、
  `analysis/snapshot.py` 与 L1~L4 的只读 API；`server/`、`analysis/`、`evaluation/`、
  `core/patterns.py`、L1~L3.6 均不得 import `cli/`。CLI 不写 `evidence/`、不追加台账；
  `cli/triangle.py` 只做统计，不进入策略注册表，也不改变 Tier。
- 以上边界由 `tests/test_module_boundaries.py` 的 AST import 检查守门。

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
        ├─ build_timeframe_overview ──→ TimeframeOverview（事实行）
        ├─ snapshot_to_dict / snapshot_hash ──→ DecisionRecord ──→ JSONL 日志
        └─ invariance.assert_asof_invariance（全历史输入 + 未来污染）

server/app.py ──→ fetch_ohlcv × 5 周期 ──→ build_timeframe_overview
                                   └─→ GET /api/overview（五行事实，无 guidance）

offline P2：
OHLCV + pivots + atr + ema
  └─ for each confirmed pivot: detect_setups(as_of=confirm_index)
        └─ SetupTrigger ──→ build_episode(direction) ──→ SetupSample
              └─ setup_r vs 同方向/同 pivot_kind 基线 → stats → setup_evidence.json

offline 复盘：
evidence/samples/*.jsonl + .data/klines/{market}/{symbol}_{interval}.parquet
  └─ review_sample(as-of=trigger_index)
        ├─ 入场结构 / 区间 / 折点 / 突破几何 / 规则核对
        ├─ 低周期（15m）与高周期（4h）as-of 结构 + 触及顺序
        └─ 原因（盈利 / 亏损 / 结构观察）→ .data/trade-review/{hypothesis}.md/.json

offline 出场对照：
同上的样本与入场根
  └─ 每个样本 × 每个 ExitVariant（固定/结构/部分止盈/跟踪/收回）
        └─ .data/trade-review/{hypothesis}_exit_variants.md/.json（诊断，不写 evidence）

offline 审计：
evidence/cases.json + .data + evidence/*.json
  └─ build_manifest（冻结窗口 + 语义哈希 + git/spec/环境）
        └─ evidence/manifests/{case_id}.jsonl（append-only，最新一行是当前对象）
              ├─ verify_manifest（hash-only）→ /api/audit/cases/{id}
              └─ AuditReview append → evidence/audits.jsonl
                    └─ review.manifest_hash ≠ 最新 manifest → expired
```

P0 只有事实快照与日志；`MarketSnapshot` 不计算 R、不产出 setup、不做入场判断。

`atr` 是独立数组（`atr_series` 计算），与行情等长、同下标对齐；ATR 内部虽由 AlphaTrend
计算，但不作为列输出。L4a 与 L3.5 都只依赖传入的 ATR 数组，不依赖该实现细节。

## 运行形态

`start.sh` 只有两个参数：`--runtime local|docker`（默认 `local`）与
`--services a,b,c|all`（默认 `all`）。服务名与 `docker-compose.yml` 的 service 一致：
`chart-backend`、`chart-frontend`、`arena-frontend`、`trader`、`jobs`、`scan`。

```bash
./start.sh                                            # 本地全部服务（= --runtime local --services all）
./start.sh --services chart-backend,chart-frontend    # 本地只起后端 + 图表前端
./start.sh --services chart-backend,chart-frontend,arena-frontend,scan   # 不含 trader/jobs
./start.sh --runtime docker                           # Docker 全部服务（后台）
./start.sh --runtime docker --services chart-backend,scan
./start.sh --dry-run                                  # 只打印解析结果与将执行的命令
```

- `--services` 精确指定服务集合（逗号分隔，`all` = 全部 6 个），按
  `chart-backend → chart-frontend → arena-frontend → trader → jobs → scan` 归一化；
  未知服务/空列表退出码 2。
- `--runtime docker` 一律后台 `docker compose up -d --build <services>`；无前台模式。
- 默认 `all` 在本机也会同时启动 `trader` 与 `jobs`；只做图表/研究时显式给出
  不含它们的服务列表，避免与服务器上的账本/前向数据产生两个写者。
- `scan` 只读 K 线、写 `.data/convergence/`，不参与交易执行。

页面不直接访问 Binance：行情、AlphaTrend、zigzag、形态与策略回测都在 Python 侧完成。
图表展示层的 EMA/成交量由前端从已加载 K 线计算，只用于显示，不参与策略、证据或研究判定。

## 复盘台（L4.9，2026-11-14 落地）

复盘台把外部交易员的历史仓位变成可逐笔浏览、可标注的研究对象，不产生交易建议。

```
.data/copy-trading/{dataset}/raw/position_history.json
        ├─ review/dataset.py   → ReviewTrade（仓位级事实 + 并发敞口 + 成交覆盖）
        ├─ review/metrics.py   → ReviewMetrics（MAE/MFE/捕获率/入场效率/出场后漂移）
        └─ review/annotations.py → .data/review/{dataset}/annotations.jsonl（append-only）

server/review.py
        ├─ GET  /api/review/datasets
        ├─ GET  /api/review/datasets/{id}/trades
        ├─ GET  /api/review/datasets/{id}/trades/{trade_id}/metrics
        └─ POST /api/review/datasets/{id}/annotations
```

- 行情一律复用 `/api/chart` 与 `market/quotes.load_ohlcv_range`，不新增行情接口；
- 指标在服务端按交易自动周期计算并落盘缓存，缺失行情返回 `MISSING`，不合成假数据；
- 人工标注与原始数据分离，标注只追加，不覆盖原始仓位记录；
- 前端复用主图、`chart_ts` 与 lightweight-charts primitive，不新建第二张图；
- 复盘入口是图表终端内的「复盘模式」，左侧队列 + 中间图 + 右侧详情，画像页签做交叉筛选。

## 性能与约束

- L1、L3、L3.5 均为 O(n) 单次扫描，无嵌套回溯；小腿合并用待定槽位累积，摊还 O(n)。
- L4a 对每个折点窗口做常数次比较，单类形态 O(P)，7 个方向变体合计 O(P)，P 为折点数。
- 任何指标都不读取未来数据。zigzag 的最后一段是**临时**折点，其确认依赖下一段的
  `is_breakout`，见 `02-domain-model.md`。
- `research/setup_samples.py` 一次性构造全历史 facts，再按 `confirm_index` 前缀切片；
  批量 setup 扫描由 O(P²) 降到 O(P log P)，2018–2026、16 个数据集的样本生成约 1 分钟。
  前缀成立的依据：zigzag 的 `index` 与 `confirm_index` 都严格递增，且标签只依赖更早的同类折点。
- 时点口径统一：折点的 `index` 是价格极值位置，`confirm_index` 是可知位置，两者不等。
  任何"当时能看到什么"的判断一律用 `confirm_index`；形态的 `confirmed_at_index` 取
  `max(突破根, 窗口内最大 confirm_index)`，且不晚于 `settled_index`。
- `settled_index = len(bars) - 2`：最后一根 K 线通常未收盘，指标、形态与突破判定
  一律只用到 `settled_index`。
- `MarketSnapshot` 的 as-of 边界是 `as_of_index`（最后一根已收盘 K 线）。任何字段
  在 `as_of_index` 处都必须与“把未来 K 线替换成极端值”后的结果完全一致；这条由
  `analysis/invariance.py` 的逐点审计强制。

## 交易执行（L6，P0：模拟盘闭环）

> 状态：P0 落地中。只支持本地模拟账户与币安 USDT-M 永续行情；
> 实盘 / 测试网、挂单簿级撮合、资金费、杠杆 > 1、HTF 策略与 WS 驱动均不在 P0。

### 定位

在现有研究、回测与图表之上增加受控执行层。研究层保持只读；交易层只消费已确认的
策略信号与已收盘 K 线，不修改 `evidence/`、`trials.jsonl` 与决策日志。

### 分层与依赖方向

```
web 交易抽屉 ──HTTP──▶ server/trading.py ──▶ trading.reader（只读）
                                          └──▶ commands 表（唯一写入口）

trading/runner.py（独立进程，交易账本唯一写者）
        ├──▶ MarketDataFeed（market.quotes.load_ohlcv，仅已收盘 K 线）
        ├──▶ StrategyReplay（strategy.signals + strategy.engine.run_backtest）
        ├──▶ PaperBroker（1x 保证金、手续费、滑点、最小名义价值）
        └──▶ TradingLedger（sqlite：accounts / runs / orders / fills / positions / commands / equity）
```

强制规则：

1. **账户是一等公民**：账户、运行、订单、成交、持仓、命令与权益快照全部携带
   `account_id`；禁止跨账户复用订单或持仓。
2. **一个账户同一标的只允许一个活跃运行**：`(account_id, instrument)` 在
   `running / paused` 状态下唯一；SINGLE 策略会在同标的内翻多翻空，无法按
   `position_side` 隔离。
3. **运行器是唯一写者**：订单、成交、持仓、权益只由 `trading/runner.py` 写入；
   `server/trading.py` 只读账本，控制动作只写 `commands` 表。
4. **信号同源**：P0 在每个已收盘 bar 用完整可用历史重跑
   `strategy.signals + run_backtest`，取最后一根的目标持仓状态作为执行意图；
   paper 成交价与 `ExitKind` 直接来自回测结果，保证与回测口径一致。
5. **只用已收盘 K 线**：`last_bar_time` 幂等推进；同一 bar 重复评估不得产生新成交。
6. **成本口径**：沿用 `CostModel` 默认单边 5bp 手续费 + 2bp 滑点；账本记录毛价、
   滑点调整后的成交价、手续费与已实现盈亏。
7. **时区**：所有时间戳 UTC+0；接口输出 epoch 秒与 ISO UTC。
8. **研究门禁**：P0 只允许模拟账户；`live` / `testnet` 账户在 P1 接入时必须绑定
   evidence Tier A/B 的 run，执行层拒绝无证据的实盘运行。

### 模块职责（P0）

| 模块 | 职责 |
| --- | --- |
| `trading/enums.py` | 账户、运行、订单、成交、持仓、命令、出场原因枚举 |
| `trading/models.py` | 领域 dataclass：Account / StrategyRun / Order / Fill / Position / EquitySnapshot / Command |
| `trading/ledger.py` | SQLite schema、事务化写入、只读查询；WAL + busy_timeout |
| `trading/paper.py` | PaperBroker：1x 保证金、余额与可用保证金、手续费/滑点、最小名义价值、开平仓 |
| `trading/runtime.py` | closed-bar 调度、全历史重放、目标持仓对账、命令轮询、心跳 |
| `trading/service.py` | 账户/运行创建、参数校验、看板聚合；不触网 |
| `server/trading.py` | `/api/trading/*` 只读接口 + commands 提交 |
| `cli/commands.py` | `cpr trader run` 入口（独立进程） |
| `frontends/chart/` | 交易抽屉：账户切换、运行启停、持仓/订单、图上成交标记 |

### 进程形态

```
# 研究/图表服务：trading 账本只读 + commands 写入
uv run uvicorn chart_pattern_recognition.server.app:app --port 8000

# 交易运行时：交易账本唯一写者
uv run cpr trader run
```

两者共享 `.data/trading/trading.db`（WAL）。研究服务崩溃不应中断交易运行时；
交易运行时崩溃后，下次启动按账本恢复运行与持仓，并从最新已收盘 bar 继续。

### 部署形态（Docker，2026-12-31 六服务）

`docker-compose.yml` 定义六个服务，服务名与 `start.sh --services` 一致；四个后端服务共用同一个后端镜像：

```
chart-frontend(nginx) ──/api──▶ chart-backend(uvicorn)
arena-frontend(nginx)  ──/api──▶        ├─ .data/、evidence/ bind mount
trader(cpr trader run) ─┐
jobs(cpr jobs run)      ├─ 共享同一份 .data bind mount
scan(cpr scan run)      ┘
```

- `chart-backend`：只读研究/图表接口 + `/api/query/*`；不写账本。
- `trader`：交易账本唯一写者，不暴露端口。
- `jobs`：单进程顺序调度，避免并发写同一批文件：
  - 衍生品采集：每小时第 5 分钟，8 品种 × 4 指标，`period=1h`，回看 30 天；
  - 前向 paper：00/04/08/12/16/20 点第 5 分钟；同轮刷新 4h 与 5m K 线并更新基率 4h/5m 前向样本；
  - 启动先各跑一次补停机缺口；单任务失败只记录、不杀进程；
  - 运行记录 `.data/jobs/runs.jsonl`，心跳 `.data/jobs/heartbeat.json`，
    compose healthcheck 以心跳 2 小时未更新判死。
- `scan`：收敛扫描常驻进程，只读 K 线、写 `.data/convergence/`；心跳由每轮结束写入，
  compose healthcheck 以心跳 30 分钟未更新判死。由 `--services` 选择（默认 `all` 含）。
  与 chart-backend 通过 SQLite WAL 共享候选库，不需要消息队列。
- `chart-frontend`：`npm run build` 产物由 nginx 托管并反代 `/api` 到 `chart-backend:8000`；无热更新。
- `arena-frontend`：同样 nginx 托管，监听 `ARENA_FRONTEND_PORT`（默认 5174）。
- 所有服务 `restart: unless-stopped`、`TZ=UTC`；宿主端口由 `BACKEND_PORT` /
  `FRONTEND_PORT` / `ARENA_FRONTEND_PORT` 控制。

跨容器共享 `.data` 的前提是 Linux 宿主：SQLite WAL 与 parquet 的 POSIX 锁在
bind mount 上可靠。macOS Docker Desktop 的 virtiofs 对跨容器锁支持不完整，
只用于开发验证；生产服务器以 Linux 为准。

### 服务器数据回流（HTTP，不做定期同步）

服务器只负责“留住不可回补的数据”：滚动窗口衍生品（OI / basis / 多空 / taker，
约 30 天）与前向 paper 台账。K 线不长期存，本地需要时直接向 Binance 拉。

```
GET /api/query/capabilities                        # 数据集概览与保留窗口
GET /api/query/derivatives/{metric}?symbol=&period=1h&start=&end=&limit=&cursor=
GET /api/query/forward/records?status=&limit=&cursor=
GET /api/query/trading/{accounts,runs,positions,fills,equity,heartbeats}
GET /api/query/jobs/{runs,heartbeat}
```

- 统一外层 `{schema_version, dataset, first_time, last_time, retention_start, rows,
  next_cursor}`；时间一律 UTC epoch 秒。
- 鉴权：`CPR_QUERY_TOKEN` 设置后要求 `Authorization: Bearer`；未设置时仅允许
  回环地址。裸 HTTP + API key 的边界：token 会明文过网，只适合受信网络或
  SSH 隧道；公网部署应加 TLS 反代。
- 本地拉取：`cpr pull derivatives --since ...` / `cpr pull forward`，
  合并规则为按 time/key 去重、远端优先、只增不删；watermark 存
  `.data/sync/watermarks.json`，只作为下次默认起点，不自动调度。
- 明确代价：B 类数据没有离线副本，超过 30 天不拉取，过期部分永久丢失；
  `capabilities.retention_start` 暴露当前最老可取时间。

### P0 非目标

- 不接币安实盘或测试网；`AccountKind.TESTNET / LIVE` 只保留枚举与创建校验。
- 不模拟挂单簿、部分成交、资金费、强平与杠杆 > 1；这些在 P1 与真实适配器一起实现。
- 不支持 `requires_htf=True` 的策略；P0 只运行执行周期策略。
- 不新增第二套信号实现；实盘/模拟与回测必须共用 `strategy.signals` 与
  `engine.run_backtest`。

## 游戏竞技场（Arena，2026-12-18）

- 定位：共用后端，另开独立前端 `frontends/arena/`（Vite + TypeScript + lightweight-charts，端口 5174），
  做成 AI 自主交易、破产打工的观赛型 Web 游戏；用户只围观，无手动下单入口。
- 后端：`arena/` 领域模块（枚举/对象/SQLite 存储/演示数据/服务）+ `server/arena/`（`router.py` / `schemas.py` / `presenters.py`）HTTP 接口；
  游戏库独立为 `.data/arena/arena.db`，不写 `trading.db`、研究证据或前向验证台账。
- P0 范围：`GET /api/arena/overview`、`GET /api/arena/leaderboard`、`GET /api/arena/agents/{id}`；
  首次访问且游戏库为空时自动播种确定性演示数据，供三块观赛页面展示。
- 前端页面：竞技场首页 `#/`、选手详情 `#/agent/{id}`、排行榜 `#/leaderboard`；
  首页含 Top 8、净值竞速、实时战报、高光与选手卡片墙。
- 详细设计见 `.memory/58-game-arena.md`。
- P1 增加 tick 引擎（`arena/engine.py`、`arena/runner.py`、`arena/feed.py`）、工具网关（`arena/gateway.py` + `/api/arena/tools/*` 与交易/决策/复盘/打工写接口）和 AI Worker（`arena/llm.py`、`arena/worker.py`，`cpr arena run` / `cpr arena worker`）；tick 引擎是 live 游戏库唯一状态写者，工具写入以挂单/决策/复盘/打工请求入队。
- P2 增加配置注册表（`arena/config_service.py` + `/api/arena/config`）与前端配置页 `#/config`：配置 LLM 提供商/模型、选手模型与运行参数、引擎/赛季参数；API Key 仍只从环境变量读取，不落库。
- 部署：两个前端保持独立 app（`frontends/chart/` 5173、`frontends/arena/` 5174），统一由 `Dockerfile`（`web` / `arena_web` target）、`docker-compose.yml`（`chart-frontend` / `arena-frontend` 服务）与 `start.sh` 启动。
