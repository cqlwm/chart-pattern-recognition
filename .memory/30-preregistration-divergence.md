# 预注册：背离 v1

**冻结时间**：2026-12-04
**规则指纹**：`spec_hash = af2c3814999445c7`（由 `analysis/divergence.py::spec_hash()` 生成，
任何参数改动都会改变指纹，旧指纹作废）
**假设编号**：`H-DIVERGENCE-001`（隐藏背离，主假设）/ `H-DIVERGENCE-002`（常规背离）
**统计族**：`family = divergence`
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）

---

## 一、假设

> 在**价格-only** 折点上，若相邻两个同类折点的价格关系与振荡器关系**相反**，
> 则按背离隐含的方向交易（确认根收盘入场、1×ATR 止损、2×ATR 目标）净期望 > 0，
> 且优于"同折点类型 + 同价格结构 + 振荡器同步"的同几何对照。

分两个互不合并的 spec：

| ID | 类型 | 价格关系 | 振荡器关系 | 方向 | 语义 |
| --- | --- | --- | --- | --- | --- |
| `H-DIVERGENCE-001` | 隐藏背离 | 高点 LH / 低点 HL | 高点更高 / 低点更低 | 高点 → 空，低点 → 多 | 趋势延续 |
| `H-DIVERGENCE-002` | 常规背离 | 高点 HH / 低点 LL | 高点更低 / 低点更高 | 高点 → 空，低点 → 多 | 趋势反转 |

**主假设是 001（隐藏背离）**。理由：项目既有证据里，反转类结构
（S2 区间反转、扫单、订单块）毛期望全部为负或为零，唯一稳定为正的是顺势漂移
（见 `.memory/05-research-log.md` 与 `.data/trade-review/EXCESS_R.md`）。
002 同时登记、同时评估，但先验明显更差；两者各占一次台账尝试。

## 二、为什么必须先做这个（已知缺口，事先写死）

**1. 折点源只能用价格-only，不能用 AlphaTrend zigzag。**
`core/alpha_trend_indicator.py` 的方向由 `mfi >= 50` 决定，zigzag 折点已经是 MFI 条件下的
产物；在它上面判 MFI 背离是自指。本预注册用 `analysis/price_zigzag.py`
（k×ATR 回撤 + close 确认，`smc-lth-v1` 口径，**不改 k**）。

**2. 入场滞后是本假设最大的已知缺陷。** 2026-12-04 实测（8 品种现货 1h，
纯结构量，未计算任何收益）：

| 折点源 | 入场滞后 `kind×(close[confirm]−price)/ATR` 分位 | 同类间隔中位 | 幅度中位 | 交替率 |
| --- | --- | --- | --- | --- |
| `price_zigzag` k=3.5 | p5 −6.89 / p25 −4.94 / **p50 −4.12** / p75 −3.53 / p95 −2.95 | 88 根 | 7.8 ATR | 严格 |
| `swings` 5 根分形 | p50 −1.08 | 7 根（24% ≤4 根） | 2.27 ATR | 79.4% |

即：**知道 P2 是折点时，价格已经离开极值中位 4.12 ATR**。这与 `S1_TREND_PULLBACK`
"入场已在折点外 ~4 ATR、是追单不是回撤"是同一个缺陷（`.memory/05-research-log.md`）。
分形源滞后只有 1.08 ATR，但同类极值中位只隔 7 根且不严格交替——在这个尺度上
"背离"不是结构，是噪声，因此不采用。

后果：屏障相对**入场价**而非极值设定，所以滞后不会机械破坏屏障；它破坏的是
**信息含量**——入场时背离所描述的那段走势已经走完 4 ATR。这只能靠数据回答，
不能靠调参回避。

**3. 振荡器选 MFI（成交量类），不选 RSI/MACD。**
RSI / MACD 是价格的确定性函数，"价格创新高但 RSI 未创新高"等价于"第二段上涨更慢"，
而项目已测过这件事：三腿延续率 ≈ 无条件基准（`.memory/05-research-log.md`
2026-10-27）、`analysis/structure_stats.py` 的三笔窗口四类结构、
`analysis/trend_speed.py` 的速度/收敛。用 RSI 做背离大概率是结构速度的重复测量。
MFI 含成交量，是 K 线里现成的、覆盖全历史的非价格信息。
资金费背离需要 8h 结算粒度，时间分辨率不足，本轮不做。

**4. 滞后不影响方向，只影响入场点。** 常规与隐藏背离在同类折点上的入场滞后
完全相同（都是"确认根收盘、高点已回落 4 ATR / 低点已反弹 4 ATR"），
两者的差别**只**在两个折点的价格关系与振荡器关系，与滞后无关。

## 三、规则（不得再改）

| 项 | 取值 |
| --- | --- |
| 折点源 | `detect_price_zigzag`，`DEFAULT_PRICE_ZIGZAG_SPEC`（k=3.5，`smc-lth-v1`） |
| 振荡器 | `ta.MFI`，`period = 14`（**与 AlphaTrend 的 8 不同**，避免与 L1 同量） |
| 振荡器取值 | `osc[pivot.index]`，即极值根当根；**不取腿内极值** |
| 比较对象 | 只比**相邻**两个同类折点（P1 在前，P2 在后），不跨折点回看 |
| 价格关系 | 复用 `analysis/labels.py::pivot_label`，`epsilon_atr = 0.1`；`EQH/EQL/NA` 不成事件 |
| 振荡器关系 | 严格不等；相等不计（进 `eq_osc` 排除计数） |
| 事件可知时点 | `P2.confirm_index`；**不是** `P2.index` |
| 入场价 | `close[P2.confirm_index]` |
| 止损 | 入场价 ∓ 1 × `ATR[P2.confirm_index]`（ATR period=8，与全项目一致） |
| 目标 | 入场价 ± 2 × `ATR[P2.confirm_index]`（2R） |
| 时间屏障 | 200 根 1h（约 8.3 天），按屏障收盘价出场 |
| 同根双触 | 按止损成交（保守，与 `analysis/barriers.py` 一致） |
| 成本 | 单边 0.05% 手续费 + 0.02% 滑点，往返 14bp |
| 去重 | 相邻同类对共享折点时只保留首个不重叠事件（`P1.index < 上一事件 P2.index` 则跳过） |
| as-of | 只用 `confirmed` 且 `confirm_index <= as_of_index` 的折点 |
| 周期 | 1h |
| 市场 | Binance USDT **现货**（`Market.SPOT`） |
| 品种 | BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK |

选现货而非永续的理由：现货 1h 覆盖 2019-12 起约 6 万根（8 品种），永续 1h 只有
2024-08 / 2025-01 起约 1.7–5 万根；且现货无资金费，省掉"资金费校正"这一层
（`.data/trade-review/SMC_OB_V2.md` 的教训：+$4.89 修完资金费与重叠后变 +$1.06）。

## 四、对照组（成败关键）

对照组 = **同品种、同周期、同折点类型、同价格结构、同方向，但振荡器与价格同步**
（振荡器关系与价格关系同向，不构成背离）：

| 主假设 | 本体（背离） | 对照（同几何，无背离） |
| --- | --- | --- |
| 隐藏看空 | 高点 LH + 振荡器更高 | 高点 LH + 振荡器更低 |
| 隐藏看多 | 低点 HL + 振荡器更低 | 低点 HL + 振荡器更高 |
| 常规看空 | 高点 HH + 振荡器更低 | 高点 HH + 振荡器更高 |
| 常规看多 | 低点 LL + 振荡器更高 | 低点 LL + 振荡器更低 |

即 `EventRole.CONTROL` 的定义："去掉判别条件后的同几何样本"。
**禁止**用"同方向随机入场"作对照——那会把 regime beta 算成背离的功劳
（`.data/trade-review/EXCESS_R.md` 的教训）。

对照组与本体各自独立去重，互不消耗对方的折点。

## 五、判据（事先写死）

按 `evaluation/rule_stats.py::classify_rule` 的统一门槛，`min_samples = 100`、
`min_risk_atr = 0.5`（固定 1×ATR 止损，`risk_atr` 恒为 1.0）、`train_share = 0.7`。
BH-FDR 的 M 取台账 `family = divergence` 的 distinct `spec_hash` 数。

`Tier A/B` 需要同时满足：均值 > 0、lift > 0、train/holdout 同为正、
`p_adjusted < 0.10`、品种广度 ≥ 50%、周期一致性为真（单周期下恒为 None，
因此**本轮最高只能到 B**；A 需要第二周期验证，另行预注册）。

## 六、否证与提前终止

按顺序看，任一触发即终止，不再延长样本、不改参数重试：

| 顺序 | 条件 | 动作 |
| --- | --- | --- |
| 闸一（结构层，不计成本） | 本体方向命中率 ≤ 对照方向命中率 | **直接否决**：振荡器在价格结构之外没有加信息 |
| 闸二（样本） | 本体 n < 100 或对照 n < 100 | `INSUFFICIENT`，不判定，不得用其他周期替代 |
| 闸三（绝对期望） | 本体均值 ≤ 0 | `REJECTED` |
| 闸四（增量） | lift ≤ 0 | `REJECTED` |
| 闸五（稳健） | train/holdout 不同时为正 | 降为 `C`，不进入 paper |

闸一必须**先**跑：它不依赖成本与屏障，是最便宜的否证。

## 七、禁止事项（改了即违规，需新版本号）

1. 调整 k=3.5、MFI period=14、epsilon_atr=0.1、1×ATR / 2×ATR / 200 根中任何一个；
2. 更换折点源（尤其是改回 AlphaTrend zigzag）或振荡器；
3. 追加任何过滤条件（趋势方向、波动率、成交量、幅度、间隔根数、时段……）；
4. 把常规背离与隐藏背离合并成一个 spec 或互相借用结论；
5. 把对照组换成"同方向随机入场"；
6. 看到结果后改入场方式（例如改成极值限价单）——那是另一个假设，需新预注册；
7. 在同一段数据上跑多个 MFI period 后只报最好的一个。

## 八、记录方式

```bash
# 事实层单测（含 as-of 未来污染不变性）
uv run pytest tests/test_oscillators.py tests/test_divergence.py tests/test_divergence_report.py

# 三重验证
uv run pytest && uv run pyright && uv run ruff check .

# 首轮评估（闸一 → 闸二 → …）
uv run python -m chart_pattern_recognition.evaluation.divergence_report
```

产物：`evidence/divergence.json`、`evidence/samples/`、台账 `evidence/trials.jsonl`
（`family = divergence`）。

## 九、当前状态

- **2026-12-04**：预注册冻结，指纹 `af2c3814999445c7`。
  `core/oscillators.py`（11 项测试）与 `analysis/divergence.py`（29 项测试）已实现并全绿，
  含 as-of 未来污染不变性验证。
- **2026-12-04 首轮评估完成 → 两个 spec 全部 `REJECTED`，本预注册结案。**
  闸一（不计成本）即否决：隐藏背离本体命中 33.6% < 对照 35.8%；
  常规背离本体 31.2% < 对照 33.2%。MFI 背离在价格结构之外没有加信息。
  入场滞后中位 +4.10 ATR，与预注册时的结构实测（4.12 ATR）一致。
  详见 `.memory/05-research-log.md` 2026-12-04 条目。
- **不得**按第七节禁止事项回调参数重试；如需继续研究背离，必须新建版本并重新预注册。
