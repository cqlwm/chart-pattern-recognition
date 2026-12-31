# 预注册：AlphaTrend 突破翻转 × 三线无重叠（v2：结构止损 + 固定 3R）

**冻结时间**：2026-11-21
**对应模块**：`strategy/builtins/alpha_breakout_no_overlap.py`（v2.0.0）、
`evaluation/alpha_breakout_no_overlap_report.py`（输出名 `ALPHA_BREAKOUT_NO_OVERLAP_V2`）
**状态**：规则已冻结，待运行；v1（`.memory/20`）已 `REJECTED` 并保留，不覆盖其产物。

## 一、动机

v1 的出场是“每个反向突破根收盘平仓，无价格止损”，f1 在三个口径全部 `REJECTED`。
用户提出把出场改为结构止损 + 固定盈亏比：

> 做多信号出现时，以前面 AlphaTrend 腿的低点作为止损，配固定 3 倍盈亏比；
> 做空信号与之相反。

本轮只回答一个问题：**在 v1 完全相同的入场信号上，把出场换成“最近确认折点极值止损 +
固定 3R 止盈、取消反向无条件平仓”，净期望是否改变？**

明确**不**检验：入场规则、过滤器定义、腿数、折点参数、品种池、成本模型。

## 二、冻结规则（不得再改）

### 2.1 入场（与 v1 相同）

- 折点 = `zigzag_indicator(frame, atr_multiple=1.0, period=8)` 的已确认 `pivots`。
- `P_j.kind == LOW` → 新段向上 → 做多；`HIGH` → 做空；入场价 = `B = confirm_index` 根收盘。
- 过滤器 `require_no_overlap=1`：以 `P_j` 结尾的最近三条折点腿
  `P_{j-3}→P_{j-2}`、`P_{j-2}→P_{j-1}`、`P_{j-1}→P_j` 的价格区间
  `[min, max]` 满足 `max(下沿) > min(上沿)`（严格大于）才入场。
- `require_no_overlap=0` 关闭过滤器，每个确认根都入场。
- `invert=1` 只作镜像诊断。

### 2.2 止损（v2 新增）

- 做多：止损 = **最近一个已确认 `LOW` 折点**的 `price`；正常情况下就是 `P_j`。
- 做空：止损 = **最近一个已确认 `HIGH`** 的 `price`；正常情况下就是 `P_j`。
- 折点价格即该极值 K 线的 `low` / `high`，不取收盘。
- 止损入场后**固定不动**：不保本、不追踪、不按新折点收紧。
- 入场根收盘若已不在止损正确一侧（做多 `close <= stop`、做空 `close >= stop`），
  该笔 `R <= 0`，直接跳过，不入场。
- `invert=1` 时方向反转，止损取与反向后方向相反的最近确认折点
  （反向做多 → 最近 `LOW`；反向做空 → 最近 `HIGH`）。

### 2.3 止盈与出场（v2 新增）

- `R = |入场价 − 止损价|`；止盈 = 入场价 `+ risk_reward × R`（多）/
  `− risk_reward × R`（空）。
- 盈亏比由参数 `risk_reward` 配置，默认 **3**；预注册确认臂冻结为 3。
- 止损与止盈都按盘中 `low` / `high` 判定；同根双触按止损优先（引擎既有规则）。
- **取消**“每个反向突破根收盘平仓”。
- 持仓只由止损、盈亏比止盈结束；单仓 `SINGLE`，新的有效反向入场仍按引擎规则
  先平旧仓再开新仓（`ExitKind.REVERSE`）；帧末持仓丢弃（`DROP`）。

### 2.4 参数

| 参数 | 默认 | 说明 |
| --- | ---: | --- |
| `atr_period` | 8 | AlphaTrend ATR/MFI 周期 |
| `atr_multiple` | 1.0 | AlphaTrend 通道倍数 |
| `risk_reward` | 3.0 | 盈亏比（止盈 = 入场价 ± `risk_reward` × R），范围 0.5–10 |
| `require_no_overlap` | 1 | 0=关闭过滤器，1=三腿无重叠 |
| `invert` | 0 | 0=跟随新段，1=反向（镜像诊断） |

## 三、数据与成本

沿用 v1 三个口径，输出名加 `_V2`，不覆盖 v1 产物：

| 口径 | 周期/窗口 | 成本 | 用途 |
| --- | --- | --- | --- |
| 主检验 | 1h，2024-11-01 → 2026-11-01（150 天预热） | 往返 14bp | 与 v1 同窗口对照 |
| 确认窗口 | 1h，2021-01-01 → 2024-11-01 | 往返 14bp | 稳健性 |
| 1m 诊断 | 1m，2026-05-18 → 2026-11-18，无预热 | 0 | 毛信号方向，不可交易 |

## 四、统计与判据

- 必须报告：每个臂的 `n`、胜率、净均值/中位、按日聚类 95% bootstrap CI、总净、
  中位持仓根数、逐品种净均值、逐方向净均值、train/holdout；止损/止盈/反向/帧末
  出场计数。
- 状态词表沿用 v1：`INSUFFICIENT`（n<100）、`REJECTED`（净均值≤0）、
  `B`（正但未满足全部条件）、`A`（CI 下界>0 且 holdout>0 且正品种≥5/8）。
- 主判据：f1 必须为 `A`，且相对 v1 同窗口 f1 的净均值有正增量。
- v1 与 v2 入场完全相同，属于同信号配对比较；不得把 v1 的 `REJECTED` 直接当作
  v2 的证据，也不得用 v2 结果回改 v1 结论。
- 本报告不写 evidence、不写台账、不得据此上 paper/live。

## 五、禁止事项

看到结果后，禁止：

- 改止损定义（最近确认折点极值 → 中间腿/三腿极值/ATR 倍数）；
- 在预注册确认臂上改盈亏比（必须保持 `risk_reward=3`）；加移动止损/保本/分批出场；
  其他盈亏比只能作为探索性诊断，必须更换 `spec_hash`，不得当作本预注册的证据；
- 重新引入“反向突破无条件平仓”或改单仓规则；
- 因主检验为负而修改入场过滤器、腿数、品种池、窗口或成本后沿用同一规则指纹；
- 把 1m 零成本结果当作可交易证据。

## 六、实现对齐

- 策略版本：`alpha_breakout_no_overlap` v2.1.0（v2.0.0 为固定 3R 实现）；
  `spec_hash` 版本同步升为 2.0.0，并把 `exit` 规则与 `risk_reward` 写入指纹，
  避免与 v1 或其他盈亏比共用缓存/台账口径。
- 回归测试：`tests/test_strategy_breakout_no_overlap.py` 覆盖结构止损、3R 止盈、
  自定义盈亏比、非正盈亏比报错、错误一侧跳过、镜像止损、同根止损优先、
  无反向无条件平仓、前缀稳定。

## 七、复现

```bash
# 主检验（1h / 14bp / 2024-11 → 2026-11）
uv run python -m chart_pattern_recognition.strategy.alpha_breakout_no_overlap_report

# 确认窗口（1h / 14bp / 2021-01 → 2024-11）
uv run python -m chart_pattern_recognition.strategy.alpha_breakout_no_overlap_report \
  --start 2021-01-01 --end 2024-11-01 \
  --output-name ALPHA_BREAKOUT_NO_OVERLAP_V2_2021_2024

# 1m 零成本诊断
uv run python -m chart_pattern_recognition.strategy.alpha_breakout_no_overlap_report \
  --interval 1m --start 2026-05-18 --end 2026-11-18 \
  --fee 0 --slippage 0 --warmup-days 0 \
  --data-dir .data/klines-halfyear \
  --output-name ALPHA_BREAKOUT_NO_OVERLAP_V2_1M
```
