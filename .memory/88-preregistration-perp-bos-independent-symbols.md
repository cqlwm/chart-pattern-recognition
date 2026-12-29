# 预注册：USDT-M 永续 4h BOS 空头 · 独立品种样本复核（perp-bos-indep-symbols-v1）

- **冻结时间**：2026-12-28
- **规则指纹**：`a4c075dc607d19e8`
- **研究编号**：`R-PERP-BOS-INDEP-001`
- **统计族**：`perp-bos-indep-symbols`（台账 `evidence/trials.jsonl`，M=1）
- **上游**：`.memory/40-preregistration-perp-bos-funding.md`（唯一候选，`perp-bos-funding-v1`）、
  `.memory/41-preregistration-perp-bos-forward-paper.md`（前向 paper）、
  `.memory/47-system-book.md` 十·下一步第 1 条（独立窗口复核空边）

---

## 一、问题

项目目前唯一的候选是 USDT-M 永续 4h BOS 空头：
`perp-bos-funding-v1` 在 8 个主流品种（BTC/ETH/SOL/BNB/XRP/DOGE/ADA/LINK）2020–2026 上
得到 n=207、净 +0.288R、95% CI [+0.015, +0.540]，但它是同一段价格历史里选出来的，
且有 2026 转负、CI 下界薄、同源价格等弱点。

本轮执行总纲“下一步第 1 条”：把冻结规则**原样**搬到未参与选择的品种上，问：

> 换一批没参与选择的 USDT-M 永续，扣掉 14bp 与真实资金费后，4h BOS 空边的正号还在吗？

**这不是时间独立的 OOS**：窗口 2023-11-01 → 2026-10-31 与原样本（2020-01 → 2026-10）重叠。
它是同一规则、同一选择历史下的**跨品种样本外**复核，只能验证“是否只在原 8 品种上成立”，
不能把选择偏差洗成独立证据。

## 二、定义（不得再改）

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDT-M 永续（USDM） |
| 品种（19 个） | AAVEUSDT、APTUSDT、ARBUSDT、AVAXUSDT、BCHUSDT、DOTUSDT、FILUSDT、HOTUSDT、INJUSDT、LTCUSDT、QNTUSDT、RUNEUSDT、SUIUSDT、TIAUSDT、TRXUSDT、UNIUSDT、WLDUSDT、XLMUSDT、XMRUSDT |
| 选样规则 | 非原 8 品种；`.data/funding/{symbol}.parquet` 缓存存在且首末覆盖 2023-11-01 00:00 UTC → 2026-10-31 16:00 UTC；`.data/klines/usdm/{symbol}_4h.parquet` 覆盖 2023-11-01 → 2026-10-31。只看数据可得性，未看任何收益 |
| 周期 | 4h |
| 区间 | 2023-11-01 00:00:00 UTC → 2026-10-31 23:59:59 UTC（每品种 6,576 根，最大间隔 4h，无缺口） |
| 折点 | `zigzag_indicator`；`atr_multiple=1.0`、`period=8` |
| 事件 | `structure_breakout.detect_structure_breaks` 的 **BOS**；`buffer_atr=0` |
| 入场 | 破位根收盘价 |
| 止损 / 目标 | 1 ATR / 2 ATR，ATR(8) 取破位根 |
| 时间屏障 | 60 根 |
| 价格成本 | 14bp 往返（taker 5bp ×2 + 滑点 2bp ×2） |
| 资金费 | 真实结算；`funding_r = direction × Σrate × entry / risk`，正数=支出 |
| 结算窗口 | 严格落在 `(入场收盘, 出场收盘]` 的结算点 |
| 资金费覆盖 | `FundingSeries.coverage(entry_time, exit_time) >= 0.99`；不足则剔除事件 |
| 分半 | `Sample.time`（信号根时间戳）< 2025-05-01 00:00:00 UTC 为 H1，否则 H2（各 18 个月） |
| 数据来源 | 本地 4h kline 缓存 + 资金费缓存；本窗口内两者均已在盘，不联网 |

说明：除“品种集、区间、分半点、判据阈值”外，事件定义、障碍、成本、资金费口径与
`.memory/40-preregistration-perp-bos-funding.md` 完全一致，一行不改。

**样本量（运行前仅计数，未算收益）**：

| 方向 | BOS 事件 | 每品种范围 |
| --- | ---: | --- |
| 空（主） | 282 | 5–21 |
| 多（对照） | 269 | 6–25 |

分品种空头事件数（运行前计数）：AAVE 13、APT 21、ARB 18、AVAX 17、BCH 9、DOT 20、
FIL 15、HOT 11、INJ 19、LTC 12、QNT 12、RUNE 16、SUI 17、TIA 17、TRX 10、UNI 15、
WLD 16、XLM 19、XMR 5。

## 三、估计与推断

**估计量**：`r_net = r_gross − fee_r − funding_r`，按事件等权；主估计只看空头，
多头只作对照。

**时间块 bootstrap**（与 40 完全一致）：

1. 按入场根归入 60 根（10 天）时间块；
2. 有放回抽块，收集块内全部事件，重算均值；
3. 重复 2000 次，`seed = 20261220`；
4. 95% CI 取 2.5/97.5 分位；单侧 p = `(1 + #{draw ≤ 0}) / (1 + 2000)`。

## 四、主判据（事先写死）

空头必须同时满足：

1. `n_short ≥ 200`；
2. `mean_net > 0`；
3. 时间块 bootstrap 95% CI 下界 > 0；
4. H1（2023-11 → 2025-04）与 H2（2025-05 → 2026-10）的 `mean_net` 都 > 0；
5. 品种广度：`n_short ≥ 10` 且 `mean_net > 0` 的品种数 ≥ 10（共 19 个）；
6. 去掉空头净 R 最高的 5 笔后，`mean_net` 仍 > 0。

多头用镜像 6 条（`n_long ≥ 200`、广度 ≥ 10/19），只作对照。

### 三态结论与 Tier 映射

- **通过（候选跨品种复核存活）**：6 条全满足 → `IndepState.SURVIVES`，证据
  `EvidenceTier.C`（线索/候选；不是 A/B，更不是 edge 证明）。
- **失败（关闭）**：净 R 的 95% CI 上界 < 0 → `FAILS`，证据 `EvidenceTier.REJECTED`。
- **不确定**：其余 → `INCONCLUSIVE`，证据 `EvidenceTier.INSUFFICIENT`。

台账：family `perp-bos-indep-symbols`，M=1；本 spec 只写 1 行。

## 五、诊断（不作确认性结论）

1. 毛利 / 手续费 / 资金费 / 净 R 的逐项拆解；
2. 分品种、分半、分年净 R；
3. 平均持仓根数、平均资金费占名义本金比例；
4. 资金费覆盖保留率（样本数 / BOS 候选数）；
5. 多头对照。

## 六、解释边界（事先写死）

- **不是时间 OOS**：窗口 2023-11 → 2026-10 与原样本 2020-01 → 2026-10 重叠；
  本轮只换品种，不换时间。
- **同规则、同一选择历史**：BOS 空边是从原 8 品种里选出来的；跨品种外推仍受选择
  偏差影响，不是新假设的预注册。
- **样本池由缓存可得性决定**：`funding` 缓存只覆盖 100 个非原样本品种里的 19 个
  （其余 81 个有 4h K 线但无完整资金费缓存，未纳入）；不是全市场，存在可用性/幸存者
  偏差。1000PEPE 因无资金费缓存未纳入。
- **只覆盖近 3 年**：2023-11 → 2026-10（含 2026 负年）；原样本的 2020–2022 不在此窗口。
- 资金费按入场名义本金、bar 级收盘时间近似；未建模保证金、强平、借币、冲击。
- 每个品种事件数 5–21，品种级均值噪声大；广度判据只看方向，不承诺幅度。
- 事件计数是运行前唯一看过的量；未看任何价格收益。

## 七、禁止事项（改了即违规）

1. 更换区间（增删 2026 月份）、周期、事件类型、折点参数或屏障；
2. 看到结果后改分半日期、广度阈值、`min_symbol_n`、去尾笔数或资金费口径；
3. 因为某品种/某年/某半为负就剔除，或加 MSF、回抽、压缩、reclaim 等过滤救活；
4. 把本轮写成“独立 OOS / 已证明 edge”；通过只能写“跨品种复核通过（候选）”；
5. 因为空头结果不好就拿多头结果救场，或多头单独宣布新候选；
6. 通过后直接上 live/加杠杆；仍需前向 paper（41）或真正的时间外样本。

## 八、执行与产物

```bash
uv run python -m chart_pattern_recognition.evaluation.perp_bos_indep_report
```

产物：`.data/trade-review/PERP_BOS_INDEP.md/.json`、
`evidence/perp_bos_indep_symbols.json`、`evidence/trials.jsonl` 1 行。

## 九、当前状态（执行后回填，不回改上文）

**已执行（2026-12-28T15:37:53Z）**：`uv run python -m chart_pattern_recognition.evaluation.perp_bos_indep_report`
→ 指纹 `a4c075dc607d19e8`，19/19 品种全部加载（无缺失），BOS 候选 551 笔
（空 282 / 多 269），进入统计 550 笔（覆盖率 99.82%；1 笔空头候选未通过资金费覆盖或结算），
其中空 281、多 269。

**结果**：

| 方向 | n | 毛 R | 手续费 | 资金费 | 净 R | 95% CI | 单侧 p | 去尾 5 笔 | 中位 | 胜率 | 平均持仓 | 平均资金费% |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 空（主） | 281 | +0.062 | 0.049 | +0.005 | **+0.008** | [−0.255, +0.262] | 0.484 | −0.028 | −1.034 | 35.6% | 6.5 | +0.0172% |
| 多（对照） | 269 | +0.048 | 0.060 | +0.009 | **−0.021** | [−0.247, +0.200] | 0.583 | −0.059 | −1.038 | 34.9% | 4.3 | +0.0267% |

**空头判据**（预注册 6 条）：

| 检查 | 结果 | 数值 |
| --- | --- | --- |
| `n>=200` | PASS | n=281 |
| `net>0` | PASS | +0.008 |
| `CI low>0` | FAIL | low=−0.255 |
| `both halves>0` | FAIL | +0.231 / −0.190 |
| `breadth>=10` | PASS | 12/19 |
| `drop top5>0` | FAIL | −0.028 |

**多头判据（对照）**：仅 `n>=200`（n=269）PASS；`net>0`（−0.021）、`CI low>0`（−0.247）、
`both halves>0`（−0.161 / +0.120）、`breadth>=10`（8/19）、`drop top5>0`（−0.059）全 FAIL。

- 分半（空）：H1（2023-11 → 2025-04）n=132 净 +0.231；H2（2025-05 → 2026-10）n=149 净 −0.190。
- 分年（空）：2023 n=3 −1.075；2024 n=65 +0.201；2025 n=144 +0.046；2026 n=69 −0.207。
- 分品种（空，净 R）：AAVE 13 −0.817、APT 21 +0.223、ARB 18 +0.124、AVAX 17 +0.181、
  BCH 9 +0.592、DOT 20 −0.462、FIL 15 +0.446、HOT 11 −0.213、INJ 19 +0.062、
  LTC 11 +0.027、QNT 12 −0.051、RUNE 16 +0.254、SUI 17 +0.020、TIA 17 +0.016、
  TRX 10 +0.068、UNI 15 +0.156、WLD 16 +0.271、XLM 19 −0.283、XMR 5 −1.036。
  满足 `n≥10 且净>0` 的 12 个（BCH 净正但 n=9 不计入）。

**判定**：空头 **INCONCLUSIVE（不确定）** → `EvidenceTier.INSUFFICIENT`；
多头对照同样 INCONCLUSIVE。按预注册三态：不通过（未全满足 6 条），也不算失败
（CI 上界 +0.262 不为负）。

**结论与边界**：

1. 原 8 品种的 +0.288R（CI [+0.015, +0.540]）**没有外推到未参与选择的 19 个品种**：
   净 +0.008R 几乎为零、CI 对称跨 0（±0.26）、p=0.484，且去尾 5 笔后为 −0.028、
   后半段 −0.190 → 点估计靠少数大赢家与前半段，不稳健。
2. 多头对照未出现镜像正边（净 −0.021、广度 8/19），不能把空头弱正解释为“空边相对更强”。
3. 按禁止事项第 2–5 条：不得改分半、广度阈值、去尾笔数、区间，不得剔品种或加过滤救活，
   不得把本轮写成 OOS；只原样记录为 INSUFFICIENT。
4. 候选定位据此下调：4h BOS 空边只是“原 8 品种、2020–2026 样本内观察到的候选”，
   跨品种复核未复现；前向 paper（41）仍是唯一能把候选往前推的路径（需 100 笔）。
5. 台账：`evidence/trials.jsonl` 追加 1 行（family `perp-bos-indep-symbols`，M=1，
   `trial_id` `326b10064ca98a6c`，tier `INSUFFICIENT`，台账 total 124 行）。
6. 产物：`.data/trade-review/PERP_BOS_INDEP.md/.json`、`evidence/perp_bos_indep_symbols.json`。

**复现**：

```bash
uv run python -m chart_pattern_recognition.evaluation.perp_bos_indep_report
```