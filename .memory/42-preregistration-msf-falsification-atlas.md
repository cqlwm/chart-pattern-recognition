# 预注册：MSF 事实层证伪 atlas v1

**冻结时间**：2026-12-07
**规则指纹**：`b971e65565016cef`（`msf-atlas-v1`；参数串见文末，改动任一参数即变）
**研究编号**：`R-MSF-FALSIFY-001`
**统计族**：`msf-falsify`（预算 40，已用 0）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**对应框架**：`.memory/34-market-structure-framework.md`（`msf-v1.7`）

---

## 一、问题

MSF 已经在 4h level BOS 上做过一次增量检验（R-MSF-INCR-001）：把“同根同方向同
level 的 MSF trend 突破”当作处理，diff = +0.007R、CI [−0.117,+0.127]，判
**无可用增量**。但那一次只检验了“MSF trend 突破存在/不存在”这一个二元处理。

本轮的提问更窄，也更彻底：

> 在同一个 level 破位事件上，**当前可见的 MSF 状态**（方向、BOS/CHoCH、形状趋势、
> 重叠比、末笔级别、破位强度、确认滞后）里，是否存在任何一个分桶，其前向净 R
> 显著高于同品种同年其余破位？

**这不是正向假设，而是一次封顶的证伪扫描。** 27 个格子事先写死；跑完只回答
“有没有格子活下来”。没有格子活下来，就关闭这条 vein；有格子活下来，也只登记
线索，不得写成候选或 edge。

## 二、为什么是这套格子

- **4h only**：1h 的单折点 level 突破已在成本后失败（R-STRUCTURE-BREAK-001），
  4h 是同一族里唯一还有候选的周期（R-BOS-DIR-001）。加入 1h 会把预算翻倍，
  且在已知失败的周期上重复取样。
- **只保留破位时已有可见确认结构的事件**：atlas 问的是“可见 MSF 状态”的条件
  信息；没有状态的事件不进入样本。覆盖率（可用/全部 level 破位）在报告里单列，
  但不作为通过条件。
- **分桶边界复用 R-MSF-BREAK-001**：破位距离 `<0.25 / 0.25–0.75 / ≥0.75`、
  确认滞后 `≤2 / 3–10 / >10`、重叠比 `<0.25 / 0.25–0.75 / ≥0.75`，都是上一轮
  预注册里写死的口径，不在本轮回调。级别边界来自 `LegDegree` 的 4/6/9/14 ATR。
- **状态取“破位根当时最近一个已确认结构”**（`known_at < 破位根`），不是被破
  level 所属的那个结构。理由：level 破位与三笔结构不是同一个对象；本问的是
  “破位发生时，交易者能看到的 MSF 状态是否有条件信息”。

## 三、口径（不得再改）

| 项 | 取值 |
| --- | --- |
| 市场 | Binance spot（不含资金费） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、BNBUSDT、XRPUSDT、DOGEUSDT、ADAUSDT、LINKUSDT |
| 周期 | 4h |
| 区间 | 各品种全部缓存历史，不做日期截断 |
| 折点 | `zigzag_indicator`；AlphaTrend `atr_multiple=1.0`、`period=8` |
| 基线事件 | `structure_breakout.detect_structure_breaks` 的 4h level 突破（BOS + CHoCH）；`buffer_atr=0`、`reclaim_bars=3`；只保留破位时已有可见确认结构的事件 |
| 状态 | `build_structures` 中 `status=confirmed` 且 `known_at < 事件.index` 的最近一个结构；没有可见结构的事件不进入样本 |
| 入场 | 破位根**收盘价** |
| 屏障 | 1 ATR 止损 / 2 ATR 目标 / 60 根 |
| 成本 | 14bp 往返（taker 5bp×2 + 滑点 2bp×2） |
| 对照 1 | 同品种、同方向、事件时间范围外扩 2000 根内均匀取点，事件数 5 倍，同屏障 |
| 对照 2 | 同品种、同年、其余破位（格子的补集），按层内置换匹配 |
| 主统计 | 格子均值、时间块 bootstrap 95% CI（块长 60 根）、相对随机对照的超额 CI |
| 置换 | 层内（品种 × 年）重排“是否属于本格”，2000 次，单侧 p |
| FDR | Benjamini-Hochberg；M = 台账 `msf-falsify` 的 distinct spec_hash 数 |
| 最小样本 | n ≥ 30；不足标 INSUFFICIENT，不参与 FDR 与判定 |
| SESOI | +0.10R |

### 3.1 27 个格子（事先写死）

| fact | 格子 | 代码映射 |
| --- | --- | --- |
| `direction` | short / long | −1→0，+1→1 |
| `kind` | BOS / CHoCH | BOS→0，CHoCH→1 |
| `bias` | falling / flat / rising | −1→0，0→1，+1→2 |
| `shape` | rising / falling / converging / expanding | 0/1/2/3 |
| `overlap` | na / <0.25 / 0.25–0.75 / ≥0.75 | na→−1，其余 0/1/2 |
| `degree` | na / minor / small / medium / large / major | na→−1，其余 0–4 |
| `break_distance_atr` | <0.25 / 0.25–0.75 / ≥0.75 | 0/1/2 |
| `bars_since_confirm` | ≤2 / 3–10 / >10 | 0/1/2 |

合计 2+2+3+4+4+6+3+3 = **27 格**。`overlap:na` 指结构存在但三笔无共同重叠区；
`degree:na` 指末笔幅度不可归一化，不是“没有结构”。格子的 `spec_hash` 覆盖
fact、边界、周期、屏障、成本、基线事件与种子；同一格重跑不增加 M。

## 四、判定（每格独立，事先写死）

一格标 **SURVIVES** 必须同时满足 6 条：

1. `n ≥ 30`；
2. 净 R 均值 > 0；
3. 时间块 bootstrap 95% CI 下界 > 0；
4. 相对同方向随机对照的超额 95% CI 下界 > 0；
5. 层内置换 p 经 BH 校正后 `p_adj < 0.05`；
6. 均值 ≥ +0.10R（SESOI）。

任一失败 → **KILLED**；`n < 30` → **INSUFFICIENT**。

**本轮结论只有两种：**

- 0 格 SURVIVES → “MSF 事实层在 4h level 破位上无可观测条件增量”。关闭
  `msf-falsify` family，不再枚举；MSF 维持事实/描述层。
- ≥1 格 SURVIVES → 登记为**线索**，必须另立预注册，在未参与数据或前向 paper
  上检验。**不得**把 SURVIVES 写成候选、edge、可交易信号，也不得直接写策略。

## 五、禁止事项（改了即违规）

1. 看到结果后合并格子（例如 large+major）、改分桶边界或增删格子；
2. 按品种、年份、方向剔除样本救活某格；
3. 调整 n_perm、seed、SESOI、块长或成本口径；
4. 把 4h spot 结果外推到 1h、永续或其他市场；
5. 把 2026 当作 OOS（它已在样本内，且 R-PERP-BOS-001 显示 2026 转负）；
6. 把 SURVIVES 直接读成 edge、写成策略或上 paper/live；
7. 在 `msf-falsify` 之外对同一批格子再补一轮，绕过预算；
8. 用 `pivot.index` 代替 `confirm_index`，或把 provisional 结构当已知。

## 六、已知偏差（事先写死）

1. **格间高度相关**：27 格共享同一批 1277 个事件，且格子互相嵌套；BH 在正相关
   下偏保守，但仍按 27 计，不做额外放宽。
2. **前向窗口重叠**：同一时间块的多个事件结果相关；块 bootstrap 只部分校正，
   有效样本小于 n。
3. **条件不是随机分配**：置换 p 只回答“同层内是否不同”，不是因果效应。
4. **状态对象与被破对象不同**：状态取最近确认结构，可能与被破 level 所属的
   折点/结构无关；这正是“可见状态”的定义，但不能解释成“该结构被突破”。
5. **方向/kind 格子的补集对照会换方向**：例如 long 格的补集主要是 short；
   因此另设同方向随机对照，且判定同时要求超额 CI 下界 > 0。
6. **spot 无资金费**：不能直接外推永续。
7. **多品种历史长度不一**：SOL/DOGE 等起始晚，分年层内样本不均。
8. **4h 单周期**：没有周期一致性检验；本轮的定位是封顶证伪，不是选策略。
9. **样本被限定为“已有可见结构”的破位**：早期没有确认结构的 level 破位被排除；
   覆盖率在报告汇总里单列，不改判定，但样本构成与全部 level 破位不同。

## 七、记录方式

```bash
# 纯函数单测
uv run pytest tests/test_msf_atlas.py tests/test_msf_falsify_report.py

# 跑 atlas（会写 evidence/trials.jsonl 与报告）
uv run python -m chart_pattern_recognition.evaluation.msf_falsify_report

# 三重验证
uv run pytest && uv run pyright && uv run ruff check .
```

产物：`.data/trade-review/MSF_FALSIFY_ATLAS.md/.json`。
台账：`evidence/trials.jsonl`，`family=msf-falsify`，每格一行。

## 八、当前状态（回填，不回改上文）

- 2026-12-07：预注册冻结；尚未计算任何收益。
- 2026-12-07 首次执行：见 `.memory/05-research-log.md` 的 `R-MSF-FALSIFY-001`。
  4h 全部 level 破位 1,277，可用 1,269；**0 SURVIVES / 25 KILLED /
  2 INSUFFICIENT**；最小 p_adj 0.7219（overlap:wide、degree:minor）；台账
  `family=msf-falsify` 27 行，global M 22→49。
- 执行时记录：`bias` 是 `shape` 的派生量，`bias:rising`≡`shape:rising`、
  `bias:falling`≡`shape:falling`，实际独立格为 25；本轮仍按 27 计 M，
  只会更保守，不回改格子表。

## 九、规则指纹参数串

```text
msf-atlas-v1|msf-v1.7|interval=4h|base=level_break_state|stop=1.0|target=2.0|horizon=60|fee=0.0014|ratio=5|seed=20261209|cells=direction2,kind2,bias3,shape4,overlap4,degree6,distance3,since3|edges=distance:0.25/0.75|overlap:0.25/0.75|since:2/10|min_n=30|perm=2000|boot=2000|sesoi=0.10|fdr=bh|split=none
```
