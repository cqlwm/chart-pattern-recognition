# 预注册：4h 对称三角形突破延续 v1

**冻结时间**：2026-12-03
**规则指纹**：`spec_hash = 901cd9fc08d2bc4c`
（由 `evaluation/convergence_base_rate.py::spec_hash()` 生成，任何参数改动都会改变指纹，旧指纹作废）
**假设编号**：`H-CONVERGE-001`
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）

---

## 一、假设

> 4h 已确认的对称三角形（`symmetric_triangle`），突破方向在确认后延续：
> 突破确认根收盘入场，1 ATR 止损、3R 目标，净期望 > 0。

探索段证据（**不计入验证**）：33 个 USDT 现货 4h、2017-08 → 2026-11，
n=114，净 +0.486R，block bootstrap（30 天块）95% CI [+0.078, +0.931]，
单侧 p=0.0063；n≥3 的 19 个品种中 14 个为正，9/9 年为正，
train/holdout +0.540/+0.367。

已知缺口：n=114 < 200；1h 扩品种后归零（+0.018R、holdout −0.026），
说明该效应只在 4h 成立，不能外推到低周期。

## 二、规则（不得再改）

| 项 | 取值 |
| --- | --- |
| 形态 | `PatternKind.SYMMETRIC_TRIANGLE`，`PatternStatus.CONFIRMED` |
| 形态参数 | `DEFAULT_PATTERN_SPEC` 全部默认值（`min_score=0.45` 等） |
| Zigzag | `zigzag_indicator` 默认参数 |
| 周期 | 4h |
| 方向 | `BULLISH → +1`，`BEARISH → -1`，`NEUTRAL` 跳过 |
| 入场 | `confirmed_at_index` 收盘价 |
| 止损 | 入场价 ∓ 1 × 入场 ATR（ATR period=8） |
| 目标 | 3R（入场价 ± 3 ATR） |
| 时间屏障 | 72 根 4h（12 天），按屏障收盘价出场 |
| 同根双触 | 按止损成交（保守） |
| 成本 | 单边 0.05% 手续费 + 0.02% 滑点，往返 14bp |

## 三、独立验证集（预注册后首次运行，不得调参）

1. **市场独立**：Binance USDT 永续（`Market.USDM`）4h，8 majors：
   BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK。
2. **周期独立**：spot 2h / 6h / 12h，从 1h 重采样，33 个 USDT 品种。

任一组独立验证一旦运行，只能读取结果，不能据此调整规则。

## 四、判据（事先写死）

1. 独立验证集与主样本（现货 4h 33 品种）均值 **同号**；
2. 合并后 n ≥ 200；
3. 合并块重采样（块长 30 天）95% CI 下界 **> 0**；
4. 跨品种广度：合并后 n≥3 的品种中 ≥ 50% 为正，8 majors 子集 ≥ 5/8；
5. train/holdout 同号。

全部满足 → 进入 paper 前向；任一不满足 → 否决，写研究日志，6 个月内不得重开。

## 五、否证与提前终止

- 独立验证集均值 ≤ 0 → 直接否决；
- 独立验证集 n < 30 → 只报描述、不判定，不得用主样本替代；
- 合并 CI 下界 ≤ 0 → 否决。

## 六、禁止事项（改了即违规，需新版本号）

1. 看到独立验证结果后改变目标 R（3R → 2R）、止损倍数或 horizon；
2. 更换周期、市场或品种集合后宣称同一结论；
3. 追加任何过滤条件（score、区间宽度、触碰次数、趋势、成交量……）；
4. 把上升楔形 / 下降楔形 / 1h 结果并入结论；
5. 在独立验证集上继续搜索子集或分箱。

## 七、记录方式

```bash
# 主样本（探索段，已消费）
uv run python -m chart_pattern_recognition.evaluation.convergence_base_rate \
  --market spot --interval 4h --symbols <33 个 USDT 现货>

# 独立验证：市场
uv run python -m chart_pattern_recognition.evaluation.convergence_base_rate \
  --market usdm --interval 4h \
  --symbols BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT,DOGEUSDT,ADAUSDT,LINKUSDT

# 独立验证：周期（2h / 6h / 12h，从 1h 重采样）
uv run python -m chart_pattern_recognition.evaluation.convergence_base_rate \
  --market spot --interval 2h --symbols <33 个 USDT 现货>
```

## 八、当前状态

- **2026-12-03**：五条判据全部满足（合并 spot 2h/4h/6h/12h：n=327、+0.414R、
  CI [+0.148,+0.719]、广度 21/27、train +0.531 / holdout +0.144），
  H-CONVERGE-001 通过，进入 paper 前向。
- **paper 台账**：`.data/trade-review/CONVERGENCE_FORWARD_LEDGER.jsonl`，
  按 `symbol:confirm_time` 幂等；只接受确认时间 ≥ 2026-12-03 00:00 UTC 的信号；
  结算口径与预注册一致（同根先止损、72 根屏障、14bp）。
- **首次运行**：行情已增量更新至 2026-12-03 04:00 UTC（33 个现货品种，TONUSDT
  拉取失败已跳过），前向记录 0 条。
- **运行方式**：

```bash
uv run python -m chart_pattern_recognition.evaluation.convergence_forward \
  --symbols <33 个 USDT 现货>
```

- **判定点**：paper 阶段不重复做统计显著性判定（独立验证已完成）；
  前向台账用于验证实时可执行性（信号确认、入场价、滑点、结算一致性）。
  若前向 n 达到 200，追加一次只读复核，不改变本预注册参数。
- **策略上线**：`symmetric_triangle_breakout` v1.0.0（`H-CONVERGE-001`，
  `intervals=("4h",)`，默认 `stop_atr=1.0`、`target_r=3.0`、`max_hold_bars=72`、
  `min_score=0.45`）。8 个 major 的现货 4h 回测与诊断逐笔一致（交易数、方向、`r_net`
  全部相同）；前端策略列表与回测接口由注册表自动提供。
- **2026-12-16 暂停（待新池子重新预注册）**：前向台账运行 13 天仍为 0 条，
  核算后确认这不是执行问题——8 个品种 13 天的期望事件数是 0.06 笔，该频率下
  `n≥200` 需要上百年。同日 L0.4 标的池筛选首次执行，新池子与旧 Top 100 只重叠
  45/100，旧样本不再是同一个标的集合。因此本预注册**暂停前向化**：规则不变、
  参数不调，但不得在旧池子上继续推进，也不得把新旧样本合并。
  后续在新池子上的对称三角形研究必须另立预注册，并改用
  `evaluation/bayes_forward.py` 的三态判定（`confirm ≥0.90` / `observe` /
  `reject ≤0.25`），阈值在预注册时冻结。详见 `.memory/05-research-log.md`
  2026-12-16 条目。


