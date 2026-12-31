# 预注册（v2）：C52 被套 24h 平仓 vs 固定 30 天持有

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-TIME-LOSS-CUT-002`
**统计族**：`notes-time-loss-cut`（v1 已用 1，v2 后 M=2）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C52
**规则指纹（v2）**：`06429aa77854b28e`

## 一、为什么有 v2

v1（`.memory/73-preregistration-notes-time-loss-cut.md`，指纹 `e1ccee8a29addd3a`）的
基准是“持有到反向 AlphaTrend `is_breakout` 翻转”。实跑发现：5m AlphaTrend 翻转极频繁，
20771 个事件中基准全部在 24 小时**之前**就反转离场（`flip` 20,768、`time_cap` 3），
24h 时点**没有一次处于持仓状态** → C52 规则触发 0 次、两臂完全相同、`diff ≡ 0`。
v1 对 C52 是**不具约束力的测试（non-binding）**，不能算作对规则的否证。

因此另立 v2：把基准改为“持满 30 天”（`max_eval_bars=8640`），让 24h 时点绝大多数
事件仍在持仓、规则真正生效。v1 结果保留在案并计入 M；v2 是新 spec，需新判。

## 二、H2 与冻结口径

**H2**：在 5m AlphaTrend `is_breakout` 入场后，与“无条件持有满 30 天”相比，
“24h 时浮亏则立即平仓、浮盈则继续持有到 30 天”能提高每笔净收益（`mean(diff) > 0`）。

除基准出场外，其余口径与 v1 完全相同：

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTC/ETH/SOL/DOGE；5m |
| 窗口 | 2025-02-01 → 2026-12-18（按信号根时间） |
| 信号 | 每根 `is_breakout == True`（独立事件，不阻塞） |
| 方向 / 入场 | `sign(trend)`；信号根收盘价 |
| 基准臂（v2） | 持满 30 天：在 `end = min(i+8640, n-1)` 的收盘价离场 |
| C52 臂（v2） | 若 `t = i+288 <= end` 且收盘相对入场浮亏（`d*(close[t]-entry) < 0`）→ 在 `close[t]` 平仓（`time_loss`）；否则按基准持有到 `end` 收盘 |
| 成本 | 14bp 往返/笔 |
| 配对 | 同事件 `diff = net_cut - net_base` |
| 推断单位 | symbol × UTC 日（当日事件均值）；30 日块 bootstrap；p 单侧；train/holdout 以 2026-05-01 切 |
| 最小样本 / 多重检验 | n≥30；BH `M = 台账 notes-time-loss-cut distinct spec 数`（v2 后=2） |

### Tier 判定（同 v1）

- `n < 30` → `INSUFFICIENT`；
- `mean(diff) <= 0` → `REJECTED`；
- `mean(diff) > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 ≥2/4 品种 `mean(diff) > 0` → `A`；
- `mean(diff) > 0` 且 `p_adj < 0.10` 但未达 A → `B`；其余 → `C`。

> 若 H2 成立，还必须看 C52 臂的**绝对净均值**：若两臂都为负，只能说明 cut 相对少亏，
> 不得写成可交易策略。

## 三、局限

- 基准“固定持满 30 天”是人为构造的 bound，不是真实交易策略；它只回答“24h 砍亏损仓
  是否优于一直扛着”。真实交易中持仓超过 24h 的策略（如 swing）结果可能不同。
- 30 天内价格可能先浮盈后回撤，基准期间**不设任何止损/止盈**，因此 C52 的相对收益会
  同时包含“避免继续下跌”和“错失后期反弹”两种效应，无法拆解。
- 其余同 v1：未计资金费、单事件独立、可能重叠、30 日块近似的序列相关。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_time_loss_cut_report
```

同一报告同时输出 v1 与 v2 两个臂；`evidence/notes_time_loss_cut.json` 含 2 条记录；
台账新增 v2 1 行。

## 五、当前状态

- 2026-12-28：v2 口径冻结、指纹已计算；尚未查看 v2 统计结果。
