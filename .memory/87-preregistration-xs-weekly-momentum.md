# 预注册：横截面周频动量 v1（xs-weekly-momentum-v1）

**冻结时间**：2026-12-28
**规则指纹**：`681810cfd7a73af9`（`xs-weekly-momentum-v1`；由
`evaluation/xs_weekly_report.py::fingerprint()` 生成；改动调仓/回看/持有/分位/成本/切分/对照/种子即变）
**研究编号**：`R-XS-WEEKLY-MOMENTUM-001`
**统计族**：`family = xs-weekly-momentum`（本族第 1 个可证伪 spec，登记后 M=1，预算 50）
**上游事实**：`.memory/43-universe-census.md` 第九节（`R-COIN-XS-001`，24h 排序横截面）；
`.memory/47-system-book.md` 第十节（下一步第 2 条：周频横截面）
**对应日志**：`.memory/05-research-log.md`（执行后追加）

---

## 一、要回答的问题

24h 排序横截面（`coin-xs-v1`）显示：24h 动量方向毛均约 +0.19%/期，但每腿只有
0.097%，低于每腿 14bp 往返成本（`R-COIN-XS-001`）。把调仓、回看、持有都放长到 7d：

> **在同一个 survivor-conditional 的 100 COIN 4h 面板上，7d 横截面动量的毛价差
> 能否显著超过两腿 28bp 成本，并在 2024 年后的留出段保持？**

**事前预期**：7d 把换手降到 1/7，但信号衰减、币间相关性上升、资金费未计都会侵蚀；
若毛价差 ≤ 0.28%/周，KILLED 属预期内，不是失败。

## 二、数据与样本（不得再改）

| 项 | 取值 |
| --- | --- |
| 面板 | `.data/panels/coin_4h_close.parquet` / `coin_4h_quote_volume.parquet` / `coin_4h_manifest.json`（`coin-panel-v1`） |
| 宇宙 | 100 个 COIN USDT 永续，**2026-12-07 快照的成交额 top-100**（survivor-conditional） |
| 周期 / 区间 | 4h；2020-01-01 00:00 → 2026-12-07 12:00 UTC，15,196 根 |
| 资格 | `eligibility(panel)` 默认：上市满 30 天 + 过去 30 天 4h quoteVolume 中位数 ≥ $1M + 当前 close 有效 |
| 调仓点 | 绝对下标 `index % 42 == 0`，`index ∈ [42, n−42)`；共 360 期（train 208 / holdout 152） |
| 切分 | 入场时间 `< 2024-01-01T00:00:00Z` 为 train，其余为 holdout |
| 资金费 | 主判据不含；`.data/funding/` 仅覆盖 40/100，做描述性敏感度，不得翻转判定 |

## 三、交易规则（冻结）

| 项 | 取值 |
| --- | --- |
| 调仓 / 回看 / 持有 | 每 42 根 4h（7d）调仓，回看 42 根，持有 42 根；不重叠 |
| 方向 | 横截面动量：做多过去 7d 收益 **top 10%**（赢家）、做空 **bottom 10%**（输家） |
| 每边数量 | `max(5, floor(合格数 × 10%))`；`2×side > 合格数` 的期跳过 |
| 权重 | 等权、美元中性（多腿 1 单位名义 + 空腿 1 单位名义） |
| 收益 | `gross = mean(forward_long) − mean(forward_short)`；`forward = close[i+42]/close[i] − 1` |
| 成本 | 每腿 14bp 往返（taker 5bp + 滑点 2bp 单边）→ `net = gross − 2 × 0.0014` |
| 对照 | 同期同合格池随机抽 `side` 长 + `side` 空（不重叠），20 组/期，种子 `7`；`control_net` = 20 组均值（同成本）；`excess = net − control_net`，只描述 |

## 四、统计与判定（冻结）

- 主指标：**holdout 的 `net` 均值**（每 7d 多空价差，成本后）。
- 95% CI：时间块 bootstrap，块长 30 天，`n_boot=2000`，`seed=7`；
  p 值为同块单侧 `block_bootstrap_p`（≤0 的比例）。
- p 校正：BH，`M` 取台账 `xs-weekly-momentum` 的累计 distinct spec 数（本 spec 后为 1）。
- 样本门槛：train 期数 ≥ 100 且 holdout 期数 ≥ 100，否则 `INSUFFICIENT`。
- **判定只看 holdout**：

| 结论 | 条件 |
| --- | --- |
| `SURVIVES` | holdout 净均值 > 0 且 95% CI 下界 > 0 且 train 净均值 > 0 且 holdout 日历年净均值为正的年份 ≥ 2/3（2024/2025/2026） |
| `KILLED` | 不满足上述任一条 |
| `INSUFFICIENT` | 样本门槛不满足 |

- 映射：`SURVIVES → EvidenceTier.C`（线索）；`KILLED → REJECTED`；`INSUFFICIENT → INSUFFICIENT`。
- 描述性内容（分年表、gross/long/short、对照/excess、资金费敏感度）**不得**用于翻转判定。

## 五、禁止事项（改了即违规）

1. 看到结果后改 lookback / hold / every / quantile / min_per_side / cost / split / 块长 / 种子；
2. 用 24h、3d 或别的持有期的结果冒充本 spec 结论（同族新 spec 要重新预注册并占 M）；
3. 用全样本或 train 段的正号翻转 holdout 判定；
4. 把资金费 40 币子集的敏感度当主判据，或把未计资金费的净价差写成“真实净收益”；
5. 把 SURVIVES 写成候选或 edge；升级候选只能靠独立窗口 / 前向 paper；
6. 把 survivor-conditional 的结论外推到“全市场可交易”。

## 六、已知偏差（事先写死）

1. **存活偏差**：面板是 2026-12-07 的当前 top-100 快照；退市/被移出品种不在样本里，
   动量空腿（输家）缺退市样本，方向未知。
2. **选择偏差**：top-100 按 2026-12-07 成交额选出，早期年份覆盖偏幸存者。
3. **无资金费（主判据）**：永续多空腿的资金费未计入；40/100 子集只做描述。
4. **统一成本**：所有品种、所有期统一 14bp 往返；未按品种点差/流动性区分，无冲击模型。
5. **相关性**：时间块 bootstrap 只修正时间自相关，不修正币间横截面相关；
   7d 非重叠持有只消除期与期重叠。
6. **holdout 不是全新数据**：24h 线索来自同一面板全样本；本 spec 是同面板换了
   lookback/hold 的预注册重参数化，SURVIVES 仍只是线索，不是独立证据。

## 七、执行方式

```bash
uv run pytest tests/test_xs_weekly_report.py
uv run pyright
uv run ruff check .

uv run python -m chart_pattern_recognition.evaluation.xs_weekly_report
```

产物：`.data/trade-review/XS_WEEKLY_MOMENTUM.md/.json`、`evidence/xs_weekly_momentum.json`、
追加 `evidence/trials.jsonl` 1 行（重跑幂等）。

## 八、当前状态（执行后回填，不回改上文）

**已执行（2026-12-28，单次跑完，holdout 已消费）→ `KILLED` → `EvidenceTier.REJECTED`。**

- 规则指纹 `681810cfd7a73af9`；台账 `trial_id` `33572d34e03ab61a`；`xs-weekly-momentum` 族 1 行（M=1，p_adj 0.1225）。
- 样本：352 期（8 个候选期因合格数 < 10 被跳过）；train 200 期、holdout 152 期；数据 2020-01-01T00:00:00Z → 2026-12-07T12:00:00Z。
- 结果（净为每期 7d 收益，已扣两腿 28bp）：

| 段 | n | 毛均值 | 净均值 | 净 95% CI | t | 净胜率 | 多头腿 | 空头腿 | 对照净 | 超额 |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 全样本 | 352 | +1.500% | +1.220% | [−0.495%, +2.834%] | +1.69 | 54.0% | +2.380% | +0.881% | −0.436% | +1.655% |
| train | 200 | +0.809% | +0.529% | [−0.707%, +1.822%] | +0.75 | 54.0% | +2.161% | +1.352% | −0.487% | +1.017% |
| holdout | 152 | +2.408% | +2.128% | [−1.306%, +5.398%] | +1.53 | 53.9% | +2.669% | +0.260% | −0.367% | +2.496% |

- 判定：`KILLED`——holdout 净均值 +2.128% > 0、train 同号（+0.529%）、holdout 正年份 3/3（2024 +2.108%、2025 +2.725%、2026 +1.478%），但 holdout 净 95% CI 下界 −1.306% <= 0（p=0.1225）。按本预注册“CI 下界 <= 0 → KILLED”执行，不得用点估计为正改判。
- 分年净均值：2020 −0.289%、2021 +0.134%、2022 +1.086%、2023 +1.059%、2024 +2.108%、2025 +2.725%、2026 +1.478%。
- 资金费敏感度（描述，40 币子集、156 期）：毛 +0.195%、资金费拖累 −0.065%（净收资金费）、仅成本净 −0.085%、扣资金费净 −0.020%（CI [−1.594%, +1.528%]）；该子集与主样本差异大，只说明方向不翻转。
- 产物：`.data/trade-review/XS_WEEKLY_MOMENTUM.md/.json`、`evidence/xs_weekly_momentum.json`、`evidence/trials.jsonl`（1 行）。
- **本族关闭**：不在同一数据上改 lookback / hold / quantile / 成本重试；同一 holdout 已消费。若未来再碰横截面动量，只能换 family + 新数据窗口或独立品种池。

**复现**：

```bash
uv run python -m chart_pattern_recognition.evaluation.xs_weekly_report
```
