# `.memory` 索引

本目录保存项目的架构规范、预注册、研究记录与设计文档。本文件是唯一索引与准入规则：
**新增文档、状态变更、被替代关系，都先改这里，再改对应文档。**

## 准入规则

1. **命名**：`<编号>-<类型>-<slug>.md`；编号 2–3 位、单调递增、不复用（新号 = 当前最大 + 1）。
2. **类型**：`arch`（活文档：架构/领域/编码/评估口径）｜`log`（研究日志，append-only）｜
   `prereg`（预注册/预注册草案）｜`note`（设计/方案/研究记录）。
3. **状态**：`active` 活文档，随代码更新；`frozen` 已冻结/定稿，只读，修订另开新文档；
   `superseded` 已被替代/作废（保留作历史，不得用于判据）；`archived` 归档稿，不再维护。
4. **登记**：每篇文档必须在本索引有一行；无索引的文档视为不存在。
5. **替代**：预注册冻结后只追加结论，不改正文口径；被替代时索引改 `superseded` + 备注指向新文档，
   文档开头加一行 `> **已由 … 替代**`。
6. **巡检**：每季度检查一次——`superseded`/`archived` 不进主表；12 个月无引用且非预注册的文档改 `archived`。
7. 以上规则由 `tests/test_memory_index.py` 校验（覆盖、链接存在、编号唯一、类型/状态合法）。

## 索引

| 编号 | 标题 | 类型 | 状态 | 日期 | 备注 |
| --- | --- | --- | --- | --- | --- |
| [01](01-system-architecture.md) | 系统架构 | arch | active | 2026-10-24 |  |
| [02](02-domain-model.md) | 领域模型 | arch | active | 2026-10-24 |  |
| [03](03-coding-design.md) | 编码设计 | arch | active | 2026-10-24 |  |
| [04](04-evaluation.md) | 评估口径 | arch | active | 2026-10-26 |  |
| [05](05-research-log.md) | 研究日志 | log | active | 2026-11-02 |  |
| [06](06-preregistration-boundary-momentum.md) | 预注册：边界动量 v1 | prereg | frozen | 2026-11-02 |  |
| [07](07-preregistration-trendline.md) | 预注册：Zigzag 趋势线 v1 | prereg | frozen | 2026-11-10 |  |
| [08](08-exploratory-trendline-wide.md) | 探索性消融：趋势线宽括号 v1 | note | frozen | 2026-11-10 |  |
| [09](09-preregistration-smc-lth.md) | 预注册：SMC 流动性池尺度检验（LTH）v1 | prereg | frozen | 2026-11-13 |  |
| [10](10-review-console.md) | 复盘台（Review Console）设计稿 | note | frozen | 2026-11-14 |  |
| [11](11-strategy-htf-pullback.md) | 策略草案：多周期趋势内回调衰竭（HTF Pullback） | note | frozen | 2026-11-16 |  |
| [12](12-preregistration-trader-replica.md) | 预注册：108 笔交易复刻状态机 v2.3-b2.5-s2.0 | prereg | frozen | 2026-11-16 |  |
| [13](13-data-availability.md) | Binance 衍生品数据可用性（BTCUSDT） | note | frozen | 2026-11-17 |  |
| [14](14-strategy-htf-pullback-v2.md) | 策略预注册：多周期趋势内回调衰竭 V2（HTF Pullback V2） | prereg | frozen | 2026-11-18 |  |
| [15](15-preregistration-htf-pullback-g1-15m.md) | 预注册：HTF Pullback G1（仅结构翻转失效）15m/1h | prereg | frozen | 2026-11-17 |  |
| [16](16-preregistration-htf-pullback-v3-htf-stop.md) | 预注册：HTF Pullback V3（HTF 摆动止损 + 浮盈条件结构出场） | prereg | frozen | 2026-11-17 |  |
| [17](17-preregistration-htf-pyramid-oos.md) | 预注册：HTF AlphaTrend 回调金字塔（PR-1 前向 / PR-2 截面 OOS） | prereg | frozen | 2026-11-18 |  |
| [18](18-preregistration-alpha-double-break-fvg.md) | 预注册：AlphaTrend 二次跌破 × HTF FVG（4h/15m）v1 | prereg | frozen | 2026-11-19 |  |
| [19](19-preregistration-alpha-zigzag-fvg-pullback.md) | 预注册：AlphaTrend 段 × FVG 回撤限价（1h）v1 | prereg | frozen | 2026-11-19 |  |
| [20](20-preregistration-alpha-breakout-no-overlap.md) | 预注册：AlphaTrend 突破翻转 × 三线无重叠（v1） | prereg | frozen | 2026-11-20 |  |
| [21](21-alpha-breakout-no-overlap-levels.md) | 无重叠确认后的中间腿水平位：描述性研究（2026-11-21） | note | frozen | 2026-11-21 |  |
| [22](22-preregistration-alpha-breakout-no-overlap-v2.md) | 预注册：AlphaTrend 突破翻转 × 三线无重叠（v2：结构止损 + 固定 3R） | prereg | frozen | 2026-11-21 |  |
| [23](23-preregistration-pyramid-eth-diagnostic.md) | 预注册：ETHUSDT.P 顺势/逆势金字塔单标的诊断（描述性） | prereg | frozen | 2026-12-02 |  |
| [24](24-preregistration-trend-pyramid-v11-doge-eth.md) | 预注册：顺势金字塔 v1.1.0 DOGE/ETH 对比（描述性） | prereg | frozen | 2026-12-02 |  |
| [25](25-preregistration-trend-pyramid-v11-doge-eth-1m5m-spot.md) | 预注册：顺势金字塔 v1.1.0 DOGE/ETH 现货 1m/5m 对比（描述性） | prereg | frozen | 2026-12-02 |  |
| [26](26-preregistration-fade-pyramid-v10-doge-eth-1m5m-spot.md) | 预注册：逆势金字塔 v1.0.0 DOGE/ETH 现货 1m/5m 对比（描述性） | prereg | frozen | 2026-12-02 |  |
| [27](27-preregistration-symmetric-triangle.md) | 预注册：4h 对称三角形突破延续 v1 | prereg | frozen | 2026-12-03 |  |
| [28](28-preregistration-daily-bias-structure.md) | 预注册：日线偏向 × 5m 结构入场 v1 | prereg | frozen | 2026-12-04 |  |
| [29](29-preregistration-transient-time-patterns.md) | 预注册：短时段规律发现器 v1（北京时间小时桶） | prereg | frozen | 2026-12-04 |  |
| [30](30-preregistration-divergence.md) | 预注册：背离 v1 | prereg | frozen | 2026-12-04 |  |
| [32](32-preregistration-fib-retrace.md) | 预注册：笔确认后的斐波那契回撤幅度统计 v1 | prereg | frozen | 2026-12-06 |  |
| [33](33-indicator-structure-health.md) | 33・结构健康度指标（SHI）设计 v1 | note | frozen | 2026-12-06 |  |
| [34](34-market-structure-framework.md) | 市场结构分析框架（MSF v1） | note | frozen | 2026-12-07 |  |
| [35](35-preregistration-msf-structure-break.md) | 预注册：MSF 三笔结构突破事件表 v1 | prereg | frozen | 2026-12-06 |  |
| [36](36-preregistration-msf-incremental.md) | 预注册：MSF 三笔结构对 level BOS 的增量检验 v1 | prereg | frozen | 2026-12-07 |  |
| [37](37-preregistration-retest-entry.md) | 预注册：破位后回抽守住 level 的入场检验 v1 | prereg | frozen | 2026-12-07 |  |
| [38](38-preregistration-compression-break.md) | 预注册：破位前区间压缩的增量检验 v1 | prereg | frozen | 2026-12-07 |  |
| [39](39-preregistration-level-bos-direction.md) | 预注册：4h level BOS 的多空方向审计 v1 | prereg | frozen | 2026-12-07 |  |
| [40](40-preregistration-perp-bos-funding.md) | 预注册：USDT-M 永续 4h BOS + 资金费审计 v1 | prereg | frozen | 2026-12-07 |  |
| [41](41-preregistration-perp-bos-forward-paper.md) | 预注册：USDT-M 4h BOS 空头前向 paper（perp-bos-short-forward-v1） | prereg | frozen | 2026-12-07 |  |
| [42](42-preregistration-msf-falsification-atlas.md) | 预注册：MSF 事实层证伪 atlas v1 | prereg | frozen | 2026-12-07 |  |
| [43](43-universe-census.md) | 宇宙普查（Universe Census）v1 | note | frozen | 2026-12-08 |  |
| [44](44-trading-system.md) | 交易系统基调（v1，2026-12-08） | note | frozen | 2026-12-08 |  |
| [45](45-cost-frontier.md) | 成本前沿（`cost-frontier-v1`） | note | frozen | 2026-12-08 |  |
| [46](46-execution-cost.md) | L4 执行成本（`execution-cost-v1`） | note | frozen | 2026-12-08 |  |
| [47](47-system-book.md) | 交易系统总纲（v1，2026-12-10） | note | frozen | 2026-12-08 |  |
| [48](48-preregistration-fib-continuation.md) | 预注册：Fib 浅回撤延续交易 v1 | prereg | frozen | 2026-12-08 |  |
| [49](49-preregistration-roll-pyramid.md) | 预注册：小资金滚仓前沿（风险恒定加仓 / 浮盈加仓 / 单层对照） | prereg | frozen | 2026-12-08 |  |
| [50](50-structure-atlas-findings.md) | 结构图谱 Phase 1 结果（2026-12-09） | note | frozen | 2026-12-09 |  |
| [51](51-preregistration-atlas-1h-failed-breakdown.md) | 预注册草案：1h 三次下破未破（结构止损，forward-only，v2） | prereg | frozen | 2026-12-10 |  |
| [52](52-preregistration-mtf-spring-5m.md) | 预注册草案：1h 失败下破 × 5m CHoCH 执行层（forward-only） | prereg | frozen | 2026-12-10 |  |
| [53](53-preregistration-mtf-spring-v2.md) | 预注册草案：1h 失败下破 × 5m 首个反弹高点突破（v2，forward-only） | prereg | frozen | 2026-12-10 |  |
| [54](54-preregistration-orb-ny.md) | 预注册：纽约开盘区间突破（ORB-NY，5m，全新结构假设） | prereg | frozen | 2026-12-10 |  |
| [55](55-chanlun-indicator-spec.md) | 55・缠论结构指标设计 v1（AlphaTrendZigzag 作为笔） | note | frozen | 2026-12-11 |  |
| [56](56-tradingview-strategy-tester-features.md) | TradingView 策略回测（策略报告 / 策略测试器）功能采集 | note | frozen | 2026-12-17 |  |
| [57](57-tradingview-backtest-alignment-design.md) | TradingView 策略回测对齐设计（双口径 + 结果抽屉重组） | note | frozen | 2026-12-17 |  |
| [58](58-game-arena.md) | AI 股神竞技场（Arena，P0 观赛前端切片） | note | frozen | 2026-12-18 |  |
| [59](59-preregistration-alpha-fvg-break.md) | 预注册：AlphaTrend FVG 破线反转 v1 | prereg | frozen | 2026-12-19 |  |
| [60](60-preregistration-alpha-fvg-break-htf-v2.md) | 预注册：AlphaTrend FVG 破线反转 + HTF 趋势过滤 v2 | prereg | frozen | 2026-12-19 |  |
| [61](61-claim-ledger-trading-notes.md) | 交易心得 Claim Ledger v1 | note | frozen | 2026-12-29 |  |
| [62](62-preregistration-notes-daily-bias.md) | 预注册：交易心得 C01/C65/C66 每日偏向延续（日线） | prereg | frozen | 2026-12-28 |  |
| [63](63-preregistration-notes-session-overlap.md) | 预注册：交易心得 C31/C48 伦敦-纽约交集时段（5m） | prereg | frozen | 2026-12-28 |  |
| [64](64-preregistration-notes-sizing.md) | 预注册：交易心得 C80 亏损减半 / 盈利加仓（资金管理） | prereg | frozen | 2026-12-28 |  |
| [65](65-preregistration-notes-ema200.md) | 预注册：交易心得 C99 / C56 EMA200 定方向与 5m 跌破离场 | prereg | frozen | 2026-12-28 |  |
| [66](66-preregistration-notes-bracket.md) | 预注册：交易心得 C74 / C75 3% 止盈止损 + 24h 时间屏障 | prereg | frozen | 2026-12-28 |  |
| [67](67-preregistration-notes-sar.md) | 预注册：交易心得 C07–C10 AlphaValue + SAR 进出场 | prereg | frozen | 2026-12-28 |  |
| [68](68-preregistration-notes-breakout-time.md) | 预注册：交易心得 C42 突破时间的胜率（UTC 小时桶） | prereg | frozen | 2026-12-28 |  |
| [69](69-preregistration-notes-limit-tp.md) | 预注册：交易心得 C34 限价止盈 vs 收盘确认止盈 | prereg | frozen | 2026-12-28 |  |
| [70](70-preregistration-notes-vol-range.md) | 预注册：交易心得 C70 / C92 日线波动率定日内边界 | prereg | frozen | 2026-12-28 |  |
| [71](71-preregistration-notes-vol-pullback.md) | 预注册：交易心得 C45 放量回落时入场 | prereg | frozen | 2026-12-28 |  |
| [72](72-preregistration-notes-trade-frequency.md) | 预注册：交易心得 C63 频繁交易、手续费与净收益 | prereg | frozen | 2026-12-28 |  |
| [73](73-preregistration-notes-time-loss-cut.md) | 预注册：交易心得 C52 被套时持仓 24 小时后平仓 | prereg | frozen | 2026-12-28 |  |
| [74](74-preregistration-notes-rr-bracket.md) | 预注册：交易心得 C90 极值盈亏比 > 5 + 单笔风险 1% | prereg | frozen | 2026-12-28 |  |
| [75](75-preregistration-notes-time-loss-cut-v2.md) | 预注册（v2）：C52 被套 24h 平仓 vs 固定 30 天持有 | prereg | frozen | 2026-12-28 |  |
| [76](76-preregistration-notes-pyramid.md) | 预注册：交易心得 C73 5m AlphaTrend 分批入场 | prereg | frozen | 2026-12-28 |  |
| [77](77-preregistration-notes-rebreak.md) | 预注册：交易心得 C37 趋势段内 AlphaValue 回调/再突破次数 | prereg | frozen | 2026-12-28 |  |
| [78](78-preregistration-notes-alpha-pullback-entry.md) | 预注册：交易心得 C24 / C25 两种 AlphaValue 回调入场状态机 | prereg | frozen | 2026-12-28 |  |
| [79](79-preregistration-notes-trailing-tp.md) | 预注册：交易心得 C23 多头趋势下做多——跟踪止盈 vs 固定止盈 | prereg | frozen | 2026-12-28 |  |
| [80](80-preregistration-notes-open8-entry.md) | 预注册：交易心得 C76 8 点入场逻辑（TEST） | prereg | frozen | 2026-12-28 |  |
| [81](81-preregistration-notes-open8-entry-v2.md) | 预注册（v2）：C76 8 点入场逻辑——1 小时反转窗口放宽为最近 12 根 1h | prereg | frozen | 2026-12-28 |  |
| [82](82-preregistration-notes-time-stats.md) | 预注册：交易心得 C41 每日极值时间与突破时间统计（描述性） | prereg | frozen | 2026-12-28 |  |
| [83](83-preregistration-notes-mtf-resonance.md) | 预注册：交易心得 C44 多周期共振与最大共振周期 | prereg | frozen | 2026-12-28 |  |
| [84](84-preregistration-notes-minor-high-hold.md) | 预注册：交易心得 C17 / C18 小高点突破后的“站稳 / 未站稳”回调入场 | prereg | frozen | 2026-12-28 |  |
| [85](85-preregistration-notes-fvg-ob.md) | 预注册：交易心得 C95 / C96 高时间框架 FVG / OB 与低时间框架 OB 共振 | prereg | frozen | 2026-12-28 |  |
| [86](86-cross-section-domain.md) | 横截面研究域（XS）契约（v1，2026-12-28） | note | frozen | 2026-12-29 |  |
| [87](87-preregistration-xs-weekly-momentum.md) | 预注册：横截面周频动量 v1（xs-weekly-momentum-v1） | prereg | frozen | 2026-12-28 |  |
| [88](88-preregistration-perp-bos-independent-symbols.md) | 预注册：USDT-M 永续 4h BOS 空头 · 独立品种样本复核（perp-bos-indep-symbols-v1） | prereg | frozen | 2026-12-28 |  |
| [89](89-base-rate-pool.md) | 基率池（Base Rate Pool，base-rate-v4） | note | frozen | 2026-12-29 |  |
| [90](90-preregistration-base-rate-atlas-5m-staircase.md) | 预注册：usdm 5m 结构图谱高锚点 5 腿阶梯（base-rate，forward-only v1） | prereg | frozen | 2026-12-29 |  |
| [91](91-squeeze-momentum-exploration-plan.md) | 挤压动量（Squeeze Momentum）探索计划 — `squeeze-momentum-scan-v1` | note | frozen | 2026-12-30 |  |
| [93](93-preregistration-squeeze-usdm-4h-long-future5-v2.md) | 预注册草案：usdm 4h 挤压释放·持续≥8根 → ATR14 上升·未来5根（base-rate，forward-only v2） | prereg | frozen | 2026-12-30 | 替代 [92](92-preregistration-squeeze-usdm-4h-long-future5.md) |
| [94](94-strategy-smc-zigzag-sweep-choch.md) | `smc_zigzag_sweep_choch` 策略设计与前端使用说明 | note | frozen | 2026-12-31 |  |
| [95](95-directory-structure.md) | 目录结构方案 | note | frozen | 2026-12-31 | 已执行（2026-12-31） |
| [96](96-directory-migration-plan.md) | 目录迁移执行计划（2026-12-31） | note | frozen | 2026-12-31 | 已执行（2026-12-31） |
| [97](97-structure-atlas-plan.md) | 结构图谱计划（Phase 1）：AlphaTrend Zigzag 结构寻优 | note | frozen | 2026-12-10 |  |

## 已替代 / 归档

| 编号 | 标题 | 类型 | 状态 | 日期 | 备注 |
| --- | --- | --- | --- | --- | --- |
| [31](31-archive-alpha-htf-gate-4h5m.md) | 归档：`alpha_trend_indicator` 4h 门控 × 5m 翻转（双周期共振） | note | archived | 2026-12-04 | 归档稿 |
| [92](92-preregistration-squeeze-usdm-4h-long-future5.md) | 预注册草案：usdm 4h 挤压释放·持续≥8根 → ATR14 上升·未来5根（base-rate，forward-only v1） | prereg | superseded | 2026-12-30 | 已由 [93](93-preregistration-squeeze-usdm-4h-long-future5-v2.md) 替代（2026-12-30） |
