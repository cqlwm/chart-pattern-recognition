# 编码设计

## 核心原则

1. **纯函数核心与框架解耦**：`build_zigzag` 只接收 `high / low / trend / is_breakout` 四个序列，
   不 import 指标计算模块。边界用例可以直接手工构造数组，不需要跑 TA-Lib。
2. **包装器只做拼装**：`zigzag_indicator` 负责调用 `alpha_trend_indicator`、取列、写折线列，
   不重复实现任何指标逻辑，保证唯一事实来源。
3. **不修改入参**：`alpha_trend_indicator` 已在入参副本上写列；zigzag 继续在该副本上追加，
   调用方原始 DataFrame 保持不变。
4. **类型安全**：折点用 `@dataclass(frozen=True, slots=True)`；方向用 `IntEnum` 而非魔法数字；
   所有公共函数带完整类型注解，通过 `pyright` strict。
5. **常量集中**：列名常量定义在各模块顶部，禁止在函数体内散落字符串字面量。
6. **行情身份单一来源**：`core/instruments.py` 是 `Market` / `Instrument` 的唯一来源；
   API、缓存、回测 spec、台账、证据一律使用 `Instrument(market, symbol)`，禁止只传裸
   `symbol`。`market` 在 HTTP/CLI/前端输入边界之后必填，后端不得猜测市场；`.P` 等
   展示别名只允许出现在输入边界，不得写入缓存路径、spec_hash 或证据。
7. **同 symbol 不同市场严格隔离**：spot 与 usdm 的 `BTCUSDT` 必须命中不同缓存目录、
   不同 spec_hash、不同成交记录；任何“先现货后合约”的自动回退都视为缺陷。
8. **指标算术只有一份**：ATR / EMA / MFI / MACD 与挤压动量原语（SMA / 总体标准差 /
   滚动极值 / 线性回归端点 / 真实波幅）的唯一实现在 `core/indicators.py`，
   `core/atr.py`、`core/oscillators.py`、`core/squeeze_momentum.py` 只做入参校验与类型适配；
   改算术必须同步模块 docstring 里的契约条目与 `tests/test_indicators_conformance.py`
   的参照版本，否则派生输出会静默漂移。MACD（12/26/9）由缠论背驰层消费；现有
   `evaluation/alpha_flip_context.macd_series` 在 Phase 4 迁入 `indicators.macd` 并保持行为不变，
   其 warmup 口径与 TA-Lib 官方 MACD 不同、稳定区一致，测试按此锁定。

## 模块结构

```
src/chart_pattern_recognition/
  core/alpha_trend_indicator.py      # L1 指标（项目自有，唯一 L1 事实来源）
  core/zigzag.py                     # L3 结构
  core/trend_bars.py                 # L3.7 趋势 K 线聚合（展示事实）
  core/atr.py                        # ATR 叶子工具（L3.5 / L4.0 / L4a 共用）
  core/oscillators.py                # MFI 叶子工具（背离事实层用；与 core/atr.py 同级）
  core/squeeze_momentum.py           # Squeeze Momentum 叶子工具（BB / KC / 挤压三态 / 回归动量；与 core/atr.py 同级）
  core/patterns.py                   # L4a 规则形态：折点窗口 + ATR + 收盘价
  core/entries.py                    # L4c 入场变体：突破/回抽/延续/AlphaTrend
  core/exits.py                      # L4c 交易计划：结构止损 + 分层止盈 + 跟踪退出
  analysis/
    range.py                    # L4.5a RangeContext：形状/位置/宽度/边界触碰
    snapshot.py                 # L4.5a as-of 市场状态快照（纯核心 + 包装器）
    setups.py                   # L4.5b setup 触发规则（纯函数）
    zone_entry.py                # H3 区间入场：HTF 掩码对齐 + 触发 + 屏障
    swings.py                   # L4.5b 分形摆动点：confirm_index 决定可知时刻
    divergence.py               # L4.5b 背离：价格/振荡器关系 + 同几何对照（纯函数）
    liquidity_sweep.py          # L4.5b 流动性扫单：首次刺破消费 + 同几何对照
    order_block.py              # L4.5b 订单块：位移腿反向 K 线 + 回踩入场
    barriers.py                 # 叶子：目标/止损/超时/未决的逐根屏障模拟
    session_range.py            # L4.5b 开盘区间：会话时钟 + 首笔收盘突破 + 结构止损
    event.py                    # 叶子：primary / control 角色
    pools.py                    # 叶子：对侧摆动点池与目标价规则
    hypotheses.py               # L4.5b 多周期假设注册表（H1）
    trade_card.py               # L4.5d P3-paper/live 交易卡
    paper_monitor.py            # L4.6 P4 纸面交易监控
    cases.py                    # ETH 2026-10-27 case_study fixture
    overview.py                 # L4.5 行情概览：symbol 级五周期事实行 + 跨周期关键位表
    key_levels.py               # L4.5b 关键位：确认 Zigzag 折点（含突破翻转）+ Alpha/EMA，跨周期平铺
    invariance.py               # L4.6 未来污染与 as-of 不变性审计
    decision_log.py             # L4.5e 决策记录与 JSONL 日志
    convergence.py              # L4.5b 区间收敛：4 点预警 / 6 点确认 + 突破等级 + known_at
    convergence_store.py        # L4.5b 收敛候选、事件与设置（SQLite，known_at 唯一身份 + 幂等 upsert + append-only + 归档）
    chanlun/
      __init__.py               # 导出 ChanlunResult 与 pipeline 入口
      model.py                  # 领域对象与枚举（frozen dataclass）
      bi.py                     # AlphaTrend 折点腿 → 笔（confirmed/known_index）
      segment.py                # 特征序列 → 线段（第一/第二种情况 + 线段破坏校验）
      zhongshu.py               # 3 线段重叠 → 中枢；中枢关系 → 走势
      signals.py                # MACD 面积 → 背驰；1/2/3 类买卖点
      fractal_segments.py       # 实验原型：全局分型连接（不接入 API/策略）
      pipelines/pipeline.py               # 组装：zigzag → bi → segment → zhongshu → signals
  legs.py                       # L3.5 腿：过滤 + 归一化（L4b 用，规划中）
  structure.py                  # L3.6 编码：特征向量 + 符号串（L4b 用，规划中）
  pipelines/pipeline.py                   # 拼装：指标 → 折点 → ATR → Episode
  pipelines/convergence_jobs.py           # L5.2 收敛扫描 tick 调度：按 bar 收盘对齐、失败隔离
  paper_demo.py                 # CLI：H1 ETH case 的 P3-paper + P4 monitor
  replay/
    session.py                  # L4.10 逐根回放：市场视图（预计算 + 帧缓存 + 按时间定位）
    trader.py                   # L4.10 逐根回放：持仓视图（步进器 + 手动/策略模式，U 口径）
  cli/
    app.py                      # L5.1 argparse 子命令与退出码
    loader.py                   # 缓存优先的行情加载 + 缓存盘点
    view.py                     # as-of 视图与稳定 JSON 契约
    render.py                   # 纯文本表格 / 终端 K 线 / 报告
    plotext_chart.py            # 可选 plotext 彩色蜡烛图后端（惰性导入）
    commands.py                 # 子命令编排：data/analyze/chart/episode/patterns
    triangle.py                 # 对称三角形跌破统计（纯函数）
  research/
    base_rates.py               # Phase 0 基率池契约：情况 × 结果 × 测量窗 → 计数/频率/CI/基线/lift 区间/候选排序（base-rate-v4，禁策略字段）
    base_rate_gate.py           # Phase 0 唯一出口：候选 → 冻结预注册 Preregistration + registry / 台账 / 预算守卫
  evaluation/
    episodes.py                 # L4.0 段 → Episode 表（纯函数）
    stats.py                    # L4.0 基线 / lift / CI / 置换检验（纯函数）
    setup_samples.py            # L4.5c setup → 样本 + 方向匹配基线
    setup_registry.py           # L4.5c Tier / 证据 JSON 读写
    setup_report.py             # L4.5c 读取缓存并生成 setup 证据
    convergence_replay.py       # 收敛扫描器生命周期历史回放（镜像 _handle / store 语义 → ReplayEpisode）
    convergence_breakout.py     # 收敛 4/6 点确认后边界突破前瞻指标（窗口收益 / 区间倍数 / 事件指标 / 对照组 / 基准）
    convergence_breakout_report.py  # 收敛突破前瞻统计：读缓存 → 回放 → 聚合 → Markdown + JSON
    convergence_reverse_break.py    # 收敛突破内部首个顶点后两根反向 Zigzag 线段反向突破统计（单样本三态 + 去重）
    convergence_reverse_break_report.py  # 收敛反破统计：读缓存（可进程池并行）→ 聚合 → Markdown + JSON
    convergence_follow_structure.py     # 收敛突破内部首个顶点后三笔 Zigzag 结构是否顺势（复用 classify_window）
    convergence_follow_structure_report.py  # 收敛顺势三笔结构统计：读缓存（可进程池并行）→ 聚合 → Markdown + JSON
    convergence_setups.py               # 收敛候选交易模式：8 个候选臂 × 1ATR 止损 / rr×ATR 目标 / 72 根屏障 / 14bp 的屏障模拟
    convergence_setups_report.py        # 收敛候选交易模式探索：读缓存（可进程池并行）→ 聚合（臂 × rr / 分周期 / 分方向）→ Markdown + JSON
    base_rate_report.py                 # Phase 0 基率池：读 trade-review 七类既有报告 JSON → BaseRateCell 池 + 候选排序 → BASE_RATES.md/.json（读核验 sidecar 回填广度/分段，事件集不一致则忽略；SQUEEZE_MOMENTUM 仅读默认口径、只收 squeeze_expansion 族）
    base_rate_checks.py                 # Phase 0 基率池核验：读本地 klines 重算 convergence_breakout 的广度与分年分段 → BASE_RATES_CHECKS_{market}.json
    base_rate_prereg.py                 # Phase 0 唯一出口 CLI：候选 → base_rate_gate.declare_preregistration → BASE_RATES_PREREGS.json；`--void <id> --reason ...` 标记作废（同 cell 仅旧记录 void 后可用新 ID 重开）
    base_rate_forward.py                # Phase 0 前向采样与判据：预注册（void 直接拒绝退出 1）→ klines 回放（结构图谱 / 挤压释放双分支）→ ForwardSample / SqueezeForwardSample JSONL → pending/passed/killed → BASE_RATE_FORWARD_*.md/.json；终态写 evidence + 台账
    squeeze_momentum_report.py          # 挤压动量基率扫描（squeeze-momentum-scan-v1，只读探索）：squeeze_momentum + ATR14 → 释放/四态/翻色/过零事件格 × 未来 3/5/10 根 ATR14 扩张·涨跌 + 同口径基线/广度/2025-2026 分段 → SQUEEZE_MOMENTUM_{market}_{interval}[_tag].md/.json
    squeeze_midsmall_report.py          # 随机中小市值挤压动量探索（squeeze-midsmall-exploratory-v1，只读探索）：分层随机选币（固定 seed/快照日，审计池数量与排除原因）→ 复用 squeeze_momentum_report + collect_squeeze_forward 非重叠口径 → SQUEEZE_MOMENTUM_{market}_{interval}_MIDSMALL_RANDOM.md/.json；不写 evidence/trials、不改预注册
    zone_entry_report.py        # H3 证据：70/30 切分 + 状态判定 + JSON
    range_ablation.py           # L4.5c range shape/location 探索性分层报告
    trade_review.py             # L4.5c 逐笔复盘：结构重算 + 规则核对 + 盈亏归因
    exit_variants.py            # L4.5c 出场对照：同一入场 × 多套 SL/TP（仅诊断）
    pattern_confluence.py       # L4.5c 形态共振：S3 × 同向确认形态（仅诊断）
    mtf_pullback.py             # L4.5c MTF 回抽：1h 机会 × 15m 入场/出场（仅诊断）
    orb_report.py               # L4.5c ORB-NY：NY + 3 安慰剂时段 × 季度 bootstrap（仅诊断）
    alpha_flip_context.py       # L4.5c 翻转上下文：MACD/量能/OBV/背离 × 五分位/AUC/FDR（仅诊断）
    alpha_flip_lead.py          # L4.5c 翻转前兆链：MFI 门控/破 alpha/拐头 × 领先时间、翻转率、前向屏障（仅诊断）
    alpha_pullback_report.py    # L4.5c alpha_value 回踩事件：首次回踩 vs 近失/随机对照 × MFE/MAE/翻转止损
    candidate_beta_audit.py     # L4.5c 候选 Beta 归因：同窗口篮子基准 × OLS/块重采样/前向状态
    structure_scan.py           # L4.5c 结构基率：统一 1 ATR / 2R·3R 比较
    trend_breakout_retest.py    # L4.5c 趋势突破回抽：4h 趋势 + 1h 突破回抽
    breakout_filters.py         # L4.5c 突破回抽过滤器：预声明维度分箱
    structural_exits.py         # L4.5c 结构出场对照：前高前低/测量/Alpha/4h 跟踪
    fvg_entry.py                # L4.5c FVG 限价入场：maker/taker 双成本
    fvg_hold.py                 # L4.5c FVG 触及概率：对称竞速 + 同深度对照
    liquidity_sweep_report.py   # L4.5c 扫单证据：三档目标 × 对照组 + FDR + Tier
    divergence_report.py        # L4.5c 背离证据：闸一（方向命中率）+ 屏障 + Tier + 台账
    order_block_report.py       # L4.5c 订单块证据：pool/2R × 同色对照 + FDR + Tier
    rule_stats.py               # L4.5c 通用聚合：分布/切分/广度/重叠率 + Tier
    pct_brackets.py             # 诊断：固定百分比括号的美元账本
    trailing_exits.py           # 诊断：固定止盈 vs 移动止损的美元账本
    pattern_exits.py            # L4c 形态 × 出场模式聚合与报告
    entry_exit_matrix.py        # L4c 入场 × 出场矩阵聚合
    entry_exit_report.py        # L4c 读取缓存并打印矩阵报告
    walk_forward.py             # L4c regime 分层 walk-forward
    walk_forward_report.py      # L4c 读取缓存并打印 walk-forward 报告
    pattern_report.py           # L4c 读取缓存行情并打印报告
    history.py                  # L4.0 分页拉取 + parquet 缓存（唯一 IO 模块）
  server/
    binance.py                  # 行情客户端 + 纯解析函数 + 区间分页 + 24hr ticker
    tickers.py                  # 自选批量行情：ticker 快照解析 + 按市场 5s TTL 缓存
    ticker_schemas.py           # 自选批量行情 DTO
    cache.py                    # 进程内 TTL 缓存 + 同 key 单飞
    keepalive.py                # 连接保活：活跃期内定期 ping，空闲超时自动停
    klines_store.py             # 磁盘缓存：只存已收盘、按间距判缺口、头部核实下界、空洞后移起点
    quotes.py                   # 行情读取编排：内存 → 磁盘 → 缺口补拉；include_forming 开关控制是否拉未完成 K 线
    convergence.py              # 收敛监控 API：候选/事件/状态/SSE/人工处置（只读写候选库）
    convergence_schemas.py      # 收敛监控 DTO
    schemas.py                  # API DTO
    app.py                      # FastAPI 应用
tests/
  test_zigzag.py                # 纯函数核心 + 包装器 + 折点特征化
  test_convergence.py           # L4.5b 收敛结构：4/6 点、顶点、突破等级、时点
  test_convergence_store.py     # 收敛候选：幂等 upsert、事件、突破等级、排序、归档清理
  test_convergence_jobs.py      # 收敛调度：bar 收盘对齐、批次、失败隔离、设置热更新
  test_convergence_api.py       # 收敛 API：候选 DTO、排序、事件游标、设置、清理、心跳降级、SSE 帧
  test_convergence_replay.py    # 收敛回放：镜像扫描器生命周期、首次发现约束、升级/过期、冻结快照
  test_convergence_breakout.py  # 收敛突破样本：方向对称、窗口/事件指标、截断、对照组、基准
  test_convergence_breakout_report.py # 收敛突破统计：聚合、加权基准、Markdown 渲染、缓存读取
  test_convergence_reverse_break.py   # 收敛反破样本：向上/向下对称、腿1/腿2达成、严格收盘、腿间/窗外不算、删失、去重
  test_convergence_reverse_break_report.py # 收敛反破统计：聚合（删失不进分母）、全周期合计、4to6 分组、Markdown、缓存读取
  test_convergence_follow_structure.py # 收敛顺势三笔结构：突破腿定位（含边界）、上升/下降/逆势/收敛/扩散/无结构、删失、去重
  test_convergence_follow_structure_report.py # 收敛顺势统计：聚合（删失不进分母）、形态分布、全周期合计、4to6 分组、Markdown、缓存读取
  test_convergence_setups.py          # 收敛候选交易模式：屏障模拟（目标/止损/同根先止损/超时/截断/非法输入）、8 臂展开与方向、跳过、analyze_frame 冒烟
  test_convergence_setups_report.py   # 收敛候选交易模式报告：聚合（空行/CI/全周期/分方向）、Markdown 渲染、JSON 序列化、缓存读取
  test_base_rates.py            # 基率池契约：门槛/校验/策略字段拒绝/cell_id/序列化 round-trip/去重/lift 区间/候选排序
  test_base_rate_report.py      # 基率池报告：七类源报告适配对拍、候选写出、大家族截断、Markdown 渲染、CLI 幂等、sidecar 回填与快照漂移忽略、squeeze_expansion 映射与参数变体排除
  test_base_rate_checks.py      # 基率池核验：全 bar 基线同口径、UTC 年切分、广度（不可测为 None）、分年分段 lift、payload 形状
  test_base_rate_gate.py        # 基率池出口：非候选/未核验/重复/台账/预算校验、spec_hash 稳定性、registry round-trip 与指纹校验、作废/同 cell 换新 ID 重开
  test_base_rate_prereg.py      # 基率池出口 CLI：声明一次、重复拒绝、未知格拒绝、--void 作废与重开路径
  test_base_rate_forward.py     # 基率池前向采样与判据：结构图谱 + 挤压释放定义解析、合成折点/挤压段样本、非重叠、pending/passed/killed、证据/台账幂等、void 预注册拒绝、双分支 CLI 端到端
  test_squeeze_momentum_report.py # 挤压动量基率扫描：四态/挤压段/释放事件、lift 区间、fingerprint、因果性、手工计数对拍、聚合 CI/广度/分段/雷达/INSUFFICIENT、渲染/JSON、CLI 落盘与自定义参数命名
  test_squeeze_midsmall_report.py # 随机中小市值挤压探索：确定性分层抽样、排除审计、as-of 快照、池不足拒绝、单品种非重叠分析、payload/Markdown/CLI 只读边界、真实缓存回归精确复现 12 币与 pooled 数值
  test_tickers.py               # 自选批量行情：解析、过滤、缓存、市场隔离
  test_ticker_api.py            # /api/ticker：参数校验、DTO、上游错误
  test_binance_ticker.py        # 24hr ticker：市场端点、限流观察、错误收敛
  test_trend_bars.py            # 趋势 K 线：翻转归属、OHLC 夹取、未完成段、量能守恒
  test_patterns.py              # L4a 形态识别：规则、状态、时点、去重
  test_entries.py               # L4c 入场变体
  test_exits.py                 # L4c 结构止损/分层止盈/跟踪退出
  test_entry_exit_matrix.py     # L4c 入场 × 出场矩阵
  test_walk_forward.py          # L4c regime 分层 walk-forward
  test_legs.py                  # 腿过滤、合并、时点
  test_structure.py             # 编码、符号、特征布局
  test_episodes.py              # Episode 生成、出场分支、成本口径
  test_setups.py                # L4.5b setup 触发规则
  test_zone_entry.py            # H3 区间入场：因果、几何、屏障
  test_hypotheses.py            # L4.5b H1 注册与 ETH case fixture
  test_trade_card.py            # L4.5d paper/live 卡与 JSONL
  test_paper_monitor.py         # L4.6 target/stop/timeout/MFE/MAE
  test_setup_samples.py         # L4.5c setup 样本与基线
  test_setup_report.py          # L4.5c 统计、Tier、FDR、JSON
  test_stats.py                 # 基线、lift、CI、置换检验
  test_pipeline.py              # 胶水层
  test_history.py               # 分页、缓存、增量
  test_snapshot.py              # L4.5a 快照：结构、regime、关键位、as-of
  test_range.py                 # RangeContext：形状/位置/触碰/宽度
  test_range_ablation.py        # range 分层证据：状态、BH、JSON
  test_trade_review.py          # 逐笔复盘：结构、规则、归因、稳定输出
  test_exit_variants.py         # 出场对照：同根先止损、成本、结构上限、部分跟踪
  test_pattern_confluence.py    # 形态共振：方向/年龄/分数过滤、汇总、输出
  test_mtf_pullback.py          # MTF 回抽：CHoCH/HL 入场、固定目标、结构退出
  test_structure_scan.py        # 结构基率：统一括号、同根先止损、聚合
  test_trend_breakout_retest.py # 突破回抽：回抽确认、固定/结构止损、聚合
  test_breakout_filters.py      # 过滤器：分箱、PASS 门槛、输出
  test_structural_exits.py      # 结构出场：同事件换出场、目标位、非法止损
  test_fvg_entry.py             # FVG：缺口识别、限价成交、成交根不止盈、双成本
  test_fvg_hold.py              # FVG 触及：缺口识别、触及、竞速、守住、lift
  test_swings.py                # 摆动点：分形判定、并列、幅度、未来污染
  test_oscillators.py           # MFI 叶子：warmup、饱和边界、因果性、入参纯净
  test_squeeze_momentum.py      # 挤压动量：BB/KC/三态/回归动量、Pine 参考对照、warmup、边界、因果性、入参纯净
  test_divergence.py            # 背离：四种背离、同几何对照、可知时刻、去重、as-of 未来污染
  test_divergence_report.py     # 背离证据：闸一、滞后分布、屏障口径、台账幂等
  test_liquidity_sweep.py       # 扫单：首次刺破消费、目标池无前视、对照、排除计数
  test_liquidity_sweep_report.py # 扫单证据：成本、切分、Tier 降级、台账幂等
  test_barriers.py              # 屏障：同根先止损、超时、未决、成本
  test_order_block.py           # 订单块：位移腿、最后反向 K 线、回踩、对照
  test_order_block_report.py    # 订单块证据：基线、切分、Tier、台账
  test_pools.py                 # 目标池：最近可用、已破/未确认排除、固定 R
  test_trailing_exits.py        # 移动止损：只上移、不用当根高点、按追踪价成交、空头镜像
  test_overview.py              # L4.5 行情概览：事实行、as-of、EMA×zigzag、未来污染
  test_key_levels.py            # L4.5b 关键位：支撑/阻力、突破翻转、收盘口径、跨周期平铺
  test_snapshot_replay.py       # L4.6 未来污染审计
  test_replay_session.py        # L4.10 市场视图：预计算 ≡ 物理截断、帧幂等、滑窗反例、按时间定位
  test_replay_trader.py         # L4.10 持仓视图：手动/策略模式、U 换算、跨根推进、估值口径
  test_server_replay.py         # L4.10 端点：会话生命周期、index/manual 互斥、手动字段白名单、TTL/LRU 淘汰
  test_decision_log.py          # L4.5e 决策记录与 JSONL
  test_server.py                # 行情解析、区间分页 + API（含行情缓存复用）
  test_cache.py                 # TTL 缓存：过期、容量、单飞
  test_keepalive.py             # 保活：活跃窗口、空闲淘汰、失败吞掉、线程启停
  test_klines_store.py          # 磁盘缓存：间距缺口、已收盘过滤、原子写、元数据、空洞后移起点
  test_quotes.py                # 分层读取：稳态尾部刷新、中间缺口、头部核实、空洞后移起点、降级
frontends/chart/
  src/                          # Vite + TS 前端
    replay.ts                   # L4.10 播放器状态机（速度、在途保护、seek/play/pause），与 DOM 解耦
    replay.test.ts              # 播放器 8 组断言（node 直跑）
    replayApi.ts                # 回放三端点客户端（DELETE 404 不抛）
    replayChart.ts              # 每帧裁图：只留 <= 游标的 K 线，清空未来结构
    replayChart.test.ts         # 裁图与按时间二分定位
    replayPanel.ts              # 回放抽屉：会话设置、播放控制、手动下单、账户/持仓/成交/权益曲线
```

## 结构中间层设计（L3.5 / L3.6）

两层都是 `pivots → legs → window` 的纯函数，只吃数组，不 import 指标层。ATR 由调用方传入；
`core/atr.py` 是第三方 `ta` 库的薄封装，放在**叶子位置**，让 `legs.py` 与 `evaluation/` 都能依赖它
而不互相依赖。这样换掉 AlphaTrend（例如换成真正的 ATR 阈值 ZigZag）时，这两层一行都不用改。

```python
# legs.py
@dataclass(frozen=True, slots=True)
class LegSpec:
    min_amplitude_atr: float = 1.0
    min_duration_bars: int = 1

DEFAULT_LEG_SPEC = LegSpec()

def build_legs(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    spec: LegSpec = DEFAULT_LEG_SPEC,
) -> list[Leg]: ...
```

`build_legs` 单次扫描，O(n)：

1. 只取 `confirmed=True` 的折点，两两配对成原始腿。
2. 流式过滤：`pending` 为空时，达标的腿直接输出、不达标的挂起；`pending` 非空时与到来的
   原始腿合并（丢掉中间折点，起点取 `pending.start`、终点取新腿 `end`），合并后达标则输出、
   否则继续挂起。
3. 扫描结束，残留的 `pending` 不输出——它还没有后继可供合并，无法判断是否达标。
4. 在**已输出**序列上补算 `retrace_ratio`（首腿为 `None`）。

这样既保住方向交替，又保证"输出腿一经产出不再改变"：已输出的腿两端均已确认、ATR 与幅度已固定。

```python
# structure.py
class Symbol(StrEnum):
    HH = "HH"; EH = "EH"; LH = "LH"
    HL = "HL"; EL = "EL"; LL = "LL"

@dataclass(frozen=True, slots=True)
class EncoderSpec:
    leg_count: int = 3
    epsilon_atr: float = 0.1
    encoder_version: str = "leg3-v1"

DEFAULT_ENCODER_SPEC = EncoderSpec()

def encode_window(
    pivots: Sequence[ZigzagPivot],
    legs: Sequence[Leg],
    atr: ArrayLike,
    spec: EncoderSpec = DEFAULT_ENCODER_SPEC,
) -> StructureWindow | None: ...
```

- 传入完整 `pivots` 而非只有窗口内的腿：符号需要窗口外**再前一个同类折点**才能判定。
- 历史不足、或符号/回撤无法计算时返回 `None`，不产出半成品窗口——半成品会污染语料库。
- 特征顺序由模块级 `_FEATURE_NAMES` 固定；改动顺序或维度必须提升 `encoder_version`。

### 边界校验

| 位置 | 校验 | 失败行为 |
| --- | --- | --- |
| `build_legs` | `atr` 长度覆盖最大折点下标 | `ValueError` |
| `build_legs` | 折点 `index` 严格递增、`kind` 严格交替 | `ValueError` |
| `build_legs` | `atr[end_index]` 非有限（warmup 区） | 该腿丢弃 |
| `encode_window` | 腿数不足 / 符号不可算 / 回撤为 `None` | 返回 `None` |

> L3.5 是 L4 的输入边界，因此在这里做防御性校验是"参数校验在边界"的落点，
> 不是在核心分段逻辑里重复校验。

## L4a 形态层设计

`core/patterns.py` 是纯函数核心：只吃 `pivots + atr + close`，不 import 指标层、`legs.py`、
`structure.py`、`evaluation/` 或 `server/`。

```python
def detect_patterns(
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    close: ArrayLike,
    *,
    settled_index: int | None = None,
    spec: PatternSpec = DEFAULT_PATTERN_SPEC,
) -> list[PatternMatch]: ...
```

设计要点：

1. **窗口直接来自折点**：3 折点（双顶/底）、5 折点（头肩）、6 折点（三角/楔形）。
   不合并腿——合并会丢掉肩部与颈线第二触点；末折点未确认时仍作为 forming 候选。
2. **噪声是谓词不是变换**：窗口内每条腿必须满足 `min_leg_bars` / `min_leg_atr`，
   否则整窗丢弃。这样不会改变折点序列，形态顶点与前端 zigzag 完全对齐。
3. **几何与状态分离**：每个 matcher 只返回几何候选（顶点、guide、几何分、触发线），
   由统一的 `_finalize` 计算突破、状态、`confirmed_at`、评分与 guide 延伸，避免 6 类形态
   各写一遍时点逻辑。
4. **结构硬条件与评分分离**：只保留折点序列、腿有效、头/谷的相对位置、轨道单调与收敛等
   结构条件；肩差、颈线倾斜、峰差、步长、收敛度等进入连续评分。全部阈值集中在
   `PatternSpec`，对外只暴露 `min_score` 一个严格度参数。
5. **无未来数据**：只使用 `confirm_index` 与 `<= settled_index` 的收盘价；
   `confirmed_at_index = max(突破根, 窗口内最大 confirm_index)`。
6. **去重**：同类型按 `score desc, end_index desc` 贪心，共享 `>=2` 个折点即抑制；
   跨类型严格包含时保留较大结构，仅 confirmed 小结构可替代 forming 大结构；
   非包含的部分重叠允许共存。
7. **输入校验在边界**：`atr`/`close` 等长、折点 index 严格递增且 kind 交替、
   index 不越界；违反抛 `ValueError`。`settled_index < 0` 或折点不足 3 返回 `[]`。

## L4c 交易计划层设计

### 入场变体（core/entries.py）

```python
def build_entry_plan(
    pattern: PatternMatch,
    bars: DataFrame,
    atr: ArrayLike,
    pivots: Sequence[ZigzagPivot],
    alpha_value: ArrayLike,
    trend: ArrayLike,
    is_breakout: ArrayLike,
    mode: EntryMode,
    spec: EntrySpec = DEFAULT_ENTRY_SPEC,
) -> EntryPlan | None: ...
```

- 五种模式：`breakout / retest_neckline / retest_continuation / alpha_retest /
  alpha_resumption`；只返回已触发入场，未触发返回 `None`。
- 回抽用颈线 + `retest_tolerance_atr` 判定触碰，并要求收盘回到突破方向；
  延续用回抽窗口的极值作为二次突破位。
- AlphaTrend 回抽先等反向 `is_breakout`，再等收盘失守 `alpha_value`；
  回落再等同向 `is_breakout`。所有等待从形态确认点起算，超过上限即无入场。
- 入场计划只描述“在哪里进”，不重复止损/止盈；`exits.build_exit_plan` 接收
  `entry_index` 覆盖默认确认根。

### 出场计划（core/exits.py）

`core/exits.py` 只做两件事：**把形态翻译成价位**，**按 K 线模拟成交**。不识别形态、不计算统计。

```python
def build_exit_plan(
    pattern: PatternMatch,
    bars: DataFrame,          # 或等长数组
    atr: ArrayLike,
    pivots: Sequence[ZigzagPivot],
    alpha_value: ArrayLike,
    spec: ExitSpec = DEFAULT_EXIT_SPEC,
) -> ExitPlan | None: ...

def simulate_exit(
    plan: ExitPlan,
    bars: DataFrame,
    atr: ArrayLike,
    alpha_value: ArrayLike,
    trend: ArrayLike,
    is_breakout: ArrayLike,
    spec: ExitSpec = DEFAULT_EXIT_SPEC,
) -> TradeResult: ...
```

设计要点：

1. **纯函数**：不 import `server/`、`evaluation/` 或指标层；AlphaTrend 数组由调用方传入。
2. **计划与模拟分离**：`build_exit_plan` 只使用入场时已知的信息；`simulate_exit` 才逐根
   推进，回抽高低点、保本与跟踪止损都在模拟中更新。
3. **结构优先，ATR 兜底**：止损 `max(颈线 + ATR 下限, alpha_value + 缓冲)`；TP1 取最近
   反向折点并与最小 ATR 距离比较；TP2 取下一结构位或 ATR 目标中较近者。
4. **分层成交**：TP1/TP2/runner 的份额与成交价都进入 `TradeResult`；`r_net` 按份额加权，
   成本只按全仓位计一次。
5. **同根优先级**：止损优先于止盈，TP1 与 TP2 可同根成交；不引入分笔假设。
6. **无未来数据**：结构位必须满足 `confirm_index <= entry_index`；首版不使用回抽高低点做
   动态止损，避免“先被初始止损扫掉、再谈收紧”的顺序问题；时间边界 =
   `min(下个折点 confirm, entry + max_hold_bars)`。
7. **固定 ATR 对照**：同一 `ExitPlan` 结构可构造 `tp1_fraction=1.0`、`tp2=runner=0`
   的单屏障计划，用于和结构出场做同入场、同成本的对照。

## L4.5a 快照层设计

```python
@dataclass(frozen=True, slots=True)
class SnapshotInputs:
    bars: DataFrame
    pivots: tuple[ZigzagPivot, ...]
    atr: NDArray[np.float64]
    ema: NDArray[np.float64]
    alpha_value: NDArray[np.float64]
    patterns: tuple[PatternMatch, ...]

def prepare_inputs(df, *, settled_index, atr_multiple=1.0, period=8, ema_period=200, pattern_min_score=0.45) -> SnapshotInputs: ...
def build_snapshot(inputs, *, symbol, interval, as_of_index, spec) -> MarketSnapshot: ...
def snapshot_from_frame(df, symbol, interval, *, as_of_index=None, ...) -> MarketSnapshot: ...
def snapshot_to_dict(snapshot) -> dict[str, object]: ...
def snapshot_hash(snapshot) -> str: ...
```

1. **纯核心与包装器分离**：`build_snapshot` 只读 `<= as_of_index`；`prepare_inputs`
   可以跑指标/形态，但 `build_snapshot` 必须自己过滤：P0 只收 confirmed 折点与
   confirmed 形态，不信任调用方传入的“已经过滤好”的输入。
2. **as_of 是唯一时钟**：不读 `len(bars)` 推断当前时刻；不做 `settled = n - 2` 的二次假设。
   线上调用方传 `as_of_index = len(df) - 2`，回放传历史下标。
3. **未确认值不是事实**：`ZigzagPivot.price` 的 forming 值是整段极值，可能被未来 K 线
   改写；P0 不把它放进快照。`StructureSnapshot.forming` 字段保留，但恒为 None。
4. **缺失数据显式化**：ATR/EMA 不可算时字段为 None 或 `NA`，并写进 `DataQuality`；
   不用 0 或前值填充，避免把 warmup 伪装成有效状态。
5. **稳定序列化**：`snapshot_to_dict` 手写字段映射，不直接 `dataclasses.asdict`；
   enum 转字符串、NaN 转 None；`snapshot_hash` 对排序后的紧凑 JSON 取 SHA-256。
6. **当前态而非历史陈列**：`pattern_max_age_bars` 过滤掉过老形态，避免把 1000 根前的
   已确认形态挂在“当前状态”里；结构位可以老，形态状态必须是近期的。
7. **审计独立**：`replay.py` 用“全历史输入 + 污染未来”路径调用 `build_snapshot`，
   专门捕捉 `prepare_inputs` 或 `build_snapshot` 偷偷使用未来数据。

### 快照测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 6 个折点、as_of 在中间：last_price、regime、state、levels 与手算一致 |
| as-of 过滤 | `confirm_index > as_of` 的折点不得出现；`index > as_of` 的折点不得出现 |
| 未来污染 | 把 as_of 之后的 OHLCV 改成极端值，快照必须逐字段相等 |
| 结构标签 | HH/HL → uptrend，LH/LL → downtrend，混合 → range，样本不足 → unknown |
| 关键位 | 支撑取最近下方 confirmed LOW，阻力取最近上方 confirmed HIGH；alpha 价位按上下侧归类 |
| 空值 / warmup | ATR/EMA 为 NaN → `na` / None，但快照仍可返回，`quality` 标记未就绪 |
| 异常 | `as_of_index` 越界、数组长度不一致、last_price 非有限 → `ValueError` |
| 幂等 | 同一输入重复调用，`snapshot_to_dict` 与 `snapshot_hash` 完全一致 |
| 形态 | 只收 `confirmed` 且 `confirmed_at_index <= as_of`；forming 与过老形态不进入 P0 |
| 回放 | 因果数据在采样点全部通过；故意泄漏的 snapshot 函数必须被审计捕获 |
| 日志 | `decision_id` 稳定、JSONL append/read 往返、坏行报错 |

## L4.5 行情概览设计

```python
def build_timeframe_overview(df, *, symbol, interval, as_of_index=None, spec=...) -> TimeframeOverview: ...
```

概览层只做一件事：把单个周期在 as-of 上的事实整理成一行；symbol 级聚合由 server 固定五行完成。
它不读取证据库、不计算收益、不产出动作。

1. **只描述事实**：bar 涨跌/振幅/ATR、AlphaTrend 段状态与触及、EMA200 位置与 zigzag 交叉、
   zigzag 结构/未确认折点、confirmed 形态、关键位；无 action/entry/stop/target/size。
2. **as-of 唯一时钟**：先 `df.iloc[:as_of+1]` 再 `prepare_inputs`；forming 折点的**价格**只能
   显式标记“未确认、可能变化”，不能进入 confirmed 结构/关键位。但 running low/high 已越过
   前一个同类 confirmed 折点超过 `epsilon_atr` 时，`forming_label` 可以提前给出 LL/HH；
   该标签只用于 `RangeFact.shape`，不改变 confirmed 边界。
3. **每行独立**：固定 1d/4h/1h/15m/5m，各自最后一根已收盘 K 线；不按行号跨周期对齐。
4. **复用 snapshot**：结构/regime/关键位/形态/质量直接来自 `MarketSnapshot`；overview 只补
   bar 涨跌、AlphaTrend 段、EMA×zigzag 交叉、EMA 关键位与 provisional label/range。
5. **纯函数**：`build_timeframe_overview` 不 import FastAPI；`ema_zigzag_intersection` /
   `overview_levels` 可单独测试。
6. **provisional 只在概览层**：`forming_label` 与 `RangeFact` 不改 `MarketSnapshot` /
   `snapshot-v2`，也不进入 `detect_patterns`、策略或证据链；`RangeFact.high/low` 仍只用
   confirmed 折点，provisional 只参与 `shape` 的标签序列。
7. **并发加载**：server 层五周期用线程池并发执行 `load_ohlcv` + `build_timeframe_overview`，
   总耗时取最慢周期而非五次串行之和；结果仍按 `spec.intervals` 顺序收集，单周期异常在
   worker 内转为 error 行，不影响其他周期。概览只使用已收盘 K 线：调用
   `load_ohlcv(..., include_forming=False)`，内存 TTL 过期后重读磁盘也不触网，只有新 bar
   已收盘且缓存缺失时才补拉；对应 `as_of_index = len(frame) - 1`（最后一根即已收盘）。
   计算耗时约每周期 5–10ms，瓶颈原本在网络补拉。

### 概览测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 五周期行字段与 snapshot 一致；bar/alpha/ema/zigzag/levels 手算一致 |
| 边界：as-of | `as_of=0` 无前收；显式末根允许；越界报错 |
| 边界：warmup | ATR/EMA 未就绪时显式 NA/None，不伪造 |
| 未来污染 | 截断帧 vs 全帧（污染未来）逐字段相等；forming 折点不被未来行改写 |
| 优先级 | 收盘穿越 > 影线触及 > none；关键位按 abs distance 排序、最多 4 |
| 幂等 | 同一帧重复调用结果一致 |
| 空值 | 空 patterns/levels、零 crossings、flat bar |
| provisional | running low/high 越过前一个同类 confirmed 折点：LL/HH guaranteed；容差内 borderline；未破位 unknown；confirmed-only mixed vs +provisional expanding |
| 失败 | 单周期失败为该行 error，不影响其他行 |

## L4.5b 关键位表设计（key-levels-v1）

```python
def build_key_level_facts(inputs: SnapshotInputs, *, as_of_index: int) -> tuple[KeyLevelFact, ...]: ...
def aggregate_key_levels(frames: Sequence[KeyLevelFrame], *, reference_interval: str = "5m") -> KeyLevelTable: ...
```

1. **来源限定**：一期只取三类——confirmed Zigzag 折点（`confirm_index <= as_of_index`）、
   as-of AlphaValue、as-of EMA200。未确认折点、5 根分形摆动点、FVG、趋势线、区间边界不进入。
2. **折点生命周期（三态）**：`ACTIVE`（未破：高点=阻力、低点=支撑）→ 确认后首次收盘
   越过（高点 `close > price` / 低点 `close < price`）转 `FLIPPED`（潜在支撑/潜在阻力，
   记录 `break_time`）→ 翻转后任一收盘回到原侧（高点 `close <= price` / 低点
   `close >= price`）转 `INVALIDATED`（终态）。失效折点恢复原角色是错误行为：
   它必须永久剔除，不因后续再次突破而复活；只输出 ACTIVE / FLIPPED 行。
3. **收盘突破**：只认收盘（`close > 高点价` / `close < 低点价`），不加 buffer，影线不算；
   `break_time` 取折点确认根（含）起首次收盘越过该价的 K 线时间；状态扫描从
   `confirm_index` 起按时间顺序逐根收盘推进，只用 `<= as_of_index`。
4. **回溯上限**：用概览每周期 600 根 `bar_limit` 的全部 confirmed 折点，不另拉历史；
   不跨周期对齐 as-of，各周期按自身 `as_of_index` 计算。
5. **跨周期平铺**：不合并同价共振；`reference_price` 取 5m 行 as-of 收盘价，5m 失败时为 None，
   全部 `distance_*` 为 None。`distance_pct=(price-reference)/reference`，
   `distance_atr=(price-reference)/该周期 ATR`（有符号）；按 `abs(distance_pct)` 升序、缺失置后，
   再按价格、周期顺序稳定排序。
6. **版本**：新增响应字段后 `overview-v2`；`snapshot-v2` 不变，不改快照 hash / 证据链。
7. **纯函数**：`key_levels.py` 不 import FastAPI、不做 IO；`overview.py` 组装帧后调用聚合。

### 关键位测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 上方 HIGH→阻力、下方 LOW→支撑；alpha/ema 按现价侧归类；形成时间正确 |
| 突破翻转 | 收盘站上前高→潜在支撑且 break_time 首根突破；收盘跌破前低→潜在阻力 |
| 边界：影线 | 影线刺破但收盘未越→不翻转，break_time=None |
| 边界：确认时点 | `confirm_index > as_of` 折点不出现；未确认折点不出现；确认根当根计突破 |
| 生命周期失效 | 高点突破后收盘跌破→永久失效且之后再次站上不复活；低点镜像（同口径） |
| 排序/距离 | 以 5m as-of 为参考价；按 abs(distance_pct) 升序；5m 失败→reference=None、距离 None |
| 幂等/空值 | 重复调用一致；无折点/NaN alpha/ema/ATR 未就绪不伪造 |
| 未来污染 | 额外未来行不改变 `build_timeframe_overview.key_levels` 与聚合结果 |
| API/前端 | `/api/overview` 顶层含 key_levels/reference_price；模型测试覆盖 7 列与空表 |

## L4.5a RangeContext 设计

```python
class RangeShape(StrEnum): EXPANDING, CONTRACTING, BOX, MIXED, NONE
class RangeLocation(StrEnum): NA, INSIDE, UPPER_EDGE, LOWER_EDGE, BREAKOUT_UP, BREAKOUT_DOWN

@dataclass(frozen=True, slots=True)
class RangeSpec:
    version: str = "range-v1"
    lookback: int = 8
    boundary_tolerance_atr: float = 0.5
    breakout_buffer_atr: float = 0.25
    min_width_atr: float = 1.0
    shape_min_labels: int = 2

@dataclass(frozen=True, slots=True)
class RangeContext:
    shape: RangeShape
    location: RangeLocation
    high: float | None
    low: float | None
    width_atr: float | None
    upper_touches: int
    lower_touches: int
    label_sequence: tuple[PivotLabel, ...]

def range_context(facts, atr_at, close, spec) -> RangeContext: ...
```

1. **单一来源**：`SnapshotSpec.range_spec` 与 `SetupSpec.range_spec` 指向同一个
   `RangeSpec`；setups 不再维护第二套 range 参数。
2. **只描述不筛选**：snapshot 的 `width_atr` 对窄区间照样输出；S2/S3 才应用
   `min_width_atr`。
3. **趋势不算 range**：`state != range` 时 `StructureSnapshot.range = None`，
   避免把 `HH+HL` 的上升楔形硬说成 range。
4. **标签序列**：保留最近 `lookback` 个折点的标签（旧→新、含 NA、不补空），
   shape 只看最近 2 个同类标签。
5. **位置优先级**：breakout > upper/lower edge > inside；缺边界/ATR → `na`。
6. **触碰**：窗口内 high 折点距 `high <= tol` 计上沿触碰，low 折点距 `low <= tol`
   计下沿触碰；极值本身算一次。
7. **版本**：新增 range 字段使 snapshot hash 改变，`SnapshotSpec.version` 升为
   `snapshot-v2`；旧日志保留旧 hash，不做迁移。

### Range 测试清单

| 场景 | 用例 |
| --- | --- |
| expanding | HH + LL → expanding；HH + EQL / EQH + LL 边界 |
| contracting | LH + HL → contracting；LH + EQL / EQH + HL 边界 |
| box | EQH×2 + EQL×2 → box；只有 1 个 EQH → mixed |
| mixed | 一侧不足 2 个标签、单侧等值、其他组合 → mixed |
| location | inside / upper_edge / lower_edge / breakout_up / breakout_down 优先级 |
| touches | 极值计数、容差边界、上下沿独立计数 |
| width | `(high-low)/atr[as_of]`；ATR NaN/0 → None |
| sequence | 最近 N 个标签、顺序、不补空、未来折点不进入 |
| 趋势 | `state=uptrend/downtrend` → `range=None` |
| 空值 | 缺一侧、无折点、ATR 不可用 → `shape=none`/`location=na` |

## L4.5e 趋势速度设计（analysis-only）

只做图表结构量化：不产生交易信号、不写证据、不改 Tier。模块只依赖
`zigzag.PivotKind` / `ZigzagPivot` 与标准库，禁止 import `server/`、`evaluation/`。

```python
# analysis/trend_speed.py
class TrendShape(StrEnum): UPTREND, DOWNTREND, CONVERGING, EXPANDING, MIXED

@dataclass(frozen=True, slots=True)
class TrendSpeedSpec:
    version: str = "trend-speed-v1"
    max_lookback: int = 12
    min_pivots: int = 6
    min_points_per_side: int = 2
    flat_speed_pct: float = 0.001

@dataclass(frozen=True, slots=True)
class TrendSpeed: ...

def trend_speed(pivots, *, as_of_index=None, spec=...) -> TrendSpeed | None: ...
```

1. **因果口径**：只取 `confirmed=True` 且 `confirm_index <= as_of_index` 的折点；
   未确认与未来折点不进入统计。
2. **窗口选择**：从最近 `min_pivots` 个折点开始测量；`shape=mixed` 时向历史扩展一个折点重试，
   最多 `max_lookback` 个。优先回答“当前这一段是什么结构”，避免旧趋势污染。
3. **速度口径**：高点/低点分别对 `log(price)` 与 K 线下标做 OLS；
   `(exp(slope)-1)*100` 为 `%/根`，跨周期、跨品种可比。累计幅度用实际首末同类折点，
   不用拟合值，避免把回归外推当成已发生行情。
4. **结构分类**：只用高低点速度符号 + `flat_speed_pct` 走平阈值，不引入 R² 硬门槛；
   R² 仅作为拟合质量展示，避免又回到“多阈值一票否决”。
5. **通道宽度**：取两条拟合线之差；`width_change_pct` 与 `width_speed_pct` 在任一宽度非正时为 None。
6. **展示边界**：`/api/chart` 的 `trend_speed` 为 null 表示样本不足；前端
   `trendSpeedLayer.ts` 只画高点/低点两条虚线，右侧抽屉开合控制显隐，不写入指标系统。

### 趋势速度测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 下降/上升/收敛/扩散四类的高低点速度符号与累计幅度 |
| 公式 | 等比数列 doubling 速度 = `(2^(1/n)-1)*100`；R² = 1 |
| 窗口 | 旧上升 + 新下降时截取最近下降段；最多使用 12 个折点 |
| 因果 | 未确认折点、`confirm_index > as_of` 的折点不进入 |
| 边界 | 少于 6 个折点返回 None；价格 ≤ 0 返回 None；全平 → mixed |
| 宽度 | 收敛宽度变化为负、扩散为正；宽度非正时字段为 None |

## L4.5f 趋势线回踩/突破诊断（analysis-only + evaluation）

```python
# analysis/trendline.py
class TrendLineRole(StrEnum): SUPPORT, RESISTANCE
class TrendEventKind(StrEnum): RETEST, BREAK

@dataclass(frozen=True, slots=True)
class TrendLineSpec:
    version: str = "trendline-v1"
    min_anchor_bars: int = 5
    max_anchor_bars: int = 300
    max_line_age_bars: int = 120
    touch_atr: float = 0.25
    break_atr: float = 0.25
    min_slope_pct: float = 1e-9

def build_trendlines(pivots, *, spec) -> tuple[TrendLine, ...]: ...
def detect_trend_events(pivots, high, low, close, atr, *, spec) -> tuple[TrendEvent, ...]: ...
```

1. **因果**：只用已确认折点；`valid_from = second.confirm_index`，事件不得早于它。
2. **线选择**：只保留顺势线（支撑升、压力降）；同角色只保留最新一条；过期即失效。
3. **事件**：回踩要求前收在内侧、当前根触及且收回；突破要求前收在内侧、当前收盘越过
   0.25 ATR；突破优先，同类事件每线一次。
4. **研究层**：`evaluation/trendline_report.py` 只读缓存，事件根收盘入场、1 ATR 止损、
   2R/3R、200 根屏障、14bp 成本、5 个同方向随机对照；写 `TRENDLINE.md/.json`。
5. **预注册**：规则与门槛冻结在 `.memory/07-preregistration-trendline.md`；
   `spec_hash` 包含线参数、样本范围、成本、对照与门槛，任何改动都需新版本。

### 趋势线测试清单

| 场景 | 用例 |
| --- | --- |
| 构造 | 上升支撑/下降压力；反向线丢弃；锚点过近/过远丢弃 |
| 因果 | 第二锚点确认前不触发；未来折点不改变历史事件 |
| 回踩 | 支撑回踩做多、压力回踩做空；前收在外侧不触发 |
| 突破 | 收盘越过 0.25 ATR 才触发；缓冲不足不触发 |
| 替换 | 新同类折点确认后旧线不再触发 |
| 过期 | `valid_from + max_line_age_bars` 之后不触发 |
| 报告 | 2R/3R、成本/R、随机对照、breadth 与 PASS/FAIL/INSUFFICIENT 门槛 |

## L3.7 趋势 K 线聚合设计（展示事实）

```python
@dataclass(frozen=True, slots=True)
class TrendBar:
    index: int
    anchor_index: int
    end_index: int
    bar_count: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    is_complete: bool

def build_trend_bars(high, low, close, volume, is_breakout, *, settled_index) -> tuple[TrendBar, ...]: ...
def trend_bars_indicator(df, *, period=8, atr_multiple=1.0, settled_index=None) -> tuple[TrendBar, ...]: ...
```

1. **纯核心与包装器分离**：`build_trend_bars` 只吃数组；`trend_bars_indicator` 调用
   `alpha_trend_indicator`，不重复指标逻辑。测试全部手工构造数组，不跑 TA-Lib。
2. **翻转根归前一段**：段区间为 `(anchor, end]`；open = `close[anchor]`，
   close = `close[end]`，bar_count = `end - anchor`。
3. **只认已确认翻转**：只有 `settled_index` 及之前的 `is_breakout` 才切段；最后一根
   未收盘 K 线不能产生确认翻转。未完成段仍延伸到最新一根，`is_complete=False`。
4. **OHLC 合法**：high/low 取段内原始极值，再用 open/close 夹取。新段的 open 来自
   翻转根收盘价，可能落在段内 high/low 之外，夹取只纳入该价格点，不纳入翻转根整根范围。
5. **成交量守恒**：从首个 anchor 之后，`Σ segment.volume` 等于原始成交量之和；
   anchor 根本身的范围与量能不计入任何段。
6. **与 `TrendSegment` 相差一根**：`TrendSegment` 是 `[f_k, f_{k+1}-1]`，`TrendBar`
   是 `(f_{k-1}, f_k]`；两者不得互相替换，API 只暴露 `TrendBar`。
7. **展示边界**：`/api/trend-bars` 只做展示；不产生交易信号、不写证据、不改变 Tier。
   `has_gap` 用真实时间跨度反推应有根数，只做数据质量提示，不改变切分。

### 趋势 K 线测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 两段完成 + 一个未完成段；o/c/h/l/v 与手算一致 |
| 边界：翻转根归属 | 翻转根的 high/low 计入前一段，不计入新段 |
| 边界：open 夹取 | 锚点收盘价高于段内 high / 低于段内 low 时进入影线 |
| 边界：未确认翻转 | `settled_index` 之后的 `is_breakout` 不冻结段 |
| 边界：连续翻转 | 相邻翻转产生 1 根 bar 的段 |
| 空值 | 无翻转、全 warmup、空输入 → 空列表 |
| 异常 | 数组长度不一致、`settled_index` 越界 → `ValueError` |
| 量能守恒 | 段成交量之和 = 首个 anchor 之后的原始成交量之和 |
| 幂等 | 同一输入重复调用结果一致 |
| 包装器 | 三角波行情：OHLC 合法、至少一个完成段、末尾为未完成段 |
| API | 段首尾相接、duration/bar_count、缺口标记、参数 422、上游 502 |

## L4.5b SMC 结构标注设计（analysis-only）

只做图表事实标注：不产生交易信号、不计算收益、不写证据、不改 Tier。三个模块均只依赖
`zigzag.PivotKind` 与 `analysis/swings.py`，禁止 import `evaluation/` 或 `server/`。

```python
# analysis/structure_events.py
def detect_structure_events(swings, open, close, *, spec) -> tuple[StructureEvent, ...]: ...
def structure_events_visible_at(events, as_of_index) -> tuple[StructureEvent, ...]: ...

# analysis/dealing_range.py
def dealing_range(swings, *, as_of_index, close, atr_at, spec) -> DealingRange | None: ...

# analysis/liquidity.py
def build_liquidity_pools(swings, high, low, atr, *, as_of_index, spec) -> tuple[LiquidityPool, ...]: ...
def untapped_pools(pools) -> tuple[LiquidityPool, ...]: ...
```

1. **因果口径**：结构事件在第 `i` 根只吸收 `confirm_index < i` 的 Swing；dealing range 只取
   `confirm_index <= as_of_index` 的高低点；流动性池先截断到 `as_of_index` 再计算刺破。
   三者都禁止读取未来 K 线。
2. **陈旧 level**：摆动点在 `confirm_index` 当根若已被收盘穿越（高点 `close > price`，低点镜像），
   直接丢弃；收盘等于 level 不算陈旧。这样避免“确认时价格已在 level 之外”产生假 BOS。
   被破一侧所有低于/高于收盘的未消费 level 一并消费。收盘突破 + 因果确认下，同一根同时突破
   上下两个有效 level 不可能发生；代码保留防脏数据的双向分支，但不作为有效场景。
3. **BOS/CHoCH**：`NEUTRAL` 首次破 = BOS；顺势破 = BOS，逆势破 = CHoCH。使用独立
   `TrendBias`，不复用 `PivotLabel` 或 snapshot 的 `StructureState`。
4. **溢价/折价**：`zone` 边界含端点；`premium_low` / `discount_high` 由
   `equilibrium_band` 决定；`width_atr` 在 ATR 无效时为 None。
5. **等高等低聚类**：同类 Swing 按 `(price, index)` 排序，以簇内首个成员价格为锚，
   价格差 `<= equal_tolerance_atr × ATR[anchor.confirm_index]`；代表价取极值
   （高点 max、低点 min），簇的 `confirm_index` 取成员最大，`swept_index` 从
   `confirm_index + 1` 起扫描。已入簇成员不再输出单点池。
6. **展示边界**：事实层返回全部池；`/api/chart` 只保留距 as-of 收盘最近的 30 个未扫池，
   避免图层过密。前端 `smcLayer.ts` 用单个 `ISeriesPrimitive` 分两个 pane view
   （底部色带、顶部线与文字）；`barSpacing < 4` 时只画线不画文字。
7. **开关**：SMC 作为 `IndicatorKind="overlay"` 注册进现有指标系统；移除/添加/隐藏
   复用 `activeIndicators`，不新增独立状态机。

### SMC 标注测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 首次突破 → BOS；趋势中顺势突破 → BOS；逆势突破 → CHoCH |
| 状态机 | CHoCH 后反向突破 → BOS；trend_before/trend_after 正确 |
| 同柱双破 | 实体方向优先；十字星按穿透幅度；完全相等不产生事件 |
| 因果 | `confirm_index == break_index` 的 Swing 不使用；追加未来 K 线不改变历史事件 |
| as-of | `structure_events_visible_at` 截断；dealing range 忽略 as-of 后确认的点；流动性池隐藏未来刺破 |
| 边界 | 空 Swing、单边区间、`high <= low`、ATR NaN/0 |
| 聚类 | 容差边界含端点；刚超出不聚类；成员不再单点输出；簇刺破从 confirm 后开始 |
| 服务端 | index→time 映射、`smc` 不改变 pivots/patterns、单边区间返回 None |

## L4.5b / L4.5c Setup 与证据设计

```python
# analysis/setups.py（纯函数）
def detect_setups(
    bars: DataFrame,
    pivots: Sequence[ZigzagPivot],
    atr: ArrayLike,
    ema: ArrayLike,
    *,
    as_of_index: int,
    spec: SetupSpec = DEFAULT_SETUP_SPEC,
) -> list[SetupTrigger]: ...

# research/episodes.py
def build_episode(
    df, *, pivot, confirm_index, boundary, direction,
    atr, symbol, interval, config=..., ema=None,
) -> Episode: ...

# research/setup_samples.py（纯函数）
def build_setup_dataset(
    df, pivots, atr, ema, symbol, interval,
    config=..., setup_spec=...,
) -> SetupDataset: ...
```

1. **触发与收益分离**：`detect_setups` 只给 `SetupTrigger`；`build_setup_dataset` 才调用
   `build_episode` 计算三重屏障。setup 规则不得读取 `Episode.r_net`。
2. **一个折点一个锚**：`trigger_index = pivot.confirm_index`，所有 context 只用该下标
   及之前的数据；`SetupSample` 的 `episode.confirm_index` 必须等于它。
3. **方向显式**：`build_episode` 接收 `direction`，不再从 `pivot.kind` 隐式推导；
   `build_episodes` 保持旧行为（`-pivot.kind`），并复用同一实现。
4. **基线可追溯**：`SetupDataset.baselines[(pivot_kind, direction)]` 保存全部已判定
   episode；报告层不得另造基线。
5. **统计只吃 r_net**：`setup_report` 调 `stats.compare`，并用 `label_sign` 单独报
   `direction_hit`；成本已含在 `r_net`。
6. **预注册**：`SetupSpec.version` 与 `SetupId` 是证据主键；改参数必须升版本，
   旧证据不得复用。
7. **无副作用**：报告只读 `.data/*.parquet`，写 `evidence/setup_evidence.json`；
   不写数据库、不触网、不改 API。

### P2 测试清单

| 场景 | 用例 |
| --- | --- |
| S1 | 上升趋势 + LOW 折点 + EMA 上方 → 做多；镜像做空；趋势不符不触发 |
| S2 | 区间 + 边界附近 + 收盘在区间内 + 最新折点未破前低/前高 → 反转方向；区间外或 `LL/HH` 不触发 |
| S3 | 区间 + 收盘突破上/下轨 → 顺突破方向；区间内不触发 |
| 互斥 | 同一折点 S2 与 S3 不同时触发；S1 与 S2/S3 不同时触发 |
| 时点 | `trigger_index == confirm_index`；未来折点/未来 ATR 不影响触发 |
| 空值 | ATR/EMA 为 NaN、折点不足、区间过窄 → 不触发 |
| 样本 | 一个 `(setup_id, symbol, interval, trigger_index)` 只一行；未判定 episode 排除 |
| 基线 | 同 pivot_kind + direction；不包含 setup 过滤；成本/屏障一致 |
| 统计 | 已知小样本的 mean/lift/p 与手算一致；FDR 校正单调 |
| Tier | A/B/C/REJECTED/INSUFFICIENT 边界；REJECTED 进 kill list |
| 报告 | 同一输入重复生成 JSON 完全一致；空数据不崩溃 |
| 因果 | setup 触发在 `confirm_index` 处与未来污染无关 |

## 逐笔复盘设计（L4.5c）

```python
# evaluation/trade_review.py
@dataclass(frozen=True, slots=True)
class ReviewFrame:            # 已算好指标的行情，数组与 bars 等长
    interval: str
    bars: DataFrame
    pivots: tuple[ZigzagPivot, ...]
    atr: NDArray[np.float64]
    ema: NDArray[np.float64]

def prepare_frame(bars, interval) -> ReviewFrame: ...
def review_sample(record, entry, *, lower=None, higher=None, spec=...) -> SampleReview: ...
def follow_through(frame, *, start_index, end_index, ...) -> FollowThrough: ...
def render_markdown(reviews, *, hypothesis_id, generated_at, source) -> str: ...
def payload_to_dict(reviews, ...) -> dict[str, object]: ...
def write_reports(directory, hypothesis_id, markdown, payload) -> tuple[Path, Path]: ...
```

1. **样本只做锚点**：`trigger_time` 定位入场根，`direction / entry / stop / target` 只用于
   核对；结构、区间、折点、ATR、EMA 全部由行情重算。禁止把 `SampleRecord` 的
   `range_high / width_atr / state` 当作事实直接渲染。
2. **纯函数核心**：`follow_through`、规则核对与原因归类只吃值对象，测试用合成 80 根
   K 线与手写折点即可覆盖，不读盘、不跑 TA-Lib。
3. **时点统一**：入场视图用 `trigger_index`；低周期 as-of = 入场根收盘前最后一根；
   高周期 as-of = 入场前最后一根已收盘高周期 K 线。未来折点只进入“前后折点”表，
   并标 `known_at_entry`。
4. **归因可复核**：每条 `Reason` 必须带可打印的数值证据；原因码固定，阈值集中在模块
   顶部。复盘只描述，不写证据、不改 Tier、不增加 M。
5. **稳定输出**：`render_markdown` / `payload_to_dict` 不含运行时长与随机量；`write_reports`
   整体覆写 `{hypothesis}.md/.json`，重跑幂等。
6. **失败显式**：`trigger_time` 不在行情中抛 `LookupError`，ATR 非正抛 `ValueError`；
   低/高周期缓存缺失时降级为 `None`，不静默跳过整个样本。

### 复盘测试清单

| 场景 | 用例 |
| --- | --- |
| 结构重算 | `prepare_frame` 输出等长 ATR/EMA、不修改入参；缺列报错 |
| 时点 | `index_at_time` 精确命中；不存在抛 `LookupError` |
| 触及顺序 | 同一根双触发按止损；收回区间/目标/止损的相对根数正确 |
| 规则 | 盈利样本九项全过；入场价漂移只让 `entry_is_close` 失败 |
| 亏损归因 | 影线止损、先收回区间、无跟随、段末有利但被止损、低周期同样被影线触发 |
| 盈利归因 | 快速目标、低周期同向、未收回区间；追突破与高周期逆向进入结构观察 |
| 汇总 | 盈亏计数、均值 R、影线止损 / 收回区间 / 段末不利计数 |
| 输出 | Markdown 逐字节稳定；JSON 可回读；重跑覆写幂等 |

### 出场对照设计

```python
# evaluation/exit_variants.py
@dataclass(frozen=True, slots=True)
class ExitVariant:
    code: str
    stop_mode: StopMode = StopMode.FIXED
    stop_atr: float = 1.0
    target_atr: float = 2.0
    partial: float = 0.0
    trail_atr: float | None = None
    close_invalidation: bool = False
    max_risk_atr: float | None = None

def simulate(sample, variant, *, max_bars=72, config=...) -> VariantTrade: ...
def run_study(samples, variants=..., *, max_bars=72) -> ExitStudy: ...
```

1. **同一入场**：`entry / atr / range_high / range_low` 在变体之间共用，只替换止损价、
   目标价与退出逻辑；禁止每个变体重新选入场。
2. **扫描顺序固定**：先判止损，再判目标，再判收盘收回，最后更新跟踪止损；
   同根同时触及止损与目标按止损。
3. **跟踪无未来**：跟踪价只用当前根收盘前的高/低更新，下一根才生效；
   跟踪价不得超过当前收盘（多头）或低于当前收盘（空头）。
4. **风险上限**：结构止损风险超过 `max_risk_atr` 时返回 `traded=False`，
   报告同时显示交易数与跳过数；不能把跳过样本当 0R 混入均值。
5. **成本一致**：`r_net = r_gross - entry*(2*fee+2*slippage)/atr`，与 Episode 同口径；
   部分止盈仍按一次完整往返近似。
6. **不是证据**：不写 `evidence/`、不追加台账、不改 Tier；如需验证必须注册新 spec。

### 出场对照测试清单

| 场景 | 用例 |
| --- | --- |
| 基线 | 固定 1/2 在合成行情上得到 +2R 减成本 |
| 宽止损 | 1 ATR 被扫、1.5 ATR 存活的同一根行情 |
| 同根冲突 | 同一根既到目标又到止损 → 按止损 |
| 收回退出 | 收回退出在止损前发生，且 R 优于基线 |
| 结构上限 | 追突破风险 2.75 ATR 被 1.5 上限跳过 |
| 部分跟踪 | 2 ATR 平一半、余仓跟踪，R > 2 |
| 汇总/输出 | 均值、胜率、交易/跳过计数；Markdown 稳定 |

### 形态共振设计

```python
# evaluation/pattern_confluence.py
@dataclass(frozen=True, slots=True)
class ConfluenceSpec:
    version: str = "s3-confluence-v1"
    max_age_bars: int = 0
    min_score: float = 0.5
    kinds: frozenset[PatternKind] | None = None

def find_confluence(record, patterns, *, trigger_index, spec=...) -> tuple[PatternMatch, ...]: ...
def build_samples(records, frames, *, spec=...) -> tuple[ConfluenceSample, ...]: ...
```

1. **同向**：多头 S3 只接受 `PatternDirection.BULLISH`，空头只接受 `BEARISH`；
   `NEUTRAL` 形态不算共振。
2. **时点**：形态必须 `confirmed`，`confirmed_at_index <= trigger_index`，
   年龄 `<= max_age_bars`，且 `end_index <= trigger_index`；未来确认的形态不可见。
3. **样本单位**：一个 S3 样本最多一行；多个形态同时命中时保留全部用于归因，
   但计数只算一次，`kind_counts` 取分数最高的形态。
4. **不与证据混用**：共振子集与全部 S3 是嵌套关系，`lift` 不能当独立样本显著性；
   n < 30 固定 `INSUFFICIENT`，不写 `evidence/`、不追加台账。
5. **缓存**：形态检测按 `symbol × interval` 一次，`settled_index = len(bars) - 2`。

### 形态共振测试清单

| 场景 | 用例 |
| --- | --- |
| 方向 | 多头只收 bullish，空头只收 bearish；neutral/反向排除 |
| 时点 | 未来确认、未来 end_index 排除；`max_age_bars` 边界 |
| 分数/种类 | 低于 min_score 排除；kinds 白名单生效 |
| 汇总 | matched/opportunities、均值、lift、形态分布、n<30 标 INSUFFICIENT |
| 输出 | Markdown 稳定；JSON 可回读；重跑覆写幂等 |

### MTF 回抽设计

- 入场 A/B：15m CHoCH（HL 后收盘突破前一个 LH）；B 额外要求风险 ≥0.75×1h ATR。
- 入场 D/E：15m HL 回抽（低点触及 HL，收盘站回 HL）；E 同样加风险下限。
- 出场：固定 2R/3R，或 15m 结构退出（先出 LH，再收盘跌破最后一个 HL）。
- 所有 R 以入场风险距离归一，成本按往返费率/风险距离换算；必须同时报告 `risk_atr`。
- 诊断只比较同一批 H3 机会下的入场/出场，不写证据、不追加台账。

### 结构基率设计

- 所有结构统一：止损 1 ATR、目标 2R/3R、horizon 72 根、同根先止损。
- 样本来自 `evidence/samples`；ATR 优先取 `extras.atr_at_entry`，H3 由 `entry-stop` / 1.5 还原。
- 聚合必须给 `n`（去重样本数）、2R/3R 命中率、超额、train/holdout；不能把 2R 与 3R 行
  重复计数成 n。
- 超额 = 命中率 − `(1 + 平均成本/R) / (1 + RR)`；≤0 直接淘汰。
- 只诊断，不写证据、不追加台账。

### 趋势突破回抽设计

- 4h 趋势掩码（EMA200 方向）对齐到 1h；只做已收盘 HTF。
- 1h 整理 = 前 20 根 high/low 宽度 1.5–6 ATR；突破 = 收盘越界 0.25 ATR 且上一根未越界。
- 回抽 = 20 根内触及突破位 0.5 ATR 且收盘守住；止损 = 回抽极值/突破位外侧 0.25 ATR。
- 一个突破只取一次回抽；未回抽跳到窗口末尾，避免同一水平重复计数。
- 同时评估固定 1 ATR 与结构止损 × 2R/3R；必须报告毛均值、净均值、cost/R、fill rate。

### 突破过滤器设计

- 只读 `trend_breakout_retest.scan_symbol` 的事件；每个事件模拟一次结构止损 3R。
- 维度与分箱预声明，禁止根据结果追加切点；二维只跑三组。
- PASS 条件固定：n≥100、train/hold 各≥30、两边均值>0、超额>0。
- 报告必须标注选择偏差；PASS 只是下一轮验证的候选，不是证据。

### 结构出场对照设计

- 只读 `trend_breakout_retest.scan_timeframes` 的事件；入场固定为回抽收盘，另有突破收盘对照。
- 目标必须满足 `pivot.confirm_index <= entry_index`，不得引用入场后才发现的结构。
- 突破入场的止损只用突破根已知信息（突破根 low / 区间边界 ± 0.25 ATR），
  不能借用后续回抽低点。
- MFE 捕获 = `max(r_gross, 0) / mfe_r`；亏损单记 0，避免负捕获率污染均值。

### FVG 限价入场设计

- 缺口识别：`low[i] > high[i-2]`（空头镜像）；上沿/50%/远边对应三种限价。
- 成交判定：`max_wait` 根内触及即按限价成交；触及后不再关心是否继续下探。
- **成交根只判止损、不判目标**：OHLC 没有子根顺序，若允许同根止盈，
  会系统性高估“买在最低点、卖在最高点”，实测可凭空造出 +0.3R。
- 成本按 `CostModel` 折算：taker 双边 = 2×(0.05%+0.02%)；maker = 0.02% 入场
  + taker 出场。同一模式两档毛值必须相同，净差必须等于成本差（可用作自检）。
- 必须给“同事件基准”：在 FVG 成交的样本上重跑市价突破，避免用全样本均值冒充对照。

## 流动性扫单设计（L4.5b）

```python
# analysis/swings.py
from ..zigzag import PivotKind  # LOW=-1 / HIGH=1，不新增重复枚举

@dataclass(frozen=True, slots=True)
class SwingSpec:
    version: str = "smc-v1"
    left_bars: int = 2
    right_bars: int = 2
    min_amplitude_atr: float = 0.5

def detect_swings(df, atr, *, spec=DEFAULT_SWING_SPEC) -> tuple[Swing, ...]: ...
def swings_visible_at(swings, as_of_index: int) -> tuple[Swing, ...]: ...

# analysis/liquidity_sweep.py
class TargetRule(StrEnum): POOL = "pool"; FIXED_2R = "fixed_2r"; FIXED_3R = "fixed_3r"

@dataclass(frozen=True, slots=True)
class LiquiditySweepSpec: ...   # 见 .memory/04-evaluation.md 第二十五节

def detect_sweep_events(df, atr, *, symbol, interval, spec)
    -> tuple[tuple[SweepEvent, ...], ExclusionCounts]: ...
def simulate_sweep_trade(df, setup, *, spec) -> SweepOutcome: ...
```

1. **分形判定两侧严格**：`high[i] > high[i±j]`（j=1..2）。等高点在 `smc-v1` 不成点，
   这是已知限制，不在实现里偷偷放宽。
2. **可知时刻**：`confirm_index = index + right_bars`；`run` 循环里任何"当时可见"的
   判断都用它，不用 `index`。
3. **首次刺破预计算**：每个摆动点先算 `first_pierce_index`，扫描时只作 `<= t` 比较；
   禁止在循环里维护全局"已扫破"标记——那会让靠前的对照看到靠后的扫破。
4. **一摆动点一事件**：首次刺破即消费，`close > level` 才算扫单，否则计 `close_through`。
5. **目标池无前视**：目标摆动点必须 `confirm_index < trigger_index`，且
   `max(high[confirm+1..trigger]) < target`；对照在更早的 `c` 上重新选池，不复用 `t0` 的池。
6. **对照同几何**：`low[c] >= swing_price` 且 `low[c] <= swing_price + 0.5×ATR[c]`、
   `close[c] > swing_price`，止损/目标公式与 sweep 完全一致；`pair_id` 关联。
7. **成交模拟**：`trigger+1` 起逐根；同根双触按止损；按屏障价成交；超时按收盘；
   数据结束未判定 → `OPEN`，不进统计。R 以 `entry - stop` 的真实距离归一。
8. **排除计数即分母**：所有被风险/盈亏比/无池/歧义过滤的事件都要计数并进证据 `extras`。

### 扫单测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 多头/空头扫单几何；止损在扫针外；`risk_atr` 与手算一致 |
| 边界：右侧不足 | 末尾 `right_bars` 根内不产出摆动点 |
| 边界：首次刺破 | 第二次刺破同一水平的 K 线不再触发 |
| 边界：同根双向 | 同根首次刺破多空两个池 → 两个都丢弃并计 `ambiguous` |
| 因果 | 追加未来 K 线后，靠前事件的入场/止损/目标完全不变 |
| 因果：目标池 | 目标摆动点确认于触发根之后（或已被突破）→ 无池，不产生事件 |
| 隔离 | 不同 symbol / interval 的事件不混用 `pair_id` |
| 优先级 | `mean <= 0` 先于 `lift`；`median_risk_atr < 1` 降级 INSUFFICIENT |
| 幂等 | 同一输入重复检测/重复写证据，事件与台账不重复 |
| 空值 | 空行情、零 ATR、无摆动点 → 空事件 + 全零计数 |
| 成交 | 同根双触按止损；TIMEOUT 按收盘；OPEN 不进统计 |

## L4.5b LTH 尺度检验设计（analysis-only）

```python
# analysis/price_zigzag.py
@dataclass(frozen=True, slots=True)
class PriceZigzagSpec:
    version: str = "smc-lth-v1"
    k: float = 3.5

def detect_price_zigzag(high, low, close, atr, *, spec) -> tuple[Swing, ...]: ...
```

1. **价格-only**：只用 high/low/close/ATR，不引入 AlphaTrend/MFI，避免与另一个趋势模型混淆；这是与 `core/zigzag.py` 的关键边界。
2. **确认口径**：从运行极值回撤 `k × ATR[extreme_index]` 且以 close 确认；`confirm_index` 是触发根，不是极值根。
3. **同根双触发**：仅初始无方向阶段可能同时满足；高点优先，之后每根最多一个触发。
4. **折点价格**：极值根的 `high` / `low`，不取 close。
5. **幅度字段**：首个折点取极值之前的反侧运行极值，后续取前一个折点；该字段不参与 SMC 判定。
6. **注入**：`detect_sweep_events(..., swings=...)` 默认 `None` 保持 SMC1 的 2+2 口径；LTH 报告显式传入价格 ZigZag，不改变 SMC1 默认行为。
7. **报告**：`evaluation/smc_lth_report.py` 只输出 `fixed_2r`，复用 `rule_stats` / `barriers` / `samples`；Tier 在共享判定器之上收紧 `ci_low > 0` 与 `positive_symbols >= 5/8`。
8. **测试**：阈值边界、极值价格、交替性、未来不变性、同根优先级、同几何对照、`spec_hash`。

## 订单块回踩设计（L4.5b）

```python
# analysis/order_block.py
class OrderBlockSide(StrEnum): BULLISH = "bullish"; BEARISH = "bearish"

@dataclass(frozen=True, slots=True)
class OrderBlockSpec:
    version: str = "smc-ob-v1"
    swing: SwingSpec = DEFAULT_SWING_SPEC
    min_leg_atr: float = 1.0
    stop_buffer_atr: float = 0.25
    max_retest_bars: int = 60
    min_risk_atr: float = 0.1
    max_risk_atr: float = 5.0
    min_rr: float = 1.5
    max_hold_bars: int = 200
    target_rule: TargetRule = TargetRule.POOL
    fee: float = 0.0005
    slippage: float = 0.0002

def detect_order_block_events(df, atr, *, symbol, interval, spec)
    -> tuple[tuple[OrderBlockEvent, ...], OrderBlockExclusions]: ...
```

1. **腿**：已确认摆动低点 `L` → 之前最近一个已确认摆动高点 `P`（`confirm_index(P) <= L.index`）；
   `(P.price - L.price) / ATR[L.confirm_index] >= min_leg_atr`。
2. **结构突破**：`t_break` = `L.confirm_index` 之后第一根 `close > P.price` 的 K 线；没有则跳过。
3. **订单块**：`[L.index, t_break)` 内最后一根阴线（空头镜像为阳线）；取 `[low, high]` 为区间。
4. **回踩**：`t_break` 之后 `max_retest_bars` 内，第一根 `low <= zone_high` 且 `close >= zone_low`
   的 K 线为入场；入场前任何一根 `close < zone_low` 即作废（`invalidated`）。
5. **止损**：`zone_low - 0.25 ATR`（空头镜像）；**目标**：未突破的对侧摆动点或固定 2R。
6. **一区一事件**：`pair_id = {symbol}:{interval}:{ob_index}:{side}`，重复直接丢弃。
7. **对照**：同一腿 `[L.index, t_break)` 内最后一根**同色** K 线的区间，其余规则完全相同；
   没有同色 K 线则不配对。问的是"最后一根反向 K 线"本身是否比"任意最近 K 线区间"更有信息。
8. 屏障模拟统一走 `analysis/barriers.py`，不重复实现。

### 订单块测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 多头/空头腿、订单块取最后一根反向 K 线、区间与止损几何 |
| 边界 | 腿内无反向 K 线 → 不产生；回踩超过 `max_retest_bars` → `expired` |
| 边界 | 回踩前收盘跌破区间 → `invalidated`，之后不再触发 |
| 因果 | 追加未来 K 线，靠前事件的区间/入场/止损不变 |
| 隔离 | 同 `ob_index` 的多空事件不混用 `pair_id` |
| 对照 | 同腿最后一根同色 K 线、公式一致、`pair_id` 相同 |
| 成交 | 同根双触按止损、TIMEOUT 按收盘、OPEN 不进统计 |
| 空值 | 空行情、无摆动点、零 ATR → 空事件 + 全零计数 |
| 幂等 | 同一输入重复检测结果一致 |

## L4.5b 缠论结构设计（analysis-only）

```python
# analysis/chanlun/pipeline.py
def chanlun_analysis(df, *, period=8, atr_multiple=1.0) -> ChanlunResult: ...
def chanlun_from_zigzag(zigzag: ZigzagResult, df, *, version="chanlun-v1") -> ChanlunResult: ...

# analysis/chanlun/bi.py
def build_bis(pivots: Sequence[ZigzagPivot]) -> tuple[Bi, ...]: ...

# analysis/chanlun/segment.py
def build_segments(bis: Sequence[Bi]) -> tuple[Segment, ...]: ...

# analysis/chanlun/zhongshu.py
def build_zhongshus(segments: Sequence[Segment]) -> tuple[Zhongshu, ...]: ...
def build_trends(zhongshus: Sequence[Zhongshu]) -> tuple[TrendSpan, ...]: ...

# analysis/chanlun/signals.py
def build_divergences(segments, zhongshus, macd_hist) -> tuple[Divergence, ...]: ...
def build_signals(bis, segments, zhongshus, divergences) -> tuple[ChanlunSignal, ...]: ...
```

1. **纯函数与分层**：`bi → segment → zhongshu → signals` 单向依赖；每层只接收上一层对象与
   必要数组，不 import server、不读文件、不写日志。
2. **确认口径**：`Bi.confirmed` 取终点折点 `confirmed`；`known_index` 取
   `ZigzagPivot.confirm_index`。末笔 provisional，只用于展示，不进入线段。
3. **线段状态机**：把特征序列当 K 线做顺序非包含合并；向上线段只找顶分型，向下只找底分型；
   第一/第二种情况按 067 处理；候选终点必须通过“下三笔构成有重叠线段”的破坏校验。
   候选终点还要通过极值守卫：反向段（含候选确认范围）在确认前创出新低/新高时，终点延伸到
   最后一个极值；合并特征元素的极值不在 `first_bi` 时，终点取元素内实际极值笔的前一笔；
   `known_index` 取当前候选确认与反向段候选确认的较晚者。
4. **中枢泛化**：`build_zhongshus` 只依赖“带方向与价格区间的段对象”，默认传线段；
   后续可用笔序列复用，不复制算法。中枢关系按 `[ZD, ZG]` 区间非重叠判定：
   后 `ZD > 前 ZG` 为 up，后 `ZG < 前 ZD` 为 down，其余 expansion。
5. **背驰算术**：MACD 由 `indicators.macd` 唯一提供，沿用既有 `alpha_flip_context`
   warmup 口径（fast/slow 分别 `sma_seeded_ema`，signal 在 line 首个有效值后重新播种）；
   稳定区与 TA-Lib 一致。趋势背驰的 A/C 取中枢前后顺趋势方向的最近/第一条线段，
   避免把反向连接段当趋势腿。面积只对 confirmed 线段区间求和，区间内出现 NaN
   直接跳过；不引入黄白线回拉阈值。
6. **信号因果**：1 买/1 卖来自趋势背驰；2 买/2 卖只认第一次笔回调；3 买/3 卖以中枢后
   第一段顺突破方向线段为离开段，只认第一次线段回试；未确认对象不出信号。
7. **不重绘**：扩展未来 K 线时，已确认笔/线段/中枢 ZG-ZD/信号逐项不变；中枢只允许
   end 变长与 GG/DD 更新，`known_index` 保持第 3 条成员线段的首次可知时点。
8. **展示与策略隔离**：本包只服务 `/api/studies` 与图表；不注册策略、不写 evidence。
9. **实验原型隔离**：`fractal_segments.py` 只做全局特征序列分型连接对比，不接入 API、
   策略或前端，也不得替代 `build_segments` 的正式口径。

### 缠论结构测试清单

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 三笔成段；三线段成中枢；趋势背驰；1/2/3 类买卖点 |
| 边界 | 恰好三笔重叠/不重叠；分型第一/第二种情况；中枢 ZG=ZD；high≤low 异常腿 → ValueError；空输入 |
| 因果 | 扩展未来 K 线后 confirmed 对象不变；未确认笔不进入线段；确认前新低/新高使候选终点失效并延伸 |
| 优先级 | 候选线段终点必须通过下三笔破坏校验；公开路径下由分型与前三笔重叠条件保证，保留防御性检查 |
| 极值 | 失败反弹后继续新低/新高，线段延伸到最后一个极值；合并特征元素的终点取元素内实际极值笔；`known_index` 可推迟到反向段确认 |
| 隔离 | 不同 period/atr_multiple 的实例互不影响；不同 symbol/interval 不共用结果 |
| 幂等 | 同一输入重复计算，结果与信号不重复 |
| 空值 | 无折点/无 confirmed 笔/无中枢 → 空元组，不抛异常 |
| MACD | 固定序列的冻结已知值逐位一致；末 200 根与 TA-Lib 相对误差 ≤1e-9；warmup 段不比较 |

## P3-paper / P4 设计

```python
# analysis/trade_card.py
class TradeMode(StrEnum): PAPER = "paper"; LIVE = "live"

@dataclass(frozen=True, slots=True)
class TradeIntent: ...

@dataclass(frozen=True, slots=True)
class TradeCard: ...

def build_trade_card(intent, *, evidence_tier, mode, created_at=None) -> TradeCard: ...
class PaperTradeLog: ...

# analysis/paper_monitor.py
def monitor_trade(card, bars, *, timeout_bars=None, fee=..., slippage=...) -> PaperTradeResult: ...
```

1. **live 硬门禁**：`mode=LIVE` 且 `evidence_tier` 不是 `A/B` 直接 `ValueError`；
   `PAPER` 始终允许，但卡上必须写 `warning="paper only / unvalidated"`。
2. **价格方向校验**：做多 `stop < entry < target`，做空镜像；`risk > 0`。
3. **卡身份稳定**：`card_id` 由 hypothesis/intent/mode/evidence 的规范化 JSON 取
   SHA-256 前 16 位；重复构建同一卡不变。
4. **P4 只读后续 K 线**：从 `entry_time` 之后开始；同一根双触发按 stop；超时按最后
   收盘；成本按全仓位计一次。
5. **案例隔离**：`cases.py` 的 ETH 参数只用于 fixture 与 CLI demo，不进入
   `evaluation/setup_*` 统计；它的 evidence_tier 固定为 `INSUFFICIENT`。
6. **不接 live API**：P3-paper 先走 CLI/库；`/api/overview` 只展示事实，直到
   有 Tier A/B 的 setup。

### P3/P4 测试清单

| 场景 | 用例 |
| --- | --- |
| H1 | 注册状态 INSUFFICIENT、版本、case 引用稳定 |
| 交易卡 | paper 卡字段、risk/reward/r_multiple、card_id 稳定 |
| live 门禁 | tier C/INSUFFICIENT 拒绝；tier A/B 放行 |
| 方向/价格 | 多空镜像、stop/target 反侧、risk<=0 → ValueError |
| JSONL | paper 卡 append/read 往返、坏行报错 |
| monitor | target/stop/timeout/open 四分支；同根双触发按 stop |
| monitor 成本 | `r_net <= r_gross`；MFE/MAE 与手算一致 |
| 时点 | 只使用 entry_time 之后的 K 线；无后续数据返回 open |
| 案例 | ETH entry 2310/stop 2278/target 2775 生成 paper 卡，不生成 live |

## 策略回测层设计（L4.7）

策略 = 注册表里的一个对象，信号向量化，撮合只有一份实现。

1. **信号契约是布尔数组，不是 `on_bar` 回调**。`signals(frame, params) -> SignalFrame`
   返回四个等长布尔数组（`entry_long/entry_short/exit_long/exit_short`），与指标层同构：
   纯函数、可用合成 K 线测试、天然无前视。持仓状态机只在 `engine.run_backtest` 出现一次，
   新增策略不复制撮合逻辑。
2. **逐笔波动**：`mfe / mae` 取 `entry_index..exit_index` 内的最高/最低价相对入场价的比例，
   多空镜像；这是回测面板「有利/不利波动」列的数据来源，不参与收益计算。
2b. **屏障与到期**：`Barriers(stop, target, deadline)` 按入场根给出；引擎从入场根之后逐根判定，
   同一根内的离场优先级固定为 **止损（含移动/结构止损）> 金字塔组合止损 `max_loss_net` >
   逻辑离场 `exit_*` > 到期 > 止盈 > 金字塔组合止盈 `target_net`**。止损先于一切是风控要求；
   逻辑离场先于止盈与到期，因为「行情不再支持持仓」比价格目标/时间屏障更早失效；
   到期先于止盈，即到期根即使盘中触及止盈也按收盘超时。`deadline=-1` 表示无期限；
   到期根超出帧尾时按 `frame_end` 处理（`drop` / `mark_open`）。
2c. **持仓模型**：`PositionPolicy.SINGLE` 为翻转单仓（现行为），`INDEPENDENT` 允许并发重叠，
   每笔独立持有自己的屏障与到期。研究类假设用 `INDEPENDENT`；翻转类策略用 `SINGLE`。
2d. **双口径记账**：百分比口径 `net = direction*(exit/entry-1) - 2*(fee+slippage)` 保留给图表面板；
   R 口径 `risk = direction*(entry-stop)`、`r_net = r_gross - round_trip*entry/risk` 用于证据与台账。
   无止损时 `r_* = None`，禁止补 0。
2e. **限价成交（`LimitFills`）**：策略声明「首触根 + 限价」，引擎校验并记账，不维护挂单簿。
   - 成交事件在信号出场之后、市价入场之前处理；`limits is None` 时整段跳过，老策略逐位不变。
   - 成交根必须空仓；`low[i] <= long_price[i]`（多）/ `high[i] >= short_price[i]`（空），
     否则 `ValueError`（策略 bug，不做静默跳过）。
   - 成交价 = 限价，不读 `open`、不模拟跳空改善；同根不得同时有 `entry_*` / `exit_*`。
   - 引擎跳过入场根本身的屏障，成交根不判止盈；止盈从下一根起算。
   - 同一根同时 long/short 成交或价格非有限 → `SignalFrame.__post_init__` 直接拒绝。
2f. **最大并发（`SignalFrame.max_concurrent` / `max_per_direction`）**：0=不限，
   仅 `INDEPENDENT` 生效；`max_concurrent` 限制总持仓笔数，`max_per_direction` 限制
   同方向（多/空分别计数）同时持仓笔数，两者可同时设置，任一达上限的入场直接丢弃。
   引擎先处理屏障/出场再处理入场，当根释放的名额可被同一根收盘的新信号使用；
   `INDEPENDENT` 允许多空同时在场。`PyramidPlan` 自带 `max_layers`（`concurrent`
   口径），与二者互斥。
2g. **路径指标（`strategy/path.py`）**：纯函数只吃 OHLC 数组、入场/出场下标、方向、
   初始风险与出场类型，返回单笔 `PathMetrics`。`mfe/mae` 保留行情偏移（含入场根），
   `mfe_r/mae_r` 为持仓偏移（排除入场根、止损/止盈触发侧截断到出场价），无止损时 R 为空。
   路径统计只要求入场与出场：聚合时全部成交有止损用 R，否则统一退回入场价百分比
   （`path_unit`），不得在同一张图里混用两种单位。引擎在 `_make_trade` 调用一次，
   stats 与前端不得重复计算窗口极值；聚合只在 `stats.py` 实现，MAE 取绝对值（正热度），
   并同时报 `n_path`；`n_path < 30` 不画平滑线。
2h. **离场类型（`ExitMode`）必须可校验**：`Strategy.exit_mode` 只能是
   `dynamic / static / hybrid`；`validate_exit_mode(mode, signals)` 在生成信号后、
   撮合前调用，声明与信号不符直接 `ValueError`。校验只看信号事实，不看策略文档：
   `dynamic` 要求有 `exit_*` 且没有价格止损/止盈/移动止损与 `PyramidPlan`；
   `static` 要求没有 `exit_*`，且每个入场根（含限价成交根）有价格止损或止盈，
   金字塔策略则以 `stop_pct` / `take_profit_pct` 代替；`hybrid` 不额外限制。
   无入场根时跳过存在性检查，避免空语料误报。
3. **引擎语义**（逐根收盘，按优先级顺序）：
   - 有仓且触发止损（含移动/结构止损）→ 按止损价平仓；
   - 金字塔本轮合计净盈亏 ≤ -`max_loss_net` → 收盘全平（组合止损）；
   - 有仓且 `exit_*` → 按收盘平仓（`exit_requires_profit=True` 时只在浮盈时生效）；
   - 到期根且未触发止损/逻辑离场 → 按收盘超时；
   - 盘中触及止盈 → 按止盈价平仓；
   - 金字塔本轮合计净盈亏 ≥ `target_net` → 收盘全平（组合止盈）；
   - 有反向 `entry_*` → 在同一根收盘平旧仓并开新仓（翻转策略靠这条，不需要写 `exit_*`）；
   - 已持同向仓 → 忽略重复入场；
   - 同一根已触发组合止损/止盈 → 忽略该根的新入场；
   - 同根同时触发多空入场 → `ValueError`（策略 bug，不做二选一）；
   - 帧末仍持仓 → `DROP` 不计入已实现成交，`MARK_OPEN` 按最后收盘估值；
     两种策略都始终返回 `OpenPosition`，前端据此画「持」标记而不是伪造出场。
4. **成本口径统一**：`net = direction * (exit/entry - 1) - 2*(fee + slippage)`，
   默认 `fee=0.0005`、`slippage=0.0002`；允许回测请求按次覆盖（单边比例，填 0
   即查看价格毛收益），策略本身不得自带成本。成本进入 `spec_hash`，不同成本
   不复用同一台账身份。
5. **默认仓位口径固定 1 单位名义**，统计用算术加总，不复利、不折算美元；`PyramidPlan`
   逐层加仓按层名义记账（`StrategyTrade.notional/pnl`），`RiskSizingPlan` 按可用资金
   风险比例反推名义（同样记录在 `notional/pnl`），两者均需面板与 CLI 报告按名义折算 U；
   其余策略保持 1 单位名义不变。
5b. **账户模拟派生层（`strategy/account.py`）**：只做展示，不参与 `spec_hash`、台账与证据。
   `AccountConfig`（初始资金、`fixed_notional`/`strategy_notional`、每笔名义、多空杠杆）
   由回测请求的 `account` 传入；`build_account_curve` 只吃已平仓成交与帧时间列，逐根计算
   已实现权益、回撤（`peak` 含初始资金）与保证金占用（在场成交 `entry_index <= i < exit_index`，
   名义 / 方向杠杆），采样 ≤300 点。`margin_calls` 只统计 `margin_used > 0 且 equity < margin_used`
   的连续段；不模拟强平，`total_liquidations` 恒 0。研究口径与账户口径分离，引擎版本不递增。
   公共底层 `bar_equity(trades, frame, config)` 与 `sample_indices(length, max_points)` 供
   `analytics.py` 复用，避免两处各算一份逐根权益。
5c. **展示派生分析（`strategy/analytics.py`）**：`build_analytics(trades, frame, stats, account, config)`
   纯函数，输入全量已平仓成交（`trades` 截断前）与行情帧；不 import `server/`、不触网不读盘。
   - 成交统一按 `(exit_time, entry_time, exit_index)` 排序并编号（1-based 全量序号），
     连续、时间形态、分布、波动幅度、前 5/后 5 均用该编号。
   - 周期网格 `_period_keys(first, last, granularity)` 覆盖窗口内连续日/ISO 周（周一开始）/
     季度/年；基准按周期末收盘前向填充计算周期盈亏与收益，策略按周期平仓 `pnl_u` 与
     期初权益计算；相关性用整段周期收益序列 Pearson（`len < 3` 或零方差为 `None`）。
   - 期刊的夏普/Sortino 基于 UTC 日历日权益序列（无 K 线日前向填充；前值 ≤0 时收益记 0）；
     CAGR 用 `days = max(1, (times[-1]-times[0])/86400)`；`final <= 0` 时 `cagr = None`。
   - 增长/衰退按平仓时点事件序列（同时间合并、起点/终点补齐）分段，持平点并入当前段；
     幅度相对初始资金；统计量在全量分段上计算，返回的 `segments` 采样 ≤300。
   - 分布直方图箱数 `min(30, max(10, ceil(sqrt(n))))`，全相等时退化为单箱；异常值按
     `|net - mean_net| > 2σ`（`n < 3` 或 `σ == 0` 记 0）；波动幅度复用 `stats.path_unit`。
   - 空帧返回空分析；空成交返回零值/空桶/`None`，不抛错。
   - DTO 映射只在 `backtest_presenters.py`：`period_return` 序列化为 JSON `return`，
     直方图箱 `all_count/long_count/short_count` 序列化为 `all/long/short`
     （用 `serialization_alias`，构造仍用字段名）。
5d. **前端结果抽屉（M3）**：`backtestMetrics.ts` 只做纯展示派生（格式化 U/%/比率/时长、
   摘要卡、明细行、方向盈亏条、期刊/基准/保证金/增长衰退行），`backtestCharts.ts` 只做
   纯 SVG 字符串生成（表现/回撤主图、周期盈亏、基准对比、保证金利用率、增长衰退），两者
   都不碰 DOM、可在 Node 直接断言。`strategyResults.ts` 负责状态（表现/回撤、`$`/`%`、
   图例开关、所有指标子页签、日周季年粒度）与 DOM 装配，图表经 `innerHTML` 写入
   `.results-chart`；无数据返回 `null` 由调用方显示占位文案。`resultsPanel.ts` 集中查询
   新元素；`index.html` 概览区移除旧权益曲线/多空对比静态节点，改为新工具栏、摘要卡、
   主图卡与所有指标卡。概览摘要卡 6 张：前 3 张为账户 U 口径的「已实现损益 /
   浮动损益 / 总损益（含浮动）」，后 3 张为最大回撤 / 盈利交易 / 盈利因子；
   `account.py` 的 `PnLBreakdown`（`build_pnl_breakdown`）负责拆分：已实现排除
   `exit_kind=open`、浮动只按 `open_positions` 最后收盘净回报 × 账户名义计一次，
   避免 `MARK_OPEN` 重复；`open_positions` DTO 携带 `pnl_u`，交易清单未平仓行同时显示
   浮动 `pnl_u`；胜率/PF/平均 R/Tier 等研究统计不改口径。
5e. **前端交易分析、交易清单与设置（M4）**：
   - `backtestMetrics.ts` 追加交易分析行（分布 / 连续 / 时间形态 / 波动幅度）；
     `backtestCharts.ts` 追加直方图（全部/做多/做空）、连胜连败、时间形态（小时/日/个月）、
     交易波动（逐笔 net/mfe/mae，采样 ≤120 点）纯 SVG 生成器。
   - `strategyResults.ts` 新增「交易分析」页签（4 子页签 + 事件委托切换分布范围与时间粒度）；
     交易清单列沿用后端 `number` 与 `pnl_u`/`cumulative_net`/`duration_seconds`，未平仓
     伪行由前端补序号，净收益显示「浮 x%」、U 列显示 `pnl_u`、累计列显示「—」；
     `backtestExport.ts` 纯函数生成交易清单 CSV
     （UTF-8 BOM 由下载层加）与策略报告 JSON，`downloadText` 用 Blob 触发下载。
   - `backtestSettings.ts` 统一公共回测设置：`BacktestRange` 判别联合
     （bars/days/chart/all/custom）、`RANGE_OPTIONS`/`RANGE_HINTS`、`buildBacktestRange`、
     `normalizeBacktestRange`、`resolveBacktestWindow`（以最新收盘 K 线为锚换算 UTC 日期，
     缺锚点或自定义非法回退默认根数）、`AccountSettings` 与 `accountRequest`、
     `BacktestSettings`/`clampBacktestSettings`/`defaultBacktestSettings`。
   - `settingsDialog.ts` 重构为两页签（指标仅有参数页）：策略参数（`row.params`）与
     回测设置（区间/统计口径/交易成本/账户模拟分组）；条件字段按模式显示（bars 根数、
     custom 日期、固定名义的每笔名义）；参数与公共字段统一收集/重置/夹取。
   - `strategyModel.ActiveStrategy` 分离 `params` 与 `backtest: BacktestSettings`，
     每策略独立保存；`prefs.ts` 存储 `backtest` 并迁移旧 `bars/rangeMode/rangeStart/rangeEnd`
     缓存；`strategyDesk.applySettings(id, values, backtest)` 更新后立即重跑。
6. **行情来源统一**：`POST /api/backtest` 用 `market/quotes` 的
   `.data/klines/{market}/{symbol}_{interval}.parquet`，与图表同一份缓存、同一套缺口补齐，
   不再是另一份离线语料。窗口由 `bars`（默认 5000 根）或 `start/end` 决定；
   `all_history=true` 走 `quotes.load_cached_ohlcv` 只读本地缓存连续语料（不触网，
   `continuous_start` 裁头部缺口），与 `start/end` 互斥（422）；上位周期同步走缓存。
   `load_ohlcv_range` 负责闭区间补拉，结束时间落在未收盘根时自动裁到最后一根已收盘 K 线。
   `strategy/data.py` 只在 `run_query(frame=None)` 时使用（CLI / 验收测试），
   API 永远传已裁好的 frame，策略层仍然不知道数据从哪来。
6b. **缓存过期显式化**：`load_ohlcv` 尾部拉取失败时仍可返回磁盘缓存，但必须计算
   `stale`（最后一根已收盘 K 线滞后 > 2 个周期），并把
   `last_bar_time / age_seconds / warning` 带进 `ChartResponse`；前端状态栏显示
   「缓存数据」并给出滞后告警，禁止把旧 K 线伪装成最新行情。
6c. **closed-only 读取**：`load_ohlcv(..., include_forming=False)` 通过
   `shift_open(interval, bar_open(interval, now), -1)` 算最新应收盘 bar；磁盘已覆盖
   目标窗口时零网络请求（不经 `_fetch_tail`），仅新 bar 收盘且缓存缺失/窗口有缺口时用
   `fetch_klines_range` 补齐；补拉失败且磁盘非空时降级缓存并标记 stale；内存缓存键
   包含 `include_forming`，两种模式互不串用。
7. **统计复用 `research/stats.py`**：均值/中位数/胜率/自助 CI 直接调用 `summarize`；
   只有回撤与权益曲线是新增（现有 `trend_baseline._streaks` 是私有 R 口径，不复用）。
7b. **状态与证据**：`status.py` 只读证据+台账推导 `draft/pending/failed/passed/retired`；
   `report.py` 把一个 suite 汇总成 `EvidenceRecord`（每策略一行，R 口径，`baseline/lift/p` 留 `None`）。
   `passed` 是研究台晋级（holdout n≥30、均值>0、CI 下界>0），不等同 Tier A/B。
8. **台账隔离**：
   - 普通回测（train / full）**不写台账**，只读 `attempts / budget / holdout_consumed` 回显；
   - holdout 必须 `acknowledge_holdout=true`，且 `holdout_consumed(spec_hash)` 为真时直接 409；
   - 写入前 `guard_new_attempt`，写入一条 `TrialRecord`，`params` 只放数值。
   - `spec_hash` 载荷：`kind + strategy_id + version + 排序后的 params + symbol + interval
     + cost + sizing + data_start + data_end + segment + engine_version`。改参数即新 spec。
9. **统计窗口与图表窗口分离**：`stats_*` 是全历史，`chart_*` 是图表已加载的 1000 根；
   只对落在图表窗口内的交易画 marker，并在面板注明「统计区间」与「图表仅显示 N 根」。
   帧末未平仓持仓不受 `trades` 截断影响：`open_positions` 单独返回，前端画入场箭头 +
   最后一根「持」标记；`exit_kind=open` 的成交只用于统计估值，不画出场方块。
   交易清单用 `tradeRows.ts` 合并：`MARK_OPEN` 的估值成交已在 `trades` 中不重复，
   `DROP` 的持仓追加为最后一行，`net` 为按最后收盘计算的浮动净回报。
10. **DTO 显式转换**：`strategy/` 只产出 dataclass，`server/schemas.py` 定义
   `BacktestResponse` 等 DTO，`app.py` 负责组装；`strategy/` 不 import FastAPI。
   `BacktestResponse.analytics.account` 由 `backtest_presenters.account_analytics_dto`
   把 `BacktestRun.account`（`AccountCurve`）逐字段映射，DTO 层不做二次计算。
11. **趋势线突破关键位策略**：`builtins/trendline.py` 复用 `analysis/trendline.detect_trend_events`，
   只取 `BREAK` 事件；止损 = 破线价 ± `stop_buffer_atr` ATR，并保证至少 `min_risk_atr`；
   止盈 = 最近 `key_level_lookback` 个已确认对侧折点中，满足 `min_rr` 的最近关键位；
   风险超过 `max_risk_atr` 或没有满足 min_rr 的关键位时跳过。单仓、`MARK_OPEN`。
   这是**策略实现**，不是预注册证据；默认参数的回测结果只能作为候选诊断，不能直接宣称有效。
12. **AlphaTrend 段长过滤 1:3**：`builtins/alpha_segment.py` 只保留 `is_breakout` 翻转中
   「前一段 `trend` 段长度落在 `[min_prior_bars, max_prior_bars)`」的信号；v1.1.0 起增加
   EMA(`ema_period`，默认 200) 方向过滤：收盘在均线上方只做多、下方只做空，等于或未就绪跳过。
   空头止损取前段最高 `high`、多头取前段最低 `low`，1R = 入场到该极值的距离，止盈 `reward_multiple` R；
   `PositionPolicy.INDEPENDENT` + `MARK_OPEN`，允许同向/反向并发，不设反向突破离场。
   支持周期 1m/5m/15m/1h/4h/1d；默认 24–52 根、3R、EMA200 只对应 1h 研究口径，
   其他周期为探索性使用，段长参数需按目标周期自行调整，尚无有效性证据。
   1h 默认 24–52 根、3R，来自 2024-11 → 2026-11 的 8 品种诊断（n=1,184、净 +0.199R）；
   **2026-11-16 截面 OOS 未通过**：21 个流动 alt 的 n=2,952、净 +0.009R、holdout −0.013R，
   原始 8 同期 +0.217R（差 +0.231R，CI [+0.120,+0.343]）；24–52 根桶在 OOS 不复现
   （24–36 +0.025R、36–52 −0.009R，最好的是 52–80 +0.080R）。24–52h 窗口大概率过拟合，
   策略保留为研究工具，不再作为候选；不得据此上 paper/live。
   **2026-12-03 EMA200 过滤诊断**（现货 1h、14bp，仅诊断不是预注册验证）：原始 8 品种
   n=688、净 +0.249R、CI [+0.109,+0.388]、8/8 正、回撤 −356U（未过滤 n=1,191、+0.212R、
   回撤 −651U）；21 个流动 alt 的 n=1,714、净 +0.057R、CI [−0.027,+0.141]、12/21 正
   （未过滤 n=2,995、+0.016R、11/21 正）；被过滤掉的交易在 alt 池为 −0.038R。
   方向性改善但置信区间仍跨 0，不能据此宣称过滤修复了 edge。
13. **AlphaTrend 趋势回抽逆势**：`builtins/alpha_regime_fade.py` 用最近一次**原始翻转交易盈利**
   的方向定义 `UP/DOWN`；`DOWN` 只在多头信号（反弹）做空，`UP` 只在空头信号（回调）做多，
   `RANGE` 两边逆势做；止损取前段极值（空=最高 high，多=最低 low），下一个信号平仓；
   逆势单持有到下一个同向信号仍未盈利则切 `RANGE`。`SINGLE` + `MARK_OPEN`。
   2024-11 → 2026-11 的 1h 首版：n=2,068、净 −0.226R（`DOWN` +0.129R、`RANGE` −0.594R、
   `UP` −0.220R），成本占 −0.325R；**未通过**，保留为研究候选，不能作为已证实策略。
14. **突破顺势 A（多头）**：`builtins/breakout_trend.py` —— 1h 收盘破前 `breakout_lookback`
   根高点 + 收盘 > EMA(`ema_period`) 且 EMA 相对 `ema_slope_bars` 根上行；止损 = 最近
   **已确认** swing low − `stop_buffer_atr` ATR，无 swing 时用前 N 根低点；同一结构逐根
   抬升（`Barriers.trail_stop`，从下一根生效、只收紧）；入场后 `max_hold_h` 根到期；
   `SINGLE` + `MARK_OPEN` + `cooldown_bars`。只做多（A 空头 8 品种净 −0.071R，故不提供）。
   2024-11 → 2026-10、8 majors、14bp：n=1,113、净 +0.116R、DD −394U、holdout +0.097R；
   弱 edge、右尾（中位 −0.259R、前 10 笔约占总利润 65%），只作为扫描器，不得据此上 paper/live。
15. **AlphaTrend EMA200 顺势金字塔**：`builtins/alpha_ema200_pyramid.py` —— 5m 收盘价定侧
   （< EMA200 只做空、> EMA200 只做多），`is_breakout` 每反转一层、不看 `trend` 方向；
   加仓只在「本次反转收盘价比上次成交价更差」时发生，单边每段行情最多 `max_layers` 层；
   收盘穿越 EMA200 一次性全平。层数与参考价在穿越后重置；均线第一根只平不开（等下一根）。
   `INDEPENDENT` + `MARK_OPEN`。2024-12 → 2026-11 现货 5m 8 majors、零成本：
   17,997 轮 / 32,159 层、+1,928U（8 × 1000U）、轮均 +0.11U、轮胜率 9.8%、
   合计最大回撤 −1,229U；层均毛收益只有 6bp，14bp 往返成本下 −7,076U → **未通过**，
   只能作为「均线回归 + 金字塔」的研究工具；2026-11-18 结案归档（`Lifecycle.RETIRED`），
   代码保留复现，不再参与研究台排序。
16. **HTF AlphaTrend 回调金字塔**：`builtins/alpha_htf_pyramid.py` —— `requires_htf=True`，
   上位周期 AlphaTrend(8,1.0) 的 `trend` 符号定方向，只用最后一根已收盘 HTF bar
   （`align_htf_sign`，`open_time + htf_seconds <= ltf_time`）；本周期 `is_breakout`
   且方向一致才入场；首层要求收盘在 LTF EMA200 的另一侧（多头 <、空头 >），
   可选 `pullback_atr` 回撤深度；加仓只在更有利价格、每轮最多 `max_layers` 层；
   HTF 符号翻转全平、翻转当根不入场；`INDEPENDENT` + `MARK_OPEN`。
   预注册 `.memory/17-preregistration-htf-pyramid-oos.md`（PR-1 `e4a489eeb9e8cc62`、
   PR-2 `0e6f96d941e802c5`）。PR-2（1h/4h、21 个流动 alt）：
   132 轮 / 248 层、净 +2,683U、轮均 +20.32U、CI [−1.76,+62.42]U、广度 10/21、
   DD −6,247U、集中度 89.8%（LSK 一笔 +464%）；剔除 LSK 后 123 轮、+97.5U、
   轮均 +0.79U → **`C`，2026-11-18 结案归档（`Lifecycle.RETIRED`）**；
   不再扩样本、不再调参，代码保留复现。
17. **AlphaTrend 二次跌破 + 同向 4h FVG**：`builtins/alpha_double_break_fvg.py` ——
   `AlphaDoubleBreakV3` 的信号原样保留（V2 入场 + 段极值止损 + 可选 3R/无目标），
   只把入场按「信号收盘落在同向 4h FVG 内」过滤：空配 bearish、多配 bullish；
   FVG 由 `analysis/fvg.py` 生成（三根、≥0.25 ATR(4h)、年龄 ≤100 根、收盘越过远边失效、
   只用严格早于 15m 收盘的 4h）。`requires_htf=True`，默认 `htf_minutes=240`。
   预注册 `.memory/18-preregistration-alpha-double-break-fvg.md`；2×2 报告
   `alpha_double_break_fvg_report.py`（FVG 开/关 × 3R/无目标，8 品种、2025-01-01 →
   2026-11-01、14bp）四臂全部 `REJECTED`：3R 基线 −0.100R、FVG 3R −0.160R
   （FVG 效应 −0.060R，CI [−0.213,+0.093]）；无目标基线 −0.071R、FVG 无目标 −0.247R。
   **FVG 过滤线与 15m 3R 线均结案**，不调参、不重开；策略保留为研究工具。
18. **AlphaTrend 段 × FVG 回撤限价**：`builtins/alpha_zigzag_fvg_pullback.py` ——
   段 `S_k` 在 `B = starts[k+1]` 确认，做 `S_k` 方向（base `invert=1`）；
   入场 = `S_k` 内最早形成且 `B` 时有效的同向 FVG 近端边缘（多 `gap_high`、空 `gap_low`），
   要求限价在 `close[B]` 的回撤侧，否则回退到 `B` 收盘市价；`[B+1, R-1]` 首触成交，
   每段最多一笔，`R` 为下一次确认。止盈 = 回调段最早形成、形成于 `[B, t-1]`、`t-1` 时
   有效的反向 FVG 近端边缘（多 `gap_low`、空 `gap_high`），须在成交价盈利侧；无目标则
   持有到 `R`。出场 = 下一次反转收盘（`exit_long` 看涨突破、`exit_short` 看跌突破），
   无价格止损。FVG 口径 `min_gap_atr=0`、年龄常数 `2**31-1`，保留收盘失效。
   报告 `alpha_zigzag_fvg_pullback_report.py` 跑 `entry_fvg × exit_fvg` 四臂；
   预注册 `.memory/19-preregistration-alpha-zigzag-fvg-pullback.md`。
19. **AlphaTrend 顺势金字塔（层止损/止盈 + 组合止盈）**：`builtins/alpha_trend_pyramid.py`
   v1.1.0 —— `is_breakout` 且 `trend` 同向的根作为候选；`SignalFrame.pyramid=
   PyramidPlan` 交给引擎：首层 `first_notional`、后续 `add_notional`，只在更有利价格
   加仓（多更高、空更低）；`slot_mode=concurrent`，同时最多 `max_layers` 层，层离场
   后释放名额；每层入场时按 `stop_pct` 设置固定价格止损、按 `take_profit_pct` 设置
   固定价格止盈（默认 1% / 10%），盘中触及只平该层，同根双触止损优先；反向候选信号
   忽略；本轮已实现 + 在场合计扣往返成本净盈亏在**收盘** ≥ `target_net` 时全平；
   全部层离场后本轮结束，下一次候选重新按首层名义开仓。`INDEPENDENT` + `MARK_OPEN`，
   与 `barriers` / `limits` / `cooldown_bars` 互斥。
   v1.0.0（无单层止盈、`max_layers` 按累计开仓）的 ETHUSDT.P 诊断见
   `.memory/23-preregistration-pyramid-eth-diagnostic.md`；v1.1.0 是后续规则变更，
   需单独预注册后才能在同一窗口回测。

   与 `alpha_ema200_pyramid` / `alpha_htf_pyramid` 的差别：那两者把层数与会话重置写在
   策略信号里；本策略把层状态全部交给引擎，避免策略复制一份撮合状态机。
20. **AlphaTrend 逆势金字塔（层止盈 + 组合止损）**：`builtins/alpha_fade_pyramid.py` ——
   `is_breakout` 的**反向**：多信号做空、空信号做多；`PyramidPlan(price_mode=worse,
   stop_pct=None, take_profit_pct=0.01, target_net=None, max_loss_net=10)`；
   每层 100U，只在更不利价格加仓（空更高、多更低），单轮最多 10 层；每层 +1%
   盘中止盈只平该层，无单层止损；本轮已实现 + 在场合计扣往返成本净盈亏在收盘
   ≤ -10U 时全平；反向候选信号忽略；全部层离场后下一次候选重新开首层。
   `INDEPENDENT` + `MARK_OPEN`，与 `barriers` / `limits` / `cooldown_bars` 互斥。

21. **日线偏向 × 5m 结构**：`builtins/daily_bias_structure.py` 拆成
   `daily_bias_trend_pullback` 与 `daily_bias_countertrend_retest` 两个独立策略，
   共用 `daily_bias_series`、关键位目标与信号装配。日线只做方向许可：
   `daily_bias_series` 用 HTF 日线 `open_time + 86400 <= 5m bar time` 取前一个已收盘
   UTC 日 K 的实体方向，未就绪为 0；不得用当日日 K，也不得从 5m 自行拼日 K。
   顺势回踩 = 结构同向 + 最近 `retest_bars` 根内 high/low 触及 EMA200 +
   当根 AlphaTrend 同向翻转且收盘越过 `alpha_value`/EMA200；逆势转折 = 此前
   HH+HL（或 LH+LL）后首次确认 LH（或 HL），在 `retest_bars` 内回抽该折点，
   再等 AlphaTrend 同向翻转且收盘越过 `alpha_value`。折点只提供结构与关键位，
   不得把 `confirm_index` 当入场信号。止损 = 关键位 ± `stop_buffer_atr × ATR`，
   并受 `min_risk_atr` / `max_risk_atr` 约束；止盈 = 最近 `key_level_lookback` 个
   已确认对侧折点中满足 `min_rr` 的最近位，找不到直接跳过。出场 = 屏障或
   日偏向不再等于持仓方向；`SINGLE` + `MARK_OPEN`。预注册见
   `.memory/28-preregistration-daily-bias-structure.md`。
22. **AlphaTrend FVG 破线反转（v2.0.0，HTF 趋势过滤）**：`builtins/alpha_fvg_break.py`
   —— 看多段内出现看跌 FVG 且收盘跌破 `alpha_value` 做空（看空段内看涨 FVG + 收盘
   升破做多）；破线与 FVG 形成允许 ±1 根缓冲（`f ∈ {b-1, b, b+1}`），在 `s = max(b, f)`
   收盘入场；FVG 沿用 `analysis/fvg.py` 三根定义、`min_gap_atr=0.25`、收盘越过远边
   失效；止损精确放在当前趋势段极值（做空 = 最近看多翻转根到入场根的最高 high，做多
   镜像最低 low，无缓冲）；无固定止盈/时间屏障/移动止损，`exit_short = is_breakout &
   trend > 0`、`exit_long = is_breakout & trend < 0`；`INDEPENDENT` + `DROP`，
   `max_concurrent=2` + `max_per_direction=1`（最多 1 多 + 1 空）；`exit_mode=HYBRID`；
   支持全部官方周期。
   **HTF 过滤（v2 新增）**：`requires_htf=True`，`htf_minutes` 默认 0（自动上一级，
   手动可配 5–1440，须大于执行周期；自动映射沿用 `server/windows.py` 的
   1m→5m / 5m→15m / 15m→1h / 1h→4h）；`align_htf_trend` 按「下一根开盘 = 当根收盘」
   推导时间列收盘时刻，只用收盘严格早于 LTF 信号根收盘的最后一根 HTF bar 的
   `trend` 符号：`>0` 只允许做多、`<0` 只允许做空、`==0` 多空都禁止；被屏蔽的入场
   同时清空 stop；只过滤入场，不改止损/离场/持仓（HTF 翻转不提前平仓）；同根原始
   多空候选由 HTF 单值方向决定保留方向（取代 v1 的无过滤整根放弃）。预注册
   `.memory/60-preregistration-alpha-fvg-break-htf-v2.md`（v1 见 `59-...`）。
   探索性报告 `alpha_fvg_break_report.py`（5m + 1d HTF，8 主流 + 8 低市值、14bp、
   1 天块 bootstrap）：主流 −0.277R（n=23,333，CI [−0.318, −0.231]）、低市值
   −0.171R（n=19,909，CI [−0.204, −0.140]），16/16 品种全负 → **NO EDGE**；
   报告 `.data/trade-review/ALPHA_FVG_BREAK_5M_1D.md/.json`，研究日志
   `R-ALPHA-FVG-BREAK-5M1D-001`。预注册主检验（1h/4h）仍未运行。
23. **AlphaTrend 趋势翻转风险定仓（10R，含成本止损）**：`builtins/alpha_flip_risk_sizing.py`
   —— `alpha_flip_risk_sizing` v1.3.0：AlphaTrend 翻转根（`is_breakout` 且
   `trend` 变号）收盘顺向入场；多单止损取当时可见的最近已确认前低，空单取最近
   已确认前高（`visible_pivot_pair_series`，`confirm_index <= i`），不在入场价正确
   一侧或缺失则跳过；结构过滤（v1.3.0）：空头翻转要求当前确认高点低于上一个已确认
   高点（LH），多头翻转要求当前确认低点高于上一个已确认低点（HL），缺少上一个确认
   同向折点或不满足则跳过；参数 `atr_period=8` / `atr_multiple=1.0` / `risk_pct=1.0` /
   `reward_multiple=10.0` / `trail_start_r=3.0` / `trail_distance_r=1.0` /
   `max_hold_bars=500` / `initial_capital=100000` 全部可由面板调整并进入 `spec_hash`。
   `SignalFrame.sizing=RiskSizingPlan(initial_capital, risk_pct/100, reward_multiple)`：
   含成本风险距离 `d = 价格止损距离 + 入场价 × round_trip`；引擎在每次入场当根用
   「初始资金 + 已实现平仓盈亏」作为可用资金，名义价值 = 可用资金 × risk × 入场价 ÷ d，
   使止损净亏损恰为可用资金 × `risk_pct`；目标价距离 =
   `reward_multiple × d + 入场价 × round_trip`，使止盈净利润恰为
   `reward_multiple × 风险金额`（引擎接管 `Barriers.target`，策略输出目标为 NaN）；
   交易 R 口径以 d 为单位（止损 -1R、止盈 +`reward_multiple` R）；同根出场先结算、
   在仓浮盈亏不参与可用资金、可用资金 ≤ 0 跳过新入场；`sizing` 与 `PyramidPlan`
   互斥，启用时每个入场根必须有有效价格止损。兜底出场（v1.2.0 新增，解决目标价 ≤0
   的不可达空单无限持仓）：`trail_start_r=3.0` 浮盈达 3R 启动移动止损（先移至入场价，
   再按 `trail_distance_r=1.0` 追踪最有利价，R 以含成本 d 计，0=关闭）；`max_hold_bars=500`
   到期根按收盘超时平仓（0=关闭，同根止损优先、到期先于止盈）。
   `INDEPENDENT` + `DROP`，`max_concurrent=0` / `max_per_direction=0`（不限并发、
   可多空同持），无 `exit_*`、无反向平仓，`exit_mode=STATIC`。

24. **ZigZag 扫流动性 × CHoCH × FVG/OB 回踩（`smc_zigzag_sweep_choch`）**：
   `builtins/smc_zigzag_sweep_choch.py` 复用 `detect_price_zigzag`（外层/内层两个 ATR 阈值）、
   `detect_fvgs` 与 `oscillators.rsi_series`，按 bar 逐根推进双向模式状态机（只跟踪形态，不跟踪仓位）。
   所有历史折点通过按 `confirm_index` 分桶的可见队列注入，严禁使用未确认折点或把折点极值时间当确认时间；
   CHoCH 参考低点只取形成于扫盘极值之前的已确认内层折点（回退外层中间折点）；CHoCH 后同时等待两类回踩区：
   破位点区（CHoCH 参考位本身，支撑阻力转换，`sr_retest` 开关，`t > choch_index` 可触碰）与 CHoCH 后
   `fvg_bars` 窗口内形成的 FVG 区（严格 `t > zone_ready_index` 才可触碰），任一首触当根收盘评估入场；
   `EXIT`/`STOP` 交给统一引擎，策略输出 `STATIC` 屏障（stop/target 有限、deadline=`i+max_hold`）
   + `SINGLE` + `DROP` + 可选 `cooldown_bars`。注册进 `_BUILTINS` 末尾，前端通过 `/api/strategies` 的
   `ParamSpec` 元数据自动生成参数表单并调用 `/api/backtest`，无需新增前端分支代码；`intervals=SUPPORTED_INTERVALS`
   保证前端任意周期可运行。详情与边界见 `.memory/94-strategy-smc-zigzag-sweep-choch.md`。

### 策略层测试清单

1. 多/空各一次往返，入场价=信号根收盘、收益按成本扣减。
2. 反向信号同根平旧开新，成交时间与方向正确。
3. 已持多仓再出多头信号 → 忽略；无仓收到 `exit_*` → 忽略。
4. 同根多空入场同时为真 → 抛 `ValueError`。
5. 帧末持仓被丢弃，不产生交易。
6. 与 `flip_trades` 逐笔一致（翻转策略的硬门槛）。
7. 冻结窗口（2024-11-01 → 2025-11-01）的样本量与总收益与离线报告同口径。
8. 参数解析：默认值、未知参数、NaN、越界、bool 0/1。
9. 语料：5m/15m 路径、裁剪、去重、缺语料中文报错。
10. API：train 不写台账；holdout 未确认 409、确认后恰好一条、二次 409、预算 409；
    未知策略 404；缺语料 404；交易清单不受 marker 窗口截断。
11. MFE/MAE：多空镜像、含出场根、与入场价对齐。
12. 段长过滤：前段过短/过长跳过；止损取前段极值；目标 = reward × R；
    `INDEPENDENT` 并发；截断到入场根不改变信号（无前视）。
13. FVG 过滤：看涨/看跌几何、最小缺口、收盘失效、年龄；同一时刻收盘的 HTF 不可用；
    只屏蔽同向入场、不改止损/止盈；4h 默认 `htf_minutes=240`；无目标臂 `target` 全 NaN。
13. 趋势回抽逆势：初始 RANGE 逆势；原始交易盈利切 UP/DOWN；DOWN 只做空反弹、
    UP 只做多回调；逆势单失败切 RANGE；止损取前段极值；无前视。
14. 突破顺势 A：突破 + EMA 上行才入场；EMA 平/下行跳过；只做多；止损取最近确认
    swing low − buffer，无 swing 回退前 N 根低点；结构追踪从下一根生效且只收紧；
    48 根到期；冷却 24 根；截断无前视；`SINGLE` + `MARK_OPEN`。
15. 限价成交：long/short 首触根按限价成交；未触及不成交；成交根不判止盈、下一根才判；
    成交根已有持仓/带市价信号/同根多空/价格非有限 → `ValueError`；`limits=None` 时
    既有引擎行为逐位不变。
16. Zigzag 段 × FVG 回撤：段边界与折点一一对应；段内首个有效同向 FVG 取近端边缘；
    限价在 `close[B]` 回撤侧否则回退；`[B+1, R-1]` 首触一笔、下一反转撤单；
    止盈只用 `t-1` 已知的反向 FVG、错误侧为 NaN；反转根止盈后同根按正常规则开新单；
    止盈后空仓到下一确认；`entry_fvg=0/exit_fvg=0` 的 (0,0) 臂与 base `invert=1`
    从 `starts[1]` 起逐笔一致；截断无前视。

17. **二次跌破 V5（反向信号离场）**：`AlphaDoubleBreak` 抽出 `_exits(breakout, trend)`
   钩子，V1–V4 行为不变；`AlphaDoubleBreakV5(AlphaDoubleBreakV2)` 覆写为「多头等看跌、
   空头等看涨」的持仓反向出场，无固定止盈/移动止损，`SINGLE` + `DROP`。
   2026-11-18 现货 33 个 4h / 54 个 1h、14bp：4h meanNet −0.051%、meanR +0.043、
   中位 34 根；1h −0.083% / −0.022 / 31 根。V2 同向出场 4h +0.136%；无止盈基线
   +0.596% / meanR +0.195。V5 未改善，短边仍是亏损中心（4h 空 −1,106% vs 多 +988%）。
   保留为研究变体，不作为候选；继续调出场已在同一条线上滑动，下一步应转向短边过滤
   或止损口径。

18. **二次跌破 V6（有利翻转后单次突破离场）**：`AlphaDoubleBreak._exits` 改为接收
   `(alpha, close, trend, breakout)`；`select_single_break_exits` 在有利翻转后 arm，
   新段第 1 次突破（不要求 alpha 棘轮）disarm 并平仓；`AlphaDoubleBreakV6` 覆写，
   `SINGLE` + `DROP`、无 target/trail。2026-11-18 现货 33 个 4h / 54 个 1h、14bp：
   4h meanNet −0.186%、meanR −0.000、中位 19 根；1h −0.111% / −0.046 / 19 根。
   4h 排序：无止盈 +0.596% > V2 +0.136% > V5 −0.051% > V6 −0.186%。
   保留为研究变体，不作为候选；出场线到此收口，下一步只能做短边过滤或止损口径。

19. **逐层加仓（PyramidPlan）**：首层/加仓名义；只在更优价加仓（多更高、空更低）；
    每层固定百分比止损/止盈盘中只平该层，同根双触止损优先；`slot_mode=total` 按
    累计开仓限流、`concurrent` 按同时持有并在层离场后释放名额；组合止盈计入本轮
    已实现亏损与往返成本、按收盘全平；反向候选忽略；全部层离场后重置为首层名义；
    截断无前视。
20. **逆势金字塔**：多信号做空、空信号做多；每层 100U；只在更不利价加仓
    （空更高、多更低）；每层 +1% 止盈只平该层；无单层止损；组合 -10U 计入已实现
    盈利与往返成本；最多 10 层；全部层止盈后重置；截断无前视。

21. **日线偏向 × 5m 结构**：前一日实体方向映射（当日日 K 不可用、缺失日回退到
    最近完整日、平盘为 0、非日线 HTF 报错）；顺势回踩的 EMA200 触碰窗口、
    AlphaTrend 翻转与 `alpha_value` 收盘条件、止损/止盈几何、风险上限与无合格目标跳过；
    逆势转折的 HH+HL→LH / LH+LL→HL 状态机、回抽窗口、失效与到期、镜像；
    两个策略的 `SINGLE`、bias 反转出场、截断无前视；注册表/API 自动暴露。

22. **风险定仓与 AlphaTrend 翻转 10R（含成本）**：`RiskSizingPlan` 拒绝非正初始资金、
    不在 (0,1) 的 `risk` 与非正 `reward_multiple`，`sizing` 与 `pyramid` 互斥；
    含成本风险距离 d = 价差 + 入场价 × round_trip，名义 = 可用资金 × risk × 入场价 ÷ d；
    默认成本下止损净亏恰为风险金额且 R = -1R，目标价 = 入场 ± (10 × d + 成本距离)
    使止盈净利恰为 10 倍风险金额且 R = +10R；零成本退化为价差公式；同根双触止损优先；
    可用资金随已实现盈亏复利且同根出场先结算、在仓浮盈亏不参与；多空可同时在场、
    可用资金 ≤ 0 跳过新入场、缺止损报错；移动止损以含成本 d 为 R 单位（`_advance_stop`
    优先 `risk_basis`），时间屏障到期按收盘 TIMEOUT；`alpha_flip_risk_sizing` 仅有效
    翻转根入场、止损取当时可见已确认前低/前高、无效跳过、`reward_multiple`/`risk_pct`/
    `trail_start_r`/`trail_distance_r`/`max_hold_bars`/`initial_capital` 接线、
    可配置关闭、默认持仓不超 500 根、`INDEPENDENT` 不限并发、截断无前视。
23. **ZigZag 扫损 CHoCH FVG/OB 回踩**：双层 ZigZag 等高点/等低点与 Higher Low 参考位（含回退、排除扫盘后
    低点）、扫盘超时与 CHoCH 最小位移、FVG/OB 交集与非重合开关、区域形成后才允许回踩、FVG 远端与扫盘极值
    收盘失效、回踩超时、RSI 背离与 50 中轴过滤、pool/2R/3R 目标与 `min_rr`、止损缓冲与几何边界、多空单向模式、
    多空镜像对称、同根多空互斥、`STATIC` 校验、`run_backtest` 端到端、`/api/backtest`（full 不写台账）与
    `/api/strategies` 元数据、多截断点逐位无前视与幂等性。

## 逐根回放设计（L4.10）

目标是 TradingView 式「逐根回放 + 模拟持仓盈亏」：每一帧 = 这一根收盘时能看到的市场 + 此时账户状态。

1. **整段预计算一次，逐帧只做可见性过滤**。`prepare_inputs(df, settled_index=n-2)` 约 1.9s（20 万根）
   只付一次；`build_snapshot(as_of_index=i)` 每帧约 19ms。瓶颈曾是 `_bar_time` 对每个可见折点做
   `bars['time'].iloc[index]`（一帧 5700+ 次 pandas 标量取值，占 90%），改为 `SnapshotInputs.times`
   numpy 时间轴按下标取值后解决。**禁止用「只算最近 W 根」来加速**：EMA 有无穷记忆，左端截断会改变
   结果，`test_replay_session.py` 用反例钉死。
2. **市场视图与持仓视图分离**。`ReplaySession` 只回答「第 i 根收盘时看到什么」，`ReplayTrader` 只回答
   「推进到第 i 根后账户怎么样」；两者都不知道 HTTP 与前端的的存在，server 把 `ReplayFrame` 与
   `ReplayAccount` 拼成一帧 JSON。
3. **持仓视图不另写撮合**。`ReplayTrader` 持有一个 `BacktestStepper`，手动模式传空信号 + 手动动作，
   策略模式传策略信号且拒绝手动动作；成交、止损止盈、反向翻转全部沿用引擎规则，所以回放里手动做的单
   与回测里的单是同一套账。行情与信号先裁到 `length` 根，最后一根未收盘 K 线不可交易。
4. **金额一律 U**。引擎以单位名义记账，`ReplayTrader` 用 `unit_notional` 换算：策略模式传账户名义
   （如 10000），手动模式为 1 且 `ManualAction.notional` 直接就是 U。`equity = realized + unrealized`，
   期初为 0，不复利、不模拟保证金。
5. **按时间定位而不是按下标**。各周期 parquet 独立，切周期时 `seek(ts)` 用 `searchsorted` 找「不晚于
   ts 的最后一根」，两端夹到 `[0, length-1]`；时间轴非递减在构造时校验。
6. **只能前进**。游标回退靠新建会话（市场视图的帧缓存让重放很便宜），不做状态回滚。

### 回放测试清单

1. 预计算 ≡ 物理截断：首根、末根、随机若干根的 `snapshot_hash` 与 `snapshot_from_frame` 相等。
2. 帧幂等：同一下标两次取帧相同；`cache_size=0` 时仍相同。
3. 滑窗反例：只算最近 W 根的 EMA 距离与整段不同，整段结果等于会话帧。
4. `length = n-1`（最后一根未收盘）；空行情、单根行情、时间轴缺失/乱序的报错。
5. `seek`：命中、落在两根之间、早于首根、晚于末根。
6. 时间轴：`time` 列与 `datetime` 列（naive / tz-aware）都与逐元素 `_timestamp_seconds` 一致。
7. 手动模式：开仓估值、平仓实现盈亏、止损盘中触发、策略信号被忽略；策略模式拒绝手动动作。
8. 策略模式：逐根推进与 `run_backtest` 逐笔一致；U 换算 = 单位 × `unit_notional`。
9. `step_to` 跨多根：返回区间内全部成交；手动模式下持仓的止损在跨越期间照常触发。
10. 策略信号无前视：整段信号在第 i 根的取值等于截断到 i 的信号。

## 数据可用性探测（L0.1，2026-11-17）

- `pipelines/data_probe.py` 是只读工具：`ProbeSpec` 描述端点、参数、时间字段、是否需要
  鉴权/签名；`probe()` 发一次小样本请求，把 HTTP 状态、记录数、首末时间、字段与
  错误收敛为 `ProbeResult`，任何异常都不抛出；`run_probes()` 顺序执行，只在请求
  之间 sleep。
- 默认清单覆盖 funding、OI 统计、basis、premiumIndexKlines、long-short、taker、aggTrades、forceOrders。
  forceOrders 是 USER_DATA 且需要签名，骨架只标 `auth_required`，不发送请求。
- 不写行情库、不做分页/清洗；目的是在写 collector 前确认「可回补 vs 只能前向采集」。
- 测试用 `httpx.MockTransport` 注入假响应，不触网；覆盖正常、空、鉴权、HTTP 错误、
  非 JSON、非数组、网络错误、批量 sleep 与 Markdown 输出。
- 运行：`uv run python -m chart_pattern_recognition.data_probe --symbol BTCUSDT`；
  清单写入 `.memory/13-data-availability.md`，JSON 可选。

## 后端设计

1. **网络与解析分离**：`parse_klines` / `klines_to_frame` 是纯函数，可直接构造数据测试；
   `fetch_klines` 只负责 HTTP，接受可注入的 `httpx.Client`，测试用 `MockTransport`，不触网。
2. **错误收敛**：HTTP 错误、非 JSON、字段不足、空数组统一转 `BinanceError`，
   API 层捕获后返回 502，不把第三方异常细节透传给前端。Binance `code=-1121`
   （交易对不存在）单独转 `UnknownSymbolError`，它是 `BinanceError` 子类，仍走 502。
3. **市场选择**：`Market` 枚举区分现货与 U 本位合约，两个市场用各自的 K 线 URL；
   `fetch_klines` 只认显式市场，市场回退只发生在 `fetch_ohlcv` 的 `market=None` 分支
   （先现货、-1121 再试合约），避免把"不存在"之外的上游错误也当成回退信号。
4. **参数校验在边界**：symbol 正则、interval 白名单、limit 上下界在 API 层完成；
   内部函数不再重复校验。
5. **不在服务端拼折线**：只返回 `pivots`，折线由前端连线，避免同一语义两处实现。
6. **依赖注入点最小**：`app` 只依赖模块级 `fetch_ohlcv`，测试 monkeypatch 这一处即可。
7. **默认 ATR 周期单一常量**：`_ATR_PERIOD = 8` 是图表全局结构（pivots/形态/SMC/趋势速度）
   的默认周期，同时显式传给 `zigzag_indicator` 与 `atr_series`；指标实例的 `period`
   由 `POST /api/studies` 显式传入，不得回退到 `_ATR_PERIOD`。
8. **形态 index→time 映射**：与 `pivots` 同口径，用 `times[pivot.index]`，不依赖
   DataFrame 标签；`patterns` 必填，空数组表示未命中。
9. **`/api/overview` 只读**：symbol + market 固定五周期，逐周期
   `load_ohlcv(..., include_forming=False)` → `build_timeframe_overview(as_of_index=n-1)`；
   单周期 `BinanceError` / `ValueError` 转该行 error，其余行正常。
   不写决策日志、不产生副作用；DTO 在 `schemas.py` 显式转换，不把 domain dataclass 直接暴露。
10. **图表与概览解耦**：`/api/chart` 只负责 bars/pivots/patterns/smc/trend_speed 等绘图事实；
    概览按 symbol 级独立请求，与图表当前周期无关；前端切周期不重新请求概览，概览或 study
    失败不能阻断 K 线与形态渲染。
11. **策略端点**：`GET /api/strategies` 只读注册表；`POST /api/backtest` 是**唯一会写盘**
    的端点（仅 holdout 写台账），请求体走 Pydantic 校验，业务错误在 `app.py` 显式映射：
    缺语料 404、holdout 已消费/预算耗尽 409、参数非法 422。
12. **study 批量计算**：`POST /api/studies` 的窗口参数必须与 `/api/chart` 完全相同，
    `server/studies.py` 只做纯组装：按 `(period, atr_multiple)` 去重计算一次 zigzag，
    不同 kind 共享；输入 DataFrame 不得原地修改。响应按 dataset 返回，
    `key = kind:period:atr_multiple`，前端按 key 映射到实例。

## 前端设计

- `frontends/chart/src/types.ts` 手写 API 类型，与 `schemas.py` 一一对应；不做代码生成，字段少且稳定。
- `frontends/chart/src/api.ts` 只负责 fetch 与错误提取（FastAPI 的 `detail`）。
- `frontends/chart/src/trendChart.ts` 是独立的趋势 K 线视图，不复用主图实例：
  `trendAxis.ts` 把段序号映射成固定步长的合成时间戳，保证等宽；`tickMarkFormatter`
  与 `timeFormatter` 只输出段号，真实时间由 `TrendBar.start_time/end_time` 在读数里展示。
  未完成段用空心蜡烛 + LIVE 标记；成交量独立 pane；`trendReadout.ts` 生成两行读数。
  模式与 `period/multiple/showIncomplete` 存 prefs，切回时间图不改变任何指标或策略。
- `frontends/chart/src/chart.ts` 封装 lightweight-charts：创建图表、设置数据、更新 markers、十字光标图例。
  **只做图表适配**：指标实例的线/标记由 `frontends/chart/src/indicatorRender.ts` 生成描述，
  `ChartView.syncOverlays(prefix, specs)` / `syncMarkerContributions(prefix, contributions)`
  按实例 id upsert 与清理；不再持有单例 AlphaTrend/Zigzag series，也不从 `ChartResponse`
  直接画指标。买卖点由 `ChartView` 持有 `trades + openPositions + selectedTrade`：点击交易
  清单行时重算策略 markers，选中笔放大并标「入 / 出」，其余笔降透明度；帧末未平仓持仓
  额外画入场箭头 + 最后一根「持」标记，`exit_kind=open` 的成交不画出场方块；折点与形态
  markers 不受影响。marker 生成逻辑抽到 `frontends/chart/src/strategyMarkers.ts`，由 Node 测试脚本覆盖
  已平仓/未平仓/DROP/空头镜像；多来源合并/去重抽到 `frontends/chart/src/markerMerge.ts`。
  回测买卖点统一弱化（未选中 60% 透明、其他笔选中时 30%），把视觉重心让给交易台。
- **交易台订单圆标**：`frontends/chart/src/tradeMarkerLayer.ts` 用 series primitive 在 canvas 上画
  `B/S/C/H` 圆标（文字在圆内），规格由 `frontends/chart/src/tradeMarkers.ts` 纯函数生成：多单绿色 B
  在 K 线下方、空单红色 S 在上方，平仓 C 与入场同色且画在相反一侧，未平仓用琥珀色 H；
  同 bar 同侧按 stack 向外堆叠。`ChartView.setTradingOverlay` 只转发给该图层，不再混入
  `buildStrategyMarkers`；交易台按 run 的「图表」开关和当前图表标的双重过滤后再下发。
- **指标实例模型**：`frontends/chart/src/indicatorInstances.ts` 负责 `{instanceId, def, params, visible}`
  的创建、命名、参数清洗与 v1→v2 迁移；`frontends/chart/src/indicatorStudies.ts` 负责 study key、
  请求构造与 dataset 索引；`frontends/chart/src/studiesApi.ts` 是唯一 `POST /api/studies` I/O；
  `frontends/chart/src/indicatorRender.ts` 把实例 + dataset 转成 overlay/marker/缠论图层/文本读数描述；
  缠论线段逐段生成 overlay，按方向取色（up 绿 / down 玫红）。分型线段原型由
  `frontends/chart/src/fractalSegments.ts` 从 chanlun 已确认笔本地计算（连续同类分型取最低底/
  最高顶，同价取较晚），作为橙色虚线 overlay 对照，不接入正式口径。缠论中枢由
  `frontends/chart/src/chanlunLayer.ts` 按实例挂载 series primitive，
  `ChartView.syncChanlunLayers(prefix, specs)` 与 `setSupplementalReadouts` 负责 upsert 与清理；
  实例隐藏或进入回放时销毁 primitive，退出回放后按计划重建。上述模块不得
  import `chart.ts`，必须可在 Node 零依赖测试中直接运行。
  日内日线 OHLC 走 `daily_ohlc` study：`dailyOhlc.ts` 做 UTC 自然日归一、涨跌方向与
  配色纯逻辑（`isIntradayInterval` 拦截 1d 及以上），`dailyOhlcLayer.ts` 用 series
  primitive 画水平虚线；`ChartView.setDailyOhlc(bars, visible)` 只在有 dataset 且实例
  可见时绘制，回放期随其他指标一起清除。`indicatorStudies.ts` 对无 `period`/
  `atrMultiple` 参数的 study 指标回退服务端默认 `(8, 1)`，保证 key 与后端一致。
  挤压动量走 `squeeze_momentum` study：`StudyComputeSpec` / `StudyRequestSpec` 是按
  `kind` 分叉的联合类型——常规 study 用 `{kind, period, atrMultiple}`，挤压动量用
  `{kind, bbLength, bbMultiple, kcLength, kcMultiple, useTrueRange}`；`studyKey(spec)`
  按 kind 生成与 `StudySpec.key` 一致的字符串（挤压为五段参数，其余仍为
  `kind:period:atr_multiple`）。`indicatorRender.ts` 的 `squeezeRenderSpec` 是纯函数：
  输出柱体（每根 `{time, value, color}`，颜色按 Pine 四态 `val>0 ? (val>prev?亮绿:深绿)
  : (val<prev?红:暗红)`，首根 prev=0）、逐根状态圆点（三态配色与短名）和预格式化
  「动量」读数；`ChartView.setSqueezeMomentum(visible, bars, stateMarkers)` 只在独立副图
  渲染。副图排布由 `ChartView.applySubPaneLayout` 统一管理：固定顺序成交量 pane 1 →
  挤压动量 pane 2（单独可见时占 pane 1），组合变化才整组移除重建（不依赖显式
  `removePane`，空 pane 自动回收），数据更新只就地 `setData`。零轴圆点挂在一条全 0 的
  不可见 `LineSeries` 上，`position: "aboveBar"` 因此落在零轴而不是柱顶。
- **study 窗口一致性**：`applyChart(data, rerun, query)` 携带产生该 chart 的 `ChartQuery`，
  同一 query 原样发给 `/api/studies`；响应 `window` 必须与 chart 的
  `bars[0].time / bars[-1].time / bars.length` 一致，否则丢弃。窗口变化清空旧 dataset；
  只有 `period`/`atrMultiple` 变化才重新请求，`lineWidth` / `lineCount` / `showBreaks` /
  `showBi` / `showSegments` / `showZhongshu` / `showSignals` / `showDivergence` 纯展示。
- **图例读数**：右上角读数条只保留标的/周期 + OHLC + 涨跌幅/振幅（`(C-O)/O`、`(H-L)/O`，
  基于开盘价，两位小数）。指标实时值不再进入读数条，而是按 `instanceId` 聚合到左侧
  对应图例行：连续线取该时点之前最近值，Zigzag 取最近折点并带 HH/HL 标签，趋势通道
  当前下沿/上沿各一条，缠论为最近笔方向与幅度、线段方向与笔数、中枢区间与最近信号
  （`ReadoutPoint.text` 预格式化文本），成交量显示 Vol。值随十字光标刷新，移出后回到最新一根；
  纯逻辑在 `indicatorReadouts.ts`，格式化为价格/成交量后再写回 DOM。
- **绘图子系统**：数据模型只有 `{ id, tool, points: [{ time, price }] }`，锚点存绝对时间
  与价格，缩放/平移/价格轴缩放都由 primitive 重绘时实时换算；右侧留白区没有时间刻度，
  `ChartView.timeToXExtrapolated` / `timeAtXExtrapolated` 负责把任意时间与横坐标互转，
  保证画在空白区的点也能持久化并在刷新后落回同一时间。
  `timeAxis.ts` 的纯函数 `mapTimeToX` 承担「时间 → 横坐标」：命中已有 K 线时直接用该
  K 线坐标；未命中时二分查找所属 K 线（最后一个 `time <= 目标`），以它的**整数**坐标为
  基准，把不足一根的偏移按周期步长折算成像素；早于首根 / 晚于末根以首/末根为参考外推。
  不能把小数逻辑索引交给 lightweight-charts 的 `logicalToCoordinate` —— 它对非整数索引
  直接返回 0，会把 5m 锚点在大周期上画到最左侧（水平射线退化成贯穿全图的水平线）。
  `drawingLayer.ts` 用 Liang–Barsky 把无限线/射线裁剪到主图矩形，矩形按四条边绘制；
  命中检测与渲染共用 `drawingSegments`，避免两套几何逻辑漂移。
  `drawingController.ts` 的交互状态机：工具模式用透明捕获层（与区间框选一致）接管
  点击和移动，按 `DrawingToolSpec.points`（1 / 2 / 3）泛化落点：已落点在 `pending` 里累积，
  移动时把 `pending + 光标` 合成草稿，达到 `points` 立即提交，`spec.hints[已落点数]` 驱动分步提示；
  不能再用「draft 是否为空」判断阶段，否则三点工具第二次单击会被当成提交。
  光标模式在 `#chart` 捕获阶段先做命中检测，命中则 `stopPropagation` 阻止图表平移并进入拖动，
  未命中则放行给 lightweight-charts；仓位工具额外把两个盒体区域都算作命中，便于整块拖动。
  选中后显示锚点手柄，支持拖动锚点、整体平移、Delete/Backspace 删除；
  绘图按 `drawingScopeKey`（market:symbol）分 key 存在 `cpr.drawings.v2:` 下，
  同一标的全部周期共享；每张图带 `visibleIntervals: Interval[] | null`
  （null = 全部），渲染与命中检测按当前周期过滤，切周期不再换绘图文档。
  v1 的 `cpr.drawings.v1:market:symbol:interval` 在首次读取该标的时懒迁移：
  合并各周期数据、按 id 去重、统一置为全部周期可见，写入 v2 成功后再删除旧 key；
  写入失败时保留旧 key，下次重试。
- **做多 / 做空仓位工具**（对齐 TradingView Long/Short Position）：三锚点
  `[入场, 止盈, 止损]`，第一次单击定入场价与左边界、第二次定止盈价与右边界、第三次定止损价。
  止损只存价位，`normalizeDrawingPoints` 把它的 `time` 强制对齐止盈锚点：拖动止盈改变右边界时
  止损必须跟随，否则盒子会歪；落点、拖动、`parseDrawing` 读取旧数据三条路径都要归一化，
  归一化函数返回新数组，原地版本 `normalizeDrawing` 仅供拖动使用，避免索引别名互相污染。
  `positionTool.ts` 只做纯计算：盈亏点数取绝对值，百分比 `(价位 − 入场) / 入场` 带符号
  （做空止盈为负是事实，不按工具方向翻符号），盈亏比 `reward / risk`，`risk === 0` 时为 null；
  标签为「止盈 价 (+x.xx%)」「止损 价 (-x.xx%)」「入场 价」「盈亏比 x.xx」。
  `drawings.ts` 的 `positionGeometry` 由入场/止盈画左右边界、止损只提供纵坐标，
  产出止盈区与止损区两个 `ScreenRect`；`drawingSegments` 输出上下边界、左右竖边与一条
  `dashed: true` 的入场线，`ScreenSegment.dashed` 让渲染层分段切换虚线，命中检测忽略该字段；
  只有两个锚点时退化为「入场 → 光标」引导线，保证预览有反馈。
  `drawingLayer.ts` 绿填止盈区、红填止损区；止盈/止损标签右对齐贴在各自区间的垂直中心，
  区间过窄时移到线外，入场与盈亏比合成一张两行标签贴在入场线上方，全部标签按画布边界夹取。
- **测量工具**：`measure` 是两点矩形工具，交互与线段/矩形一致——第一次单击定起点、
  移动鼠标实时预览、第二次单击完成，不引入单独的拖动手势。提交后按普通绘图保存，
  可继续选中、拖动锚点或整体平移、删除。`measure.ts` 的纯函数负责统计与格式化：
  根数 = `round(|Δtime| / intervalSeconds)`，时长为「天/小时/分/秒」两级精度，
  价差带符号、百分比以起点价为基准；`drawingLayer.ts` 按价差方向填充半透明底色，
  并在终点附近绘制两行标签（根数·时长 / 价差·百分比），靠右或靠上越界时向另一侧翻转，
  字号、内边距与线宽按像素比缩放。测量与其它绘图共用 v2 存储与「可见周期」过滤。
- **斐波那契回撤工具**：`fib-retracement` 是两点工具，第一锚点为 100%、第二锚点为 0%
  （与 TradingView 约定一致），因此先点高或先点低都不需要额外方向开关。`fib.ts` 只做纯计算：
  七档比例 `0/0.236/0.382/0.5/0.618/0.786/1` 的价格按 `end + (start − end) × ratio` 插值，
  `0.382/0.5/0.618` 标记为关键位；比例文案 0/1 不带小数，其余去掉末尾 0。
  `drawings.ts` 的 `fibGeometry` 把价格比例同步映射到两锚点的屏幕 y，`drawingSegments`
  从左侧锚点时间向右延伸到视口边缘输出七条水平线（关键位线宽 2、边缘位 1.4、辅助位 1，
  并通过 `ScreenSegment.color` 按级别着色），再加一条 `dashed` 测量腿；两锚点同价时只保留
  测量腿，避免七条线完全重合。`drawingLayer.ts` 在 0.5–0.618 之间填 10% 琥珀色黄金区间，
  右缘绘制「比例 + 价格」胶囊；未选中且标签互相遮挡时按「关键位 → 0/1 → 隐藏」降级，
  选中态始终全量（`fibChipPlan`）。渲染层对非草稿的 `ScreenSegment.color` 优先于选中色，
  保证选中时仍能看出关键位层级。
- **可见周期 UI**：选中绘图时在图表底部显示 `#drawing-visibility` 胶囊面板，
  含「全部」与 1m/5m/15m/1h/4h/1d 多选芯片；当前周期用虚线描边标识。
  取消当前周期时该绘图立即从画布隐藏但面板保留，便于重新勾选；切换周期时若选中绘图
  在新周期不可见，则清除选中并隐藏面板。至少保留一个周期，六项全选折叠回 null。
- **绘图栏布局**：工具栏放在 `.workspace` 左侧的独立 rail 中（与右侧图标栏同宽），
  `.chart-wrap` 用 `padding-left: var(--rail-width)` 让出空间，因此不会与左上角图例/指标
  行重叠；窄高度时 rail 内部滚动，不改变图表宽度。
- **页面内确认框**：`frontends/chart/src/confirmDialog.ts` 基于现有 `.modal` 设计，Promise 化暴露
  `open({title, message, confirmLabel})`；默认聚焦「取消」，Esc/遮罩取消，关闭后归还焦点。
  绘图控制器通过注入的 `confirm` 回调调用它，禁止在业务代码里直接使用原生 `confirm`；
  弹窗打开时控制器忽略 Delete/Esc 等快捷键。
- **OHLC 磁吸**：默认开启，绘图栏磁吸按钮切换，偏好存 `cpr.drawing-magnet.v1`。
  预览、落点、拖动都先经过 `ChartView.snapDrawingPoint`：把 x 换成逻辑索引并四舍五入到
  最近 K 线，横向需在 K 线中心 `max(6, barSpacing/2)` 像素内；再在 O/H/L/C 中找与鼠标 y
  最近且不超过 8px 的价位。命中返回 `{ time: bar.time, price: 关键价 }`，否则回退自由落点；
  右侧留白区没有 K 线，不会误吸附到最后一根。
- `frontends/chart/src/patternLayer.ts` 封装形态叠加：区间高亮 primitive、颈线/轨道 LineSeries、
  跳转逻辑。`chart.ts` 只负责合并 markers 与转发 `focusPattern`。
- `frontends/chart/src/main.ts` 只做组合根：从 `elements.ts` 取页面元素、组装控制器并转接 DOM 事件，
  不持有行情加载、指标或策略实现。
- **前端运行态分层（2026-12-15）**：
  - `elements.ts` 集中声明页面元素选择器（`queryAppElements`），缺失立即抛出可读错误。
  - `activeChartSession.ts` 持有活动面板的 `view/instrument/interval/data` 上下文，禁止散落全局别名。
  - `panePresenter.ts` 只应用单个面板的数据、指标与 study；`activeViewSync.ts` 在活动面板
    数据变化时统一刷新头部、形态清单、趋势速度、图例与策略，二者分开避免重复编排。
  - `requestGuard.ts` 的 `LatestRequest` 统一作废旧异步请求；`chartController.ts` 管时间/趋势
    加载、刷新、加载更多、形态重载、模式切换、趋势参数防抖与 `loadContextWindow`。
  - `chartModeUi.ts` 管时间/趋势模式头部、状态栏、趋势输入、容器显隐与懒创建 `TrendChartView`。
  - `indicatorController.ts` 管指标实例增删改、持久化、study 请求/缓存/竞态与渲染计划，
    并通过 `onLegendChanged` 通知；`legendView.ts` 渲染图例行并写回实时读数。
  - `strategyDesk.ts` 管策略恢复/持久化、回测运行、结果抽屉、覆盖层与 `focusTrade`；
    历史定位只调用图表控制器命令，不反向直接加载。
  - 依赖规则：每个状态只有一个写入者；控制器之间只通过构造注入的回调协作，禁止新增
    全局 `AppContext` 或让控制器互相 import 内部状态；`ChartController` 不直接操作 DOM、
    结果面板或图例。
- `frontends/chart/src/prefs.ts` 只负责 localStorage 读写与校验：symbol/interval 偏好、按
  `symbol:interval` 分 key 的时间轴视图（`barSpacing` + `rightOffset`）、
  指标工作区 `cpr.indicators.v2` 与策略工作区 `cpr.strategies.v1`。读取失败的
  缓存一律当作不存在，写入失败（隐私模式/配额）静默忽略，不影响主流程。
- **指标/策略工作区持久化**：只存配置，不存回测结果。指标按顺序保存
  `{instanceId, defId, params, visible}`，同类型可多条；从未保存用默认集合、保存过则严格
  按用户选择（含空集合）恢复。旧 `cpr.indicators.v1` 的 `{id, params, visible}` 懒迁移：
  分配 `instanceId`、未知类型丢弃、单例去重、参数按当前目录补默认/夹取，写入 v2 成功后再
  删除 v1。策略保存
  `{selectedId, strategies: [...]}`，恢复后按当前 symbol/interval 重跑，Holdout 仍由
  `rerunStrategies` 拦截为「不自动重跑」。策略目录是后端异步返回的，恢复必须等目录就绪，
  且在目录返回前禁止写策略缓存，避免启动竞态用空列表覆盖旧配置；参数按当前目录
  补默认、夹取范围、int 取整，未知 id 丢弃。指标目录是静态的，可同步恢复。
- 时间轴视图只由用户手势驱动落盘：`wheel` / `pointerup` / 点击形态跳转后 250ms 防抖写入，
  `pagehide` 时补写。`setData`、`fitContent` 是程序行为，不写缓存，避免中途状态覆盖用户选择。
- 加载数据时：有缓存就 `applyOptions({barSpacing})` + `scrollToPosition(rightOffset, false)`
  恢复，没有才 `fitContent()`；换 symbol/interval 前先把旧 key 的待写视图落盘。
- **同一标的切换周期沿用当前视野**，不读目标周期缓存、也不 `fitContent()`：
  `barSpacing` 保持不变；右边缘落在 K 线范围内时按时间锚定，滚动位置 =
  `(旧右边缘时间 − 新周期最后一根时间) / 新周期步长`；右边缘落在右侧留白区时按根数保留留白
  （留白不是时间，按时间换算会在更细周期上放大成十几小时的空屏）。只有换 symbol、
  首次加载、同周期重载才走「按 key 恢复缓存 / fitContent」。
- **`scrollPosition()` 的符号容易搞反**：正值是最后一根 K 线右侧的留白，负值才是向历史回看。
  从「离最新有多远」换算滚动位置时要取负号，否则切周期会跳到最新 K 线右侧。
- **位置不能用 `applyOptions({rightOffset})` 恢复**：那会连带改写时间轴的配置项
  `rightOffset`（默认 4），此后 `fitContent()` 的留白计算和「回到最新」的目标都会被
  污染成历史位置，表现为切周期后点「回到最新」没反应。运行时位置只走 `scrollToPosition`。
- 叠加 series（AlphaTrend / Zigzag / 颈线 / 上轨 / 下轨）不设 `title`：LWC 会把 title 画成
  价格轴内侧的名称标签，和底部图例重复；`lastValueVisible: false` 只关掉价格标签，关不掉名称标签。
- 时间统一 `UTCTimestamp`（秒），图表按 UTC 展示，符合项目时区约定。
- 未确认折点用灰色 marker，已确认高点红色、低点绿色；图例注明。
- 形态区间高亮用 `ISeriesPrimitive.drawBackground`，不用 DOM 覆盖层：`autoSize` 下容器尺寸
  与价格轴宽度会变，primitive 每次绘制实时取坐标，缩放/平移天然跟随。
- 骨架线用常驻 LineSeries（每个 `GuideRole` 一条），`setData([])` 清空，不反复 add/remove。
- 点击列表项跳转只横向滚动、不改缩放：`timeToIndex` 求形态中心，按
  `timeScale().width() / barSpacing` 换算成 `rightOffset` 后 `scrollToPosition`。
  不用 `setVisibleLogicalRange` / `setVisibleRange`，二者都会按区间重算 `barSpacing`，
  破坏用户当前的坐标精度（形态宽于视口时居中显示，两侧裁剪）。居中目标还要
  `Math.min(centered, rightOffset)`，避免把视口推到最新 K 线右侧留下空白。
- 右下角「回到最新」按钮：`scrollToPosition(options().rightOffset, false)` 瞬时跳回，
  不用 `scrollToRealTime()`（它走 400ms 动画，且末帧不会精确落在目标位置）。
  按钮位置按 `priceScale('right').width()` 与 `timeScale().height()` 动态计算，
  尺寸变化时重算；最新 K 线在视口内（`getVisibleLogicalRange().to >= 最后一根索引`）
  时隐藏，点击跳转后立即落盘。
- **价格轴十字光标提示**：`frontends/chart/src/priceAxisTip.ts` 用 DOM 叠加层跟随鼠标纵向位置，
  显示鼠标所在行的价格与相对最新收盘价的涨跌幅（两位小数、带符号）。LWC 自带水平标签
  只能显示价格，因此关闭 `crosshair.horzLine.labelVisible`，垂直时间标签保留；价格文本
  复用 `series.priceFormatter()` 与轴刻度保持相同小数位；提示条宽度随
  `priceScale('right').width()` 同步，鼠标移出图表或落在副图（`paneIndex !== 0`）时隐藏，
  纵向位置夹在第一副图高度内避免溢出。
- **图表右键菜单**：`frontends/chart/src/chartContextMenu.ts` 在 `#chart` 的 `contextmenu` 事件上打开；
  价格用 `series.coordinateToPrice` 且限定 pane 0 的高度，时间用
  `timeScale().coordinateToTime` 且限定时间轴宽度，换算失败时对应项禁用并显示「—」；
  菜单同时展示待复制值，点击后复制并关闭，点击空白、滚轮、Esc 或图表重新加载数据都会关闭，
  靠近视口边缘时向左/上翻转。剪贴板统一走 `frontends/chart/src/clipboard.ts`（Clipboard API 失败退回
  `execCommand`），结果用 toast 提示；时间的复制格式与图例读数一致：`YYYY-MM-DD HH:MM UTC`。
- **价格精度动态化**：`frontends/chart/src/priceFormat.ts` 的 `inferPricePrecision` 取最近 200 根
  OHLC 的最大小数位（单根价格可能恰好以 0 结尾，不能只看最后一根），上限 8（LWC
  `priceFormat.precision` 的上限）。`ChartView.render` 把它写入蜡烛系列的
  `{ precision, minMove: 10^-precision }`；价格轴与 `priceFormatter()`（轴提示、右键菜单）
  自动跟随，图例读数用 `formatPrice(value, digits)` 固定同样位数。跨周期选区摘要与
  Zigzag 结构导出复用 `ChartView.pricePrecision()`，避免复制值被截断。
- **研究页是策略研究台**：表格列 = 策略 / 状态 / Tier / n / 均值R / 胜率 / 尝试 / 数据窗口；
  状态标签由后端推导，前端只渲染；选中后右侧详情可内联跑 `POST /api/backtest`（segment=full，不写台账）。
  已删除逐笔样本浏览器与 `researchApi.ts` / `sampleChart.ts`。
- **侧栏为右侧图标栏驱动的四面板**：`自选 / 行情概览 / 趋势速度 / 形态` 互斥切换，默认收起；
  策略回测结果仍在图下方抽屉展示。自选列表点击行切换 symbol、不关闭面板；
  行内 `×` 移除并写回 localStorage；行情按 60 秒 TTL 缓存，4 路并发拉取。
  图表页不再展示「信号（Setup / 假设）」列表，也不再画信号 marker（2026-11-02 移除，
  `analysis/signal_scan.py` 一并删除）。
- 行情概览是 symbol 级事实面板：固定 1d/4h/1h/15m/5m 五行，每行独立 as-of；只展示
  bar/AlphaTrend/EMA200/zigzag/形态/关键位，不展示 action、理由、情景或“胜率/置信度”。
- 面板顶部新增跨周期关键位表：平铺行，列 = 价格 / 周期 / 类型 / 来源 / 距现价 / 形成时间 /
  突破时间；参考价取 5m as-of 收盘价；空表显示「无」，不合并同价共振。
- 关键位表表头支持点击排序：`overviewModel.ts` 的 `toggleKeyLevelSort` / `sortKeyLevelRows`
  为纯函数（Node 测试覆盖），默认保持后端顺序；点击同一列升序/降序切换，换列回到升序；
  空值（无距离/形成时间/突破时间）无论升降序都排在最后；周期按 5m→15m→1h→4h→1d、
  类型按 支撑→潜在支撑→阻力→潜在阻力、来源按 Zigzag折点→AlphaValue→EMA200 排序。
- 概览请求与 `fetchChart` 独立；打开面板或切换 symbol/market 时刷新，切换图表周期不请求。
  单周期失败只把该行置为错误态，不影响其他行和图表。
- 概览必须显式展示每行 as-of、数据质量与 stale/warning；没有关键位/形态时显示“无/—”，
  不要用默认值填充。
- 形态列表仍展示 `/api/chart` 的 confirmed + forming；它是“结构图”，不是交易建议。
  概览只引用快照中的 confirmed 形态数量，不把 `score` 当胜率。
- 收敛监控是「筛选栏 + 按 symbol 分组的可展开表格」：`convergenceModel.ts` 负责
  `ConvergenceFilter` 默认值（状态监控中 / 级别全部 / 周期全部 / 处置全部 / 非仅关注 / 空搜索）、
  `filterCandidates`、`symbolGroupKey` / `groupCandidates`（按 `market:symbol` 分桶，spot/usdm
  不合并；组内周期按 `INTERVAL_DISPLAY_ORDER` 1d→4h→1h→30m→15m→5m 排序，未知周期字典序附后；
  同周期并存多条结构时未终结的排前、再按综合排序；代表候选取组内 `compareCandidates` 第一）、
  `toggleConvergenceSort` / `sortGroups`（按代表候选比较，显式列只看代表候选 + id 兜底）、
  `buildDetailView` 与 `buildCandidatesQuery`（仅状态筛选映射到服务端 `activeOnly / states / limit`，
  其余筛选、分组与排序在本地完成），由 Node 测试覆盖；`convergencePanel.ts` 只做 DOM 与交互：
  按分组键复用 `<tr>`（`data-group-key`，`data-id` = 代表候选 id），保留展开分组、选中 tab 与焦点；
  筛选/刷新后分组不可见则折叠，选中候选不在组内（或不在筛选结果内）则回落到代表候选；
  单行手风琴详情（`tr.convergence-detail-row`，id `convergence-detail-<domToken(groupKey)>`，
  `colspan=7`），整行点击与行尾按钮（`aria-expanded` / `aria-controls`）等价；详情内是周期 tab 栏
  （`.convergence-tabs[role=tablist]` + `.convergence-tab[role=tab]`，DOM id 与 `data-focus-key`
  按候选 id 生成 `convergence-tab-<token>-<candidateId>` / `tab:<groupKey>:<candidateId>`，
  同周期并存时 label 加序号 `1h·1`）+ 单个 `role=tabpanel` 面板；tab 点击/方向键/Home/End 切换
  时用 `focusOverride` 把焦点落到新选中 tab 并整块重绘详情（不发请求）；「在图表查看 / 关注 /
  已处理 / 忽略」作用于当前选中 tab 候选，关注 / 处置成功后只更新本地候选后重渲染；
  视觉状态（state、is-favorite、is-expanded、new / breakout 闪烁）用 `classList` 逐类切换，
  禁止整串覆盖 `className`。样式 `.side-drawer.convergence-active` 宽 520px，
  表格 `table-layout: fixed`、单元格 `vertical-align: middle`、表头 sticky；symbol 单元格两行
  （`.convergence-symbol-line` / `.convergence-symbol-meta` + `.convergence-interval-chip[.is-active]`），
  tab 含 `.convergence-tab-dot.<state>` 状态色点与 `.convergence-tab-level`。

### 多图工作区（2026-12-02）

- `frontends/chart/src/layout.ts` 只放纯布局模型：布局 ID、单元格数量、默认周期阶梯。
  布局切换、slot 复用、新面板默认周期都走纯函数，由 Node 测试脚本覆盖。
- `frontends/chart/src/chartSync.ts` 只放跨周期时间换算：logical index → 时间窗口、时间 → 最近 K 线。
  时间轴联动必须按时间窗口同步，禁止直接复制 logical range；右侧留白不参与同步。
- `frontends/chart/src/studyWorkspace.ts` 放 `StudyWorkspace` 类型与 `chartScopeKey` / `chartFrameKey`
  纯函数；每个面板持有一份，`IndicatorController.syncStudies(pane, data, query)` 只更新该面板。
- `frontends/chart/src/chartWorkspace.ts` 负责面板 DOM、`ChartView` 实例、布局、活动面板与联动；
  不负责行情加载、指标计算、策略回测与侧栏渲染。它通过回调把「面板创建 / 周期变更 /
  活动面板变更 / 读数」交给组合根（`main.ts`）注入的处理器，避免业务逻辑进入布局层。
- `ChartView` 必须支持多实例：新增 `dispose()`、`viewKeyNamespace`、
  `subscribeCrosshairTime` / `subscribeVisibleTimeWindow`、`setSyncedCrosshair` /
  `setVisibleTimeWindow`。程序化设置十字光标或时间范围时必须抑制回广播，防止联动死循环。
- 活动面板切换时，`ActiveChartSession` 同步活动面板的 `view/instrument/interval/data`
  上下文，`activatePane` 重挂绘图控制器、框选捕获层与共享 DOM 叠加层；
  `PanePresenter` 只更新目标面板自身状态，非活动面板的异步加载完成后不得写活动面板上下文。
- 指标工作区级：`IndicatorController.applyToPane(pane)` 与 `syncStudies` 按需更新面板；
  图例只在活动面板渲染，实时读数回调忽略非活动面板。
- 同一周期可能在两个面板出现，`ChartView` 的视图 key 必须加 `pane.id` 命名空间，
  否则 `cpr.view.v1` 会互相覆盖缩放位置。
- 趋势模式、复盘模式通过 `data-focus="active"` 让活动面板临时占满网格，
  不销毁其他面板；退出后直接恢复原布局。
- 加载更多历史：`chartSync.ts` 的 `earlierHistoryStart` / `historyExtends` 负责窗口起点与
  是否真正扩展的纯判断；每次 1000 根，通过 `start` 查询向前扩展。请求期间用
  `loadingMore` 防重入，响应回来必须仍匹配 `pane.seq` 与原 `data`；首根未前移时标记
  `historyExhausted` 并禁用按钮，不能反复请求同一窗口。

## 复盘台设计（L4.9，2026-11-14）

- **后端分层**：`review/dataset.py` 只做原始 JSON → `ReviewTrade` 的纯映射与派生；
  `review/metrics.py` 只接收 DataFrame + 交易做纯函数计算；`review/annotations.py`
  只负责 append-only JSONL；`server/review.py` 负责行情加载、缓存与 FastAPI 编排。
  复盘领域包不得 import `server`，行情加载通过注入的 `bar_loader` 完成。
- **指标口径**：MAE/MFE 只用 `[opened, closed]` 内数据；展示周期只影响图，不改变指标。
  输出 `MetricsSource`：窗口内 K 线少于期望 90% 或缺出场根 → `PARTIAL`，无 K 线 → `MISSING`。
  `pnl_pct/|mae_pct|` 命名为 `mae_multiple`，禁止叫 R（无事前止损）。
- **成交覆盖**：Binance 成交流水没有 `positionId`，只能按 symbol + 时间窗口 + positionSide
  近似匹配；返回值必须带 `fill_count/fill_coverage`，UI 显示「近似匹配」，不得声称精确归属。
- **接口**：`/api/review` 只提供数据集、交易、指标、标注；K 线仍走 `/api/chart`，
  前端按交易自动选周期，加载与主图一致的 **1000 根**（窗口右端 = 出场后 40 根），
  首屏用 `focusReviewWindow` 聚焦持仓区间，其余历史供指标与结构计算。
- **前端模式**：复盘模式复用主图与 `ChartView`，通过 `workspace.review-mode` 改变
  左/右留白，左侧队列、右侧详情；进入时只关闭策略抽屉与侧栏，**保留主图绘图栏、
  Alpha/Zigzag/SMC、技术指标与「指标」按钮**，复盘图应能直接复用主图分析能力。
  绘图工具或区间框选激活时复盘快捷键让位（捕获阶段先判断），策略回测在复盘模式禁用。
  复盘叠加层用 `reviewLayer.ts` 的 `ISeriesPrimitive`（背景持仓带 + 前景入/出场、
  MAE/MFE 线与标签），不能用 DOM 覆盖层；`ChartView.render` 会清空叠加层，选笔后重设。
- **状态**：队列/筛选/排序/画像筛选放内存并在变化时写 localStorage；当前交易写
  `#review/{dataset}/{trade_id}`；标注走 `POST /api/review/.../annotations`，输入防抖 500ms，
  过程判断与「已复盘」分开保存，避免把「标记看过」误当成「判断正确」。
- **键盘**：只在复盘模式且焦点不在输入控件时接管 `J/K/Shift+J/K/Enter/1/2/3/F/Esc`；
  绘图控制器进入复盘时 `setEnabled(false)`，退出时恢复。
- **测试**：dataset 映射、并发敞口、分位、成交覆盖、标注最新值、指标多空/部分覆盖/
  缺失、API 的 404/422 与依赖注入均需单测；前端用 `tsc --noEmit` + `vite build` 验证。

## 研究台账与研究页设计

### 证据层

- `core/evidence_tier.py` 是叶子模块，只放 `EvidenceTier`；`analysis/` 与 `evaluation/`
  都 import 它，避免把枚举绑在某一层造成循环依赖。
- `research/evidence.py` 只做数据契约与稳定序列化，不 import 行情/指标/server。
- 无基线时 `baseline_n / baseline_mean / lift / p_value / p_adjusted` 一律 None；
  `classify_tier` 遇到 `baseline_n is None` 直接 `INSUFFICIENT`，不得把“不可识别”
  降级成 `REJECTED`，也不得写 0。
- 报告只用 `save_evidence` / `load_evidence`；旧 schema 不兼容，版本不符直接报错。
- 证据文件集合是输入的一部分：`load_setup_datasets` 固定只收 1h/4h，
  防止往 `.data` 里多放一个 15m 文件就静默改写历史证据。

### 台账层

- `TrialLedger` 的 `append` 以 `trial_id = sha256(spec_hash:data_end)[:16]` 去重；
  重复写入返回 0，不抛错。
- `attempts(family)` 统计 distinct `spec_hash`，这是 FDR 的 M；重跑不增加 M。
- `guard_new_attempt` 在预算用尽时抛 `LedgerBudgetExceeded`；报告在写文件**之前**调用，
  避免产出“有证据但没记账”的状态。
- 台账只追加；读取坏行直接抛错，不跳过。

### 生成器

- `HypothesisSpec` 只允许声明式参数：`SPEC_PARAMS` 固定键集合，多一个少一个都抛错；
  `spec_hash` 由 `to_dict()` 的规范 JSON 决定。
- `enumerate_specs` 只做笛卡尔积与结构自洽过滤；`apply_priors` 只看成本与参数，
  不看收益；`plan_batch` 只做台账去重、近邻、批次上限。
- `generated_report` 只在 discovery 窗口（前 70%）跑，Tier 上限是 `C`，理由必须写明
  “未进入 holdout”；这些记录只用于排序，不能生成 live 卡。

### 逐笔样本

- 报告在写证据的同一次运行里写样本，避免“证据有、样本无”的漂移；文件整体覆写，
  不做追加。
- setup 的 `bars_held` 是 `exit_index - confirm_index`，不是 `segment_bars`：
  后者是到下一个折点的距离，会让界面显示“持有 114 根、6 小时”。
- 窗口必须从 `.data` parquet 取，并且在全历史上算指标后再截窗；不能用实时接口，
  否则折点与证据不一致。按 `(symbol, interval, mtime)` 做进程内缓存。
- 样本图的默认窗口右边界要覆盖出场：`max(60, bars_held + 10)`，否则多数样本看不到出场。
- 样本图必须画 Zigzag（黄色折线 + 折点圆点），否则无法判断触发点落在哪条腿的什么位置；
  折点窗口与主图一致：高点红、低点绿、未确认灰。
- 入场之后默认加暗色遮罩（顶层 primitive），并且提供“只看入场前”开关；
  事后视角必须显式，不能让人误以为当时知道。
- 列表默认按时间倒序、按诊断视图筛选；诊断口径（方向对但亏、运气盈利）在 Python 里算，
  前端只展示计数。

### 前端研究页（已退役，2026-11-05）

- 删除 `research.html`、`audit.html`、`src/research.ts`、`src/audit.ts` 及其 API 适配层；
  Vite 只保留 `index.html` 单入口。
- 后端 `server/research.py` 与 audit 路由保留为只读 API；前端不再提供独立研究台/审计页。
- 研究入口改为图表页的指标与策略：指标行支持显隐、参数、移除；策略回测结果在图下方抽屉。
- 策略结果抽屉的「研究记录」页签只读 `/api/research/trials`，按当前族过滤；展示本次口径、
  Holdout 预算进度与历史记录，不写文件。
- full/train 不写台账，只有 holdout 写；台账写入成功后前端重新拉取历史。
- EMA/成交量由前端从已加载 K 线计算，只用于图表展示；策略回测仍走 `/api/backtest`。

### 跨周期观察（2026-11-05）

- `rangeSelection.ts`：两次单击定二维矩形。第一次单击记录角点（时间索引 + 价格），
  移动鼠标实时预览，第二次单击确定对角并生成 `RangeSelection`；框选期间显示透明
  捕获层接管 click/pointermove，完全绕开 lightweight-charts 的指针处理，同时关闭
  主图 `handleScroll/handleScale`；结束/取消后隐藏捕获层并恢复交互。真实鼠标用
  clientX/clientY，合成 click 在 client 坐标为 0 时退回 offsetX/offsetY。
- `selectionOverlay.ts`：主图二维矩形 DOM 叠加层，按 UTC 时间 + 价格定位，宽度使用
  `barSpacing` 补齐半根 K 线；订阅时间轴可见范围/尺寸变化后重算，因此缩放/平移仍贴合。
  矩形价格范围当前只用于展示，周期选择只取时间范围。
- `selectionLayer.ts`：series primitive 绘制浮窗的全高时间选区带。
- `zigzagStructure.ts`：把已确认折点整理为 Zigzag 折线段（相邻确认折点腿，不是缠论
  线段；起止时间/价格/标签、段高/段低），只保留与选区时间相交的折线段，输出制表符
  分隔的文本供「复制 Zigzag 结构」使用。标签来自图表 API `Pivot.label`，不在前端重复计算。
- `analysis/labels.py::pivot_label`：ATR 归一化折点标签的唯一实现，snapshot 与
  `build_chart_response` 共用；high 返回 HH/LH/EQH，low 返回 HL/LL/EQL，ATR 无效返回 NA。
- `timeframeMenu.ts`：选区结束后弹出周期菜单；按目标周期预估根数，超过 4500 根禁用；
  当前周期不出现在选项中。
- `floatingChart.ts`：独立 lightweight-charts 实例；请求 `[选区起点 - 120 根, 选区终点]`
  的目标周期行情，计算后 `setVisibleRange` 锁回选区；选区过短时至少展示 6 根目标周期
  K 线。渲染 K 线、Zigzag、选区蓝带与主图已确认折点（高于/低于主图折点用红/绿虚线，
  折点时间吸附到最近的子周期 K 线）。
- `api.ts`：`ChartQuery` 增加 `end`；后端 `/api/chart` 在 `start`+`end` 时走
  `load_ohlcv_range`，按闭区间读取，最多 5000 根；超限/缺少 start/空区间返回 422。
- 测试：`tests/test_server.py` 覆盖区间读取、缺少 start、空区间、超限与上游 502；
  前端用 `tsc --noEmit` 与浏览器手动验证。

### 交易清单单笔复制（2026-11-16）

- `tradeReport.ts`：纯函数把单笔 `BacktestTrade` 连同运行上下文（策略、标的/周期、
  统计段、参数、spec hash、截断与 warnings）整理成 Markdown 文本；价格与参数保留
  原始精度，时间统一 UTC ISO。编号沿用返回交易数组的时间正序下标，与界面倒序无关。
- `numberFormat.ts`：界面与复制文本共用的 `percent` / `signedPercent`，固定两位小数。
- 交易表每行最右列「复制」按钮：点击只写剪贴板（`clipboard.ts` 的 `copyText`，带
  `execCommand` 兜底），`stopPropagation` 避免触发行点击的图表定位；按钮短暂显示
  「已复制 / 复制失败」。按钮与列宽固定，文案变长时不会引起表格列宽抖动。
- `tradeReport.test.ts`：Node 24 原生擦除 TypeScript 后直接运行的断言脚本
  （`npm --prefix web run test`），锁定字段、参数精度、UTC 与截断备注；
  不引入前端单测框架。

## CLI 设计（L5.1）

- 命令层不写业务规则；只允许 `argparse → loader → view → render`。指标、折点、
  形态、快照与统计全部调用已有模块，禁止在 CLI 里复制几何谓词或 R 计算。
- `render.py` 的函数统一返回 `str`，接收显式参数，不读全局状态、不打印；命令层
  负责写 stdout。这样终端输出可以直接在单元测试里断言，不依赖 `capsys` 的细节。
- 表格按显示宽度对齐：CJK 字符按 2 列宽计算；不引入 `rich` / `textual` 依赖，
  保证 `uv sync` 不变重。plain 终端图默认无色，避免 ANSI 破坏 AI 解析、日志重定向与
  不同终端宽度；只有可选的 plotext 后端响应 `--color auto|always|never`。
- 终端 K 线按列降采样：每列 `open=首根 open`、`close=末根 close`、`high=max`、
  `low=min`；上涨实体用 `█`、下跌实体用 `▒`、影线用 `│`，因此无色模式也能区分方向。
  折点覆盖为 `H`/`L`，价位线用 `─`，as-of 用时间轴上的 `▲` 标记；列数由 `--width`
  控制，行数由 `--height` 控制，坐标只使用显示宽度，不引入图表库。
- `--engine plotext` 是可选展示后端：`plotext` 仅在 `cli/plotext_chart.py` 内
  `importlib` 惰性导入，缺失或渲染异常时回退 plain 并把 warning 写 stderr；
  `--color auto|always|never` 只影响 plotext。JSON 与 plain 输出契约不随后端变化。
  超过 180 根自动用 `ohlc`，避免蜡烛过密；折点只显示最近 6 个已确认、价位最多 3 条。
- 时间输入默认 UTC：无时区后缀按 UTC 解释；`--tz` 只影响展示。所有窗口先对齐到
  `interval_seconds`，再交给 loader；`as_of_index` 是 `<= --at` 的最后一根已收盘 K 线。
- `--offline` 只读 `KlineStore`；在线补数据只通过 `market.quotes.load_ohlcv_range`，
  禁止 CLI 自己拼 Binance URL。`data fetch` 是唯一允许写缓存的命令。
- JSON 契约由 `cli/view.py` 的 `to_dict` 统一生成：顶层
  `{"command","ok","data","warnings"}`；所有时间同时给 `time`（epoch 秒）与
  `time_utc`（ISO 字符串）；空列表保持 `[]`，不得用 `null` 代替；禁止 NaN。
- 错误统一抛 `CliError(code, message)`；`app.main` 捕获后写 stderr 并返回退出码。
  参数错误 2、数据不可用 3、warmup 不足 4、未预期异常 1；空结果不算错误。
- `cli/triangle.py` 只做样本提取与屏障模拟：规则参数全部显式传入，默认值集中在
  `TriangleSpec`；不得读取全局缓存、不得写证据、不得调参。统计口径与
  `research/stats.py` 的均值/CI 口径保持一致。

## 测试策略

纯函数核心的测试全部手工构造 `trend / is_breakout / high / low`，覆盖：

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 多段交替，折点价格取段内极值 |
| 边界：段区间 | 极值落在突破根；下一突破根更极端但不得计入上一段 |
| 边界：并列极值 | 两根同价极值取最早一根 |
| 边界：末段 | 最后一段 `confirmed=False`，其余 `True` |
| 空值 | 空输入；全 warmup；`trend=NaN` |
| 异常 | 四个序列长度不一致抛 `ValueError` |
| 幂等 | 同一输入重复调用结果一致（纯函数） |
| 退化腿 | 多头高点低于前空头低点时原样保留 |

包装器用真实 AlphaTrend 输出做**不变式校验**（折线非空位置 = 折点位置、价格一致、方向交替、
原 DataFrame 未被写入新列），不做数值硬编码，避免测试与实现互相绑定。

L3.5 / L3.6 全部手工构造 `pivots` 与 `atr` 数组，不跑指标：

| 层 | 场景 | 用例 |
| --- | --- | --- |
| L3.5 | 正常路径 | 达标腿全部输出，`amplitude_atr` / `duration_bars` 与手算一致 |
| L3.5 | 边界：合并 | 一条不达标腿与后继合并，中间折点消失，方向仍交替 |
| L3.5 | 边界：连续小腿 | 多条连续小腿递归合并为一条，直到达标 |
| L3.5 | 边界：末腿挂起 | 末条不达标腿不输出；末条达标腿照常输出 |
| L3.5 | 边界：门槛 | `amplitude_atr` 恰好等于 `min_amplitude_atr` 时通过（闭区间） |
| L3.5 | 时点正确性 | 每条腿 `confirm_index` = 终点折点 `confirm_index`，且 `> end_index` |
| L3.5 | 空值 | 空 `pivots`、单折点、ATR 全 NaN（warmup）→ 空列表 |
| L3.5 | 异常 | `atr` 长度不足、折点未交替 → `ValueError` |
| L3.5 | 幂等 / 不变式 | 重复调用一致；首尾相接、方向交替、全部达标 |
| L3.6 | 正常路径 | `features` 长度 = 6，符号与手算一致 |
| L3.6 | 边界：符号 | `Δ` 恰好 `= ±epsilon_atr` 判为 `EH` / `EL` |
| L3.6 | 边界：窗口长度 | 腿数恰好 `leg_count` 可生成，少一条返回 `None` |
| L3.6 | 边界：窗口外折点 | 窗口首符号借用窗口外前一个同类折点算出 |
| L3.6 | 空值 | 第 2/3 腿 `retrace_ratio` 为 `None` → 返回 `None` |
| L3.6 | 时点 | `as_of_index` = 末腿 `confirm_index`；`encoder_version` 正确落值 |

> 「确认滞后」是本项目最容易被漏掉的回归点：任何新增的时点字段都要有一条
> `assert confirm_index > index` 的测试，防止未来某个改动把信息悄悄前移。

L4a 全部手工构造 `pivots / atr / close`，不跑指标：

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 7 个 kind 各 1 条命中：顶点下标、guide 端点、direction、score ∈ [0,1] |
| 头肩 | 头高不足、肩差超限、颈线倾斜超限分别拒绝；头肩底镜像 |
| 双顶/底 | 峰差超限、谷深不足、缺前置腿分别拒绝；双底镜像 |
| 三角/楔形 | 收敛不足、非单调、宽度比超限拒绝；三角与楔形互斥 |
| 状态 | 末顶点未确认 → forming；结构完成未突破 → forming；超龄未突破 → 丢弃 |
| 时点 | `confirmed_at >= 所有 confirm_index` 且 `<= settled`；突破在 `settled+1` 仍为 forming |
| 去重 | 三角窗口平移 2 折点只留 1 条；双顶平移 2 折点保留 2 条；跨类型严格包含保留主导结构，小窗口分数显著更高/confirmed 优先时才保留小窗口 |
| 噪声 | 任一腿幅度/时长不达标整窗拒绝；ATR 为 NaN 跳过 |
| 空/异常 | 空折点、2 个折点、`settled < 0` → `[]`；长度不符/未交替 → `ValueError` |
| 幂等 | 同一输入连续调用结果完全一致 |

L4c 入场变体手工构造 `PatternMatch / bars / AlphaTrend`：

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 五种模式各 1 条命中最少用例，entry_index/price 与手算一致 |
| 回抽 | 触碰颈线但收盘未回到突破方向 → 不触发；容差内触碰可触发 |
| 延续 | 有效回抽后跌破回抽低点/突破回抽高点才触发；回抽前极值不算 |
| AlphaTrend | 无反向 breakout → 不触发；有反向但未失守 alpha → 不触发 |
| 时点 | entry_index >= confirmed_at；所有判断只用已收盘 K 线 |
| 超时 | 超过 `max_retest_bars` / `max_alpha_wait_bars` → None |
| 镜像 | 双底做多的回抽/延续/AlphaTrend 方向全部镜像 |
| 空/异常 | forming、无 entry、数组长度不一致 → None / ValueError |
| 幂等 | 同一输入重复调用结果一致 |

L4c 交易计划全部手工构造 `PatternMatch / bars / atr / pivots / alpha`，不跑指标：

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 双顶做空：止损、TP1、TP2、分层成交与加权 R 与手算一致 |
| 镜像 | 双底做多：止损/目标方向、TP1 最近前高、runner 跟踪 |
| 止损选择 | 颈线+ATR 与 alpha+缓冲取较宽者，并按 `max_stop_atr` 截断 |
| 目标选择 | TP1 至少 1 ATR；TP2 取下一结构位与 1.8 ATR 的较近者；无结构时回退 ATR |
| 同根优先级 | 同根触及止损与止盈 → 止损；TP1/TP2 同根 → 两笔都成交 |
| 保本 | TP1 后止损移到入场价；runner 在保本处退出 |
| 跟踪 | 反向 is_breakout / alpha 收盘穿越 / Chandelier 三种 runner 退出 |
| 时间边界 | 下个折点 confirm 与 max_hold_bars 取较早者；超时按边界收盘 |
| 无未来数据 | 入场后确认的折点不得作为 TP1/TP2；回抽高/低点不得提前使用 |
| 空/异常 | forming 形态、无 entry、数组长度不一致、份额和不为 1 → `None` / `ValueError` |
| 幂等 | 同一输入重复模拟，成交序列与 R 完全一致 |

评估层（`evaluation/`）的口径与测试清单见 `04-evaluation.md`，本文件不重复。
其铁律：`episodes.py` / `stats.py` 不触网、不读盘，测试全部手工构造 DataFrame；
模式侧（L4a / L4b）不得 import 评估层，只能接收已算好的 Episode。

后端测试：

- `httpx.MockTransport` 校验请求路径/参数并返回构造的 K 线，覆盖非 200、非列表、短行、空数组。
- `TestClient` 覆盖 `/api/chart` 与 `/api/overview` 正常载荷、symbol 大写化、
  非法 symbol/market（422）、上游 `BinanceError` 的单周期 per-row error。
- `/api/overview` 额外断言五行固定顺序、每行 `as_of_index` 与 `quality.bars` 一致、
  单周期失败只影响该行，且响应不含 guidance/action/entry/stop/target。
- API 载荷直接与 `alpha_trend_indicator` / `zigzag_indicator` / `build_trend_channel` 结果比对，
  确认服务端没有二次实现指标；`POST /api/studies` 额外覆盖同参去重、实例 period 标签、
  通道 N 条线不影响 breaks、窗口参数校验与不修改输入 DataFrame。

前端不引入单测框架：以 `tsc --noEmit`、`vite build` 与浏览器冒烟（K 线/曲线/marker 可见、
无 console error）作为验收。纯逻辑（如 `tradeReport.ts` / `strategyMarkers.ts` /
`indicatorInstances.ts` / `indicatorStudies.ts` / `indicatorRender.ts`（含缠论渲染计划）/
`indicatorReadouts.ts` / `zigzagStructure.ts` / `fractalSegments.ts` / `markerMerge.ts` /
`sessions.ts` / `trendChannel.ts` / `trendAxis.ts` / `trendReadout.ts` 以及
`activeChartSession.ts` / `panePresenter.ts` / `activeViewSync.ts` / `requestGuard.ts` /
`chartController.ts` / `chartModeUi.ts` / `indicatorController.ts` / `legendView.ts` /
`strategyDesk.ts` / `elements.ts`）用 `npm --prefix web run test` 的零依赖 Node 断言脚本
锁定输出，不新增依赖；`frontends/chart/scripts/run-tests.mjs` 自动发现 `frontends/chart/src/*.test.ts`，
新增测试文件无需改 `frontends/chart/package.json`，失败即非零退出。

趋势 K 线前端验收额外覆盖：时间/趋势模式往返切换、序数轴刻度只显示段号、
十字光标读数、未完成段空心 + LIVE、成交量 pane、窄屏读数可见。

全部测试为内存计算，目标运行时间 < 1 秒（网络请求全部 mock）。

## 三重验证

```bash
uv run pytest
uv run pyright
uv run ruff check .
```

## 扩展点

- L4a 规则形态消费 `pivots + atr + close`，只读，不反向修改指标层；新增形态只加
  matcher 与 `PatternKind`，状态/评分/去重统一走 `_finalize`，不得各写一份时点逻辑。
- L4c 交易计划消费 `PatternMatch + bars + atr + pivots + AlphaTrend`，只读；新增出场方式只加
  `ExitSpec` 字段或一个分支，不得把结构判定塞回 `core/patterns.py`。
- L4b 相似性引擎消费 `StructureWindow`，只读；不要与 L4a 共用腿合并。
- 最小腿长 / 最小振幅过滤已落在 `legs.py`（L4b）与 `PatternSpec`（L4a），**不要**
  把可选开关塞回 `build_zigzag`。
- 编码特征增删只改 `structure.py` 并提升 `encoder_version`；不同版本的窗口与语料库严禁混用。
- 若未来增加语料库 / 回测层，按 `as_of_index` 分区与查询，不得按 `end_index`。

## 交易执行层（L6，P0）

### 设计原则

1. **不新增第二套信号实现**：运行器只调用 `strategy.signals` 与
   `engine.run_backtest`。P0 用「完整历史重放 → 取最后一根目标状态」作为执行意图，
   这是 paper 与回测一致性的唯一保证；P1 接实盘时再引入订单级执行与对账，
   但信号函数不变。
2. **账本即事实**：paper 账户没有交易所真相，账本是唯一事实来源。所有写入走
   `TradingLedger` 的单个事务；`PaperBroker` 不直接操作 SQL，只发领域意图。
3. **纯领域 + 薄适配**：`paper.py` 只做保证金、成本、持仓与盈亏计算，不读行情、
   不写文件；`runtime.py` 负责行情、回放、调度与命令；`server/trading.py` 只做
   DTO 转换与只读查询。
4. **单写者**：`trading/runner.py` 是订单/成交/持仓/权益的唯一写者；API 只写
   `accounts` 与 `commands`。SQLite 开 WAL + `busy_timeout=5000`。
5. **幂等优先**：运行按 `last_bar_time` 幂等推进；命令按 `idempotency_key` 去重；
   同一 bar 的同一方向开仓只允许一次。
6. **不引入新依赖**：账本用标准库 `sqlite3`，领域对象用 dataclass；API DTO 复用
   FastAPI 自带的 Pydantic。不引入 SQLAlchemy / ccxt（P1 接币安时再引入 ccxt）。

### 实现顺序（TDD）

| 顺序 | 模块 | 先写的测试 |
| --- | --- | --- |
| 1 | `trading/ledger.py` | 建库、账户隔离、订单/成交/持仓事务、命令幂等、重启恢复 |
| 2 | `trading/paper.py` | 开多/开空、平仓盈亏、手续费/滑点、保证金不足、最小名义价值、重复平仓 |
| 3 | `trading/runtime.py` | 回放一致性黄金测试、bar 幂等、暂停/恢复、close_all、数据缺口、运行唯一性 |
| 4 | `trading/service.py` + `server/trading.py` | 创建账户/运行、参数校验、只读接口、命令提交 |
| 5 | `cli` + `web` | 入口参数、前端纯逻辑（账户/运行/仓位格式化） |

### 回放一致性黄金测试

给定同一段已收盘 K 线：

1. 一次性跑 `strategy.signals + run_backtest`，记录成交序列（方向、入场/出场时间与价格、`ExitKind`）。
2. 从第 `warmup` 根开始，逐根截断行情并调用运行器的 `step(frame[:i+1])`，
   用内存账本与 `PaperBroker` 产出成交序列。
3. 断言：方向、入场/出场 bar 时间、止损/止盈/超时价格、平仓顺序完全一致；
   净盈亏与回测 `net` 的差异只允许来自数量取整与浮点误差。

测试不触网：行情用构造的 DataFrame；策略用测试内定义的 `Strategy` 实现，
信号与屏障显式给出；账本用 `tmp_path` 下的 SQLite 文件。

### 必须覆盖的 7 类场景

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 开多 → 止盈；开空 → 止损；信号翻空（reverse） |
| 边界条件 | 刚好达到最小名义价值；可用保证金刚好等于开仓成本；`last_bar_time` 边界 |
| 隔离机制 | 两个模拟账户同标的同方向，持仓与余额互不影响 |
| 事务一致性 | 开仓事务中任一步失败，账户余额、订单、成交、持仓全部回滚 |
| 优先级 | 同一 bar 同时触及止损与止盈，按止损；同一账户同标的第二个 run 被拒绝 |
| 幂等性 | 同一 bar 重复 `step` 不产生新成交；重复命令不重复执行 |
| 空值/零值 | 空账户、无持仓、空订单列表、零成交返回空数组而非错误 |

### 错误与日志

- 领域错误统一 `TradingError(code, message)`；API 映射 422/404/409；
  运行器捕获单 run 异常，写 `last_error` 并继续其它 run，不终止进程。
- 行情缺口/未收盘：跳过本轮并保留 `last_bar_time`，下一 tick 重试；
  连续失败超过阈值才把 run 置 `error`。
- 拒单原因写入 `orders.reason`（保证金不足、最小名义价值、数量取整为零、账户归档等），
  不静默丢弃。

### P0 边界

- paper 采用 1x、全仓式可用保证金（`available = balance - Σmargin`），不模拟资金费与强平；
- 只产生市价单，成交价 = 参考价 × (1 ± slippage)，手续费按成交名义价值单边计；
- 只运行 `requires_htf=False` 的策略；HTF 与限价成交在 P1；
- 运行器每轮用完整缓存历史（上限 `max_bars`）重放，保证与回测同源；
  `max_bars` 不足时拒绝创建 run，避免 warmup 不足导致信号漂移。

## 周期清单与月线缓存（2026-11-25）

- `src/chart_pattern_recognition/core/intervals.py::SUPPORTED_INTERVALS` 是后端唯一周期清单，
  与 Binance 对齐：1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w/1M；前端
  `frontends/chart/src/timeframes.ts::INTERVALS` 必须同步。
- 固定周期用 `interval_seconds`；`1M` 是日历月，禁止用固定秒数。未收盘过滤、
  缺口检测、分页、窗口平移与运行时推进统一使用 `bar_open` / `next_open` /
  `bar_close` / `shift_open` / `bars_between`；复盘窗口、趋势 K 线段时长与 CLI
  时间窗口（`TimeRange` / `EpisodeRange` 直接保存 interval）同样必须走这组函数。
- 缓存按 `{market}/{symbol}_{interval_slug}.parquet` 分文件，bar 以交易所 `openTime`
  存储；月线不会与日线/周线共用文件。缺口判断比较相邻 open 是否等于
  `next_open(interval, prev)`，因此 28/30/31 天的月份不会被误报缺口。
- **月线缓存 slug**：`core/instruments.py::interval_slug` 把 `1M` 写成 `1month`，
  `interval_from_slug` 负责还原。macOS 默认大小写不敏感，`1m` 与 `1M` 会落到同一个
  `BTCUSDT_1m.parquet`，同一文件混入分钟线与月线后所有读取都会错乱；因此
  `kline_cache_path`、`KlineStore._path`、CLI 缓存盘点与 `evaluation/corpus.py`
  glob 必须统一走 slug，禁止手写 `{symbol}_{interval}.parquet`。
- 月线长度变化只影响**时间轴语义**，不影响 parquet 结构：每根 bar 仍是一行、
  `time` 仍是该月 1 日 00:00 UTC 的 openTime。缓存层不做定长切片，也不按
  “月=30 天”推算下一根；任何需要相邻关系的计算都必须用日历函数。
- 前端 `intervalSeconds("1M")` 仅用于 UI 估算/间距（31 天近似）；真实边界以交易所
  openTime 与后端日历函数为准。
- 前端所有周期下拉（顶栏、浮窗、交易台、复盘）都由 `INTERVALS` 派生；复盘额外提供
  「自动周期」，自动阶梯固定为 5m/15m/1h/4h，显式选择时按 `INTERVALS` 顺序向更粗周期回退。
- 交易台允许全部 `SUPPORTED_INTERVALS`；研究/回测仍以策略 `intervals` 为证据范围，
  两者解耦。
