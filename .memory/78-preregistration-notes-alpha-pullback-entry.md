# 预注册：交易心得 C24 / C25 两种 AlphaValue 回调入场状态机

**冻结时间**：2026-12-28
**研究编号**：`R-NOTES-ALPHA-PULLBACK-001`
**统计族**：`notes-alpha-pullback-entry`（预算 15，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C24、C25
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹**：

| 臂 | `spec_hash` |
| --- | --- |
| `c24_trend_fail_alpha_break` | `77e2da4a91f1cf35` |
| `c25_bounce_fail_rebreak` | `1f65cf8b7082ce0a` |

---

## 一、假设与原文

原文“两种入场情况”：

- **C24**：“趋势延续失败，回调破 AlphaValue 可入场”
- **C25**：“回调破 AlphaValue，反弹未突破该点，重新回调破 AlphaValue 可入场”

原文没有给方向、趋势延续失败的定义、也没有给“该点”的数学定义。本预注册做如下冻结：

**H1（C24）**：在前一 bar 的 AlphaTrend 趋势方向为 `d`、当前 bar 收盘**反向**穿越
AlphaValue 时，按 `-d` 方向入场，净期望 > 0。
**H2（C25）**：在 C24 的首次突破后设定参考点 `L`，要求反弹期间没有任何收盘越过 `L`，
随后价格**再次**朝 `-d` 方向穿越 AlphaValue 时按 `-d` 入场，净期望 > 0。

- 多空对称：若前趋势 `d=-1`、收盘上穿 AlphaValue → 做多（`+1`）；若前趋势 `d=+1`、
  收盘下穿 AlphaValue → 做空（`-1`）。
- 对“趋势延续失败”的读法：前一趋势段的延续被打断（反向收盘破 AlphaValue），
  因此方向取**反转（`-d`）**而不是顺势。若把 C24/C25 读成顺势回调入场，属于未检验
  的替代假设，不得看结果后替换。

## 二、冻结口径（不得再改）

### 2.1 数据与信号

| 项 | 取值 |
| --- | --- |
| 市场 / 品种 / 周期 | USDM；BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT；5m |
| 窗口 | 2025-02-01 00:00 → 2026-12-18 23:59 UTC（按入场根时间） |
| 指标 | `alpha_trend_indicator(df, atr_multiple=1.0, period=8)`，全量历史计算后裁剪窗口（共享 `notes_alpha_shared.load_alpha_5m`） |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014） |
| 时间戳 | 统一 UTC 秒；`alpha_value` 在 t 与 t-1 均非 NaN 才参与穿越判定 |

### 2.2 C24 事件定义（`c24_trend_fail_alpha_break`）

对 bar `i ≥ 1`，令 `prev_sign = sign(trend[i-1])`：

- **做空事件**：`prev_sign == +1` 且 `close[i] < alpha[i]` 且 `close[i-1] >= alpha[i-1]`；
- **做多事件**：`prev_sign == -1` 且 `close[i] > alpha[i]` 且 `close[i-1] <= alpha[i-1]`；
- 事件根收盘价 `close[i]` 入场；同一根不重复判定多空。

### 2.3 C25 事件定义（`c25_bounce_fail_rebreak`）

按时间从左到右扫描：

1. 找到 C24 定义的首破根 `b`，方向 `dir = -prev_sign`，参考点
   `L = alpha[b]`；
2. 在 `t = b+1 … min(b+288, n-1)` 内逐根检查：
   - **失效**：若 `close[t] > L`（做空事件）或 `close[t] < L`（做多事件）→ 反弹越过该点，
     放弃该 setup；
   - **入场**：在做空事件中若 `close[t] < alpha[t]` 且 `close[t-1] >= alpha[t-1]`
     （做多事件镜像）→ 在 `t` 根收盘价入场，方向 `dir`；
   - 若 288 根窗口内既未失效也未再次穿越 → 该 setup 过期，从 `b+1` 继续找下一个首破；
3. 入场后从 `t+1` 继续扫描新的首破（一个首破最多产出一个 C25 事件）。

### 2.4 交易与出场（两臂相同）

- 事件根收盘价入场，方向 `dir`；
- 出场：从入场后下一根起，首个 `sign(trend[j]) != dir` 的根在 `close[j]` 平仓
  （`flip`）；否则持有到 `e+288`（24h）收盘（`time_cap`）；若数据末端不足 288 根且无翻转
  → `UNRESOLVED`，排除并计数；
- 单仓：每品种同一时刻最多 1 笔；持仓期间事件忽略；出场当根不反手（`free_idx = exit_idx + 1`）；
- 净收益：`net = dir * (exit / entry - 1) - 0.0014`。

### 2.5 统计方法

| 项 | 取值 |
| --- | --- |
| 样本单位 | 一笔已平仓交易；池化四品种（同品种不重叠，跨品种可重叠） |
| 主统计 | `mean(net)` |
| 95% CI | block bootstrap，块长 30 日历日，时间戳取入场时间；`n_boot = 2000`，`seed = 0` |
| p 值 | 单侧 block bootstrap：`P(bootstrap mean(net) <= 0)` |
| 多重检验 | 2 个臂同族；BH-FDR `M = max(2, 台账 notes-alpha-pullback-entry distinct spec 数)` |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：入场时间 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每品种 n、`mean(net)`、胜率、exit 分布 |
| 辅助描述 | 多/空事件占比、C24 vs C25 的均值差（描述性，不定 Tier） |

### 2.6 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean(net) <= 0` | `REJECTED`（进 kill list） |
| `mean(net) > 0` 且 `ci_low > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中 ≥ 2 个 `mean(net) > 0` | `A` |
| `mean(net) > 0` 且 `p_adj < 0.10` 但未达 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 证据行映射：`mean = mean(net)`、`baseline_mean = 0`、`lift = mean(net)`、`baseline_n = n`。
- 只有 `A/B` 才允许进入前向 paper；本轮不产生 live 授权。

## 三、局限

- 原文的方向与“趋势延续失败”定义存在多种读法；本预注册冻结为“反向破 AlphaValue 做反转”，
  顺势读法未检验；
- C25 的“该点”取首破根 AlphaValue、反弹用**收盘**（不用 high/low）、窗口 288 根；
  其他读法未检验；
- 单仓与固定 24h 上限是策略化选择，不代表原文允许无限持有或加仓；
- 5m AlphaTrend 信号频繁，事件可能成簇；单仓已减少重叠，跨品种相关仍由 30 日块 bootstrap 近似；
- 未计资金费；样本期 2025–2026，不外推到其他时段。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_alpha_pullback_report
```

输出 `.data/trade-review/NOTES_ALPHA_PULLBACK.md/.json`、`evidence/notes_alpha_pullback.json`，
并追加 `evidence/trials.jsonl`（family `notes-alpha-pullback-entry`，2 行）。

## 五、当前状态

- 2026-12-28：口径冻结，2 个指纹已计算；尚未查看任何统计结果。
