# 94. `smc_zigzag_sweep_choch` 策略设计与前端使用说明

定位：把「双层价格 ZigZag 匹配等高点/等低点流动性池 → 扫流动性 → CHoCH 位移破坏结构 →
回踩 FVG 区（可选与 OB 重合）或回踩被跌破/升破的 CHoCH 参考位（支撑阻力转换）→ 顺势反转入场」
写成 Python 研究策略，直接挂在现有前端策略菜单中。
**这是研究展示工具，不是已通过 holdout 预注册的 Tier A/B 证据**；默认参数只用于前端开箱观察，不含收益承诺。

## 1. 为什么用 ZigZag，又不只靠 ZigZag

- 外层价格 ZigZag（`analysis/price_zigzag.detect_price_zigzag`，`k=zigzag_k`，收盘价回撤确认、ATR 尺度）
  给出主波段高点/低点，用于：
  - 取最近两个已确认同类主折点，判断是否为等高点（空头池）/ 等低点（多头池），价差不超过
    `eq_tolerance_atr × ATR`，间隔不少于 `min_separation_bars` 根，中间外层反向折点的回调幅度
    不少于 `min_pullback_atr × ATR`；
  - 在 `target_rule=0`（pool）时充当对侧目标流动性池。
- 内层价格 ZigZag（`k=inner_k`，默认比外层小）负责寻找冲刺前最后一个 Higher Low（空头 CHoCH 参考位）
  或 Lower High（多头 CHoCH 参考位）。要求：
  - 折点形成于第二个池折点之后、扫盘极值根之前（严格早于极值根），且确认时间 `confirm_index < t`；
  - 连续阶梯规则：从外层中间折点 `fallback_level` 出发，按形成顺序比较同类内层折点，只有相对前一个同类
    内层折点抬高（空，HL）/降低（多，LH）才更新最佳参考位，遇到反向破坏阶梯的折点则不更新（`prev_price` 仍随该折点推进）；
  - 若回调太浅没有合格内层阶梯折点，回退使用两个池折点之间的外层回调折点。
  - 明确禁止把扫盘后下跌途中形成的新低点当作 CHoCH 前的 Higher Low。
- ZigZag 顶点丢掉了内部 K 线细节，因此 FVG、OB、收盘失效和 RSI 全部回到原始 OHLC 序列提取。

## 2. 状态机（多空各一份，互不影响；同根冲突整根放弃）

`SetupStage`: `IDLE → SWEPT → RETEST → IDLE`。

1. `IDLE`（监控池与首次扫盘）：
   - 只使用 `confirm_index <= t` 的外层折点。当前最近一对同类外层折点 `(P_a, P_b)` 满足容差、间隔、回调深度
     且未被使用过，在 bar `t` 出现 `high[t] > max(P_a,P_b)`（空）/ `low[t] < min(P_a,P_b)`（多）时进入 `SWEPT`。
   - 进入 `SWEPT` 即把该折点对记为已消耗；同一池后续无论成败都不会二次武装。
2. `SWEPT`（追踪扫盘极值，等待 CHoCH）：
   - 持续更新扫盘方向的 running 极值（空单取最高 `high` 及首次到达根 `s_extreme_index`；多单取最低 `low` 及根）。
   - `t - sweep_start > max_choch_bars` 超时作废。
   - CHoCH 条件（收盘确认）：
     - `close[t]` 向交易方向穿越参考位 `level`（空 `close[t] < level`，多 `close[t] > level`）；
     - 从扫盘极值到 `close[t]` 的顺向位移 ≥ `min_drop_atr × ATR[t]`；
     - 要求 `t > sweep_start`，不在扫盘当根同时确认扫盘与 CHoCH（避免单根 OHLC 顺序歧义）。
   - 注意：若 `level` 位于等高点池线内侧（Higher Low 高于回调低点但低于前高），收盘跌破 `level` 时已自然收回
     池线下方，因此不需要再单独加一层「先收回区间」的同义过滤。
3. `RETEST`（CHoCH 确认后等待回踩；破位点区与 FVG 区并行生效、各自独立失效）：
   - **破位点区（支撑阻力转换，`sr_retest=1` 默认开启）**：CHoCH 参考位 `level`（刚被收盘跌破的低点 /
     升破的高点）本身就是第一个回踩候选区。从 `t > choch_index` 起可被触碰（空 `high[t] >= level`、
     多 `low[t] <= level`），无需等待 FVG。
     - 失效：收盘回到 `level` 另一侧（空 `close > level`、多 `close < level`，破位失败被收回）；
     - 超时：`t - choch_index > max_retest_bars`；
     - `sr_retest=0` 时该区整体不存在（等价旧版仅 FVG 回踩，用于消融对比）。
   - **FVG 区**（`[choch_index, choch_index + fvg_bars]` 收集）：
     - 在 `bar u` 只考虑 `fvg.formed_index >= max(choch_index, s_extreme_index + 1)` 且 `fvg.formed_index <= u`、
       方向一致且 `u < fvg.expires_index`（尚未收盘击穿 FVG 远端、未超龄）的 FVG。只认 CHoCH 确认根或之后
       形成的 FVG，避免把扫盘后、破结构前残留在上方的旧缺口当成结构突破位移区；`expires_index` 只由 `u` 之前
       的收盘决定，无前视。
     - OB 区间：从 `fvg.formed_index - 1` 向前搜到 `s_extreme_index`，取最后一根异色 K 线（空取阳线、多取阴线），
       区间为该 K 线 `[low, high]`（与项目订单块层一致）；若这段全是同色 K 线则取扫盘极值根区间。
     - `require_ob_overlap=1` 时区域 = `FVG ∩ OB` 的非空交集（要求 `z_low < z_high`）；为 0（默认）时区域 = FVG 区间。
       默认取 FVG 区间是因为经典三连 K 构造中 `gap_high = low[i-2]` 恰好等于 OB 下沿，FVG 与紧邻 OB 常常仅相切而正宽度交集为空；OB 重合作为可选加强过滤由前端开关开启。
     - 找到区域时记录 `zone_ready_index = u`（区域完整可知的那根 K 线）；FVG 区严格晚于形成根
       （`t > zone_ready_index`）才允许触碰，杜绝 FVG 第 3 根 K 线自身高低点自引用。
     - FVG 区失效：`t - zone_ready_index > max_retest_bars`，或收盘向不利方向击穿 FVG 远端
       （空 `close > fvg.gap_high`、多 `close < fvg.gap_low`）。窗口内未找到 FVG 只关闭 FVG 区，
       不会让破位点区一起作废。
   - **整体失效**：收盘向不利方向击穿扫盘极值 `s_extreme`，或破位点区与 FVG 区都已失效/过期 → 回 `IDLE`。
4. 回踩触发与入场（`RETEST` 阶段每根 `t > choch_index` 评估）：
   - 触碰：破位点区空 `high[t] >= level` / 多 `low[t] <= level`；FVG 区空 `high[t] >= zone_low` /
     多 `low[t] <= zone_high`。任一区首次被触碰即在当根收盘评估入场（同根两区都触碰等价，入场价同为当根收盘）。
   - 可选过滤（两条入场路径统一生效）：
     - `rsi_divergence=1`：比较扫盘极值根与池第二个折点根（均已收盘且早于入场根）的 RSI：空头要求
       `RSI[s_extreme] < RSI[P_b]`，多头要求 `RSI[s_extreme] > RSI[P_b]`（两者均非 NaN）。
     - `rsi_mid_filter=1`：空头入场根 `RSI[t] < 50`，多头入场根 `RSI[t] > 50`（中轴强度确认）。
   - 触发入场：当根收盘市价入场（不复制持仓状态机、不用要求空仓的 `LimitFills`），写入 `STATIC` 屏障：
     - 止损：空 `s_extreme + stop_buffer_atr × ATR[t]`，多 `s_extreme - stop_buffer_atr × ATR[t]`；
     - 目标：`target_rule=0` 取入场价外侧最近且截至当根未被刺破、已确认的外层对侧折点（空找下方低点池、
       多找上方高点池），无可用池则跳过本次入场；`1` / `2` 分别为 2R / 3R；
     - 盈亏比过滤：目标距离 / 止损距离 < `min_rr` 时跳过；目标不在入场价正确一侧也跳过；
     - `deadline[t] = t + max_hold`。
   - 无论入场信号是否因屏障/RR 被过滤跳过，一旦在该根完成一次有效回踩触碰判定即回到 `IDLE`（消耗本次 setup），
     防止同一区域连续几十根反复发单。

## 3. 撮合、前端与治理边界

- `exit_mode = ExitMode.STATIC`、`position = PositionPolicy.SINGLE`、`frame_end = FrameEnd.DROP`；
  `exit_long/exit_short` 全 False；`cooldown_bars` 由参数传入引擎；`intervals = SUPPORTED_INTERVALS`。
- `indicators.relative_strength_index` 为 RSI 唯一算术实现（Wilder 平滑、首值在 `index = period`），
  `oscillators.rsi_series` 负责有限值/维度/周期校验；不引入生产依赖 `ta-lib`（只在测试里对拍参照）。
- 前端使用路径：图表工具栏「＋ 添加 → 策略」搜索 `SMC ZigZag 扫损 CHoCH 回踩`（id `smc_zigzag_sweep_choch`），
  或在策略浮窗下拉框选择。策略添加、参数弹窗、回测触发、交易标记、权益曲线与结果抽屉全部由现有
  `/api/strategies` 与 `/api/backtest` 元数据驱动，不需要新增前端 TS 代码。如需同时观察折线与 FVG/OB，
  可在「指标」中叠加 `Zigzag` 与 `SMC 结构` 指标（注意指标默认参数与策略参数可能不同，需手动对齐口径）。
- 前端默认 `segment=full`（包含 holdout 的展示口径）不写 `evidence/trials.jsonl`；只有用户主动切到 holdout
  并二次确认才会按既有台账规则记账。本策略未做样本外预注册验证，页面收益数字不得直接当作实盘依据。
