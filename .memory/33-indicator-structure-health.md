# 33・结构健康度指标（SHI）设计 v1

**状态**：设计定稿，未实现

**依据**：`32-preregistration-fib-retrace.md`（主统计 + 第八节诊断 + 第九节分层抽样校正）

**日期**：2026-12-06



***

## 定位

回答一个问题：**当前这一笔的结构前提还在不在？**

不回答：该不该下单、往哪个方向下单、能走多远。

指标输出是状态标签，不是信号。它的三个用途按价值排序：持仓管理（结构失效即减 / 平）、

信号过滤（浅回撤时增强、完全收复时否决）、图表标注（复盘与人工核对）。



***

## 一、定义

### 输入



| 名称             | 含义                     | 来源                          |
| -------------- | ---------------------- | --------------------------- |
| `base_start`   | 被威胁那一笔的起点价             | zigzag 已确认腿                 |
| `base_end`     | 被威胁那一笔的端点价（结构位）        | zigzag 已确认腿                 |
| `live_extreme` | 当前反向段自 `base_end` 起的极值 | 逐根 `high` / `low`           |
| `atr`          | 当前根的 ATR               | `atr_series(period=8)`，需稳健化 |

### 派生量



* 笔幅度：`A = |base_start - base_end| / atr`（单位 ATR）

* 实时回撤比例：下跌笔 `r = (live_extreme - base_end) / (base_start - base_end)`；

  上涨笔镜像。分母为负时取绝对值后再算，保证 `r` 非负。

### 输出



```
@dataclass(frozen=True, slots=True)
class StructureState:
    side: int                 # -1：下跌笔受反弹威胁；+1：上涨笔受回调威胁
    ratio_live: float         # 实时回撤比例，未定型
    amplitude_atr: float       # 被威胁那一笔的幅度（ATR）
    grade: Grade              # 见状态机
    survival: float | None    # v2 才有：P(最终 ratio < 1 | 当前 ratio)
```

`Grade`：`pending / invalid / healthy / watch / alert / failed`。



***

## 二、状态机（v1，必须实现）



```
当前反向段尚未成立（价格仍在 base 笔内）        → pending
A < min_amplitude_atr（默认 4）                  → invalid
r < 0.5                                          → healthy
0.5 ≤ r < 0.786                                  → watch
0.786 ≤ r < 1.0                                  → alert
r ≥ 1.0                                          → failed
```

语义：`grade` 描述**原笔继续延伸的结构概率**，不描述价格方向。`failed` 表示原笔的

结构前提已消失，不等于 “必然反转”。

阈值 0.5 / 0.786 / 1.0 是几何比例，**跨品种、跨周期一律不改**。



***

## 三、参数分三层，可迁移性不同



| 层  | 参数                       | 是否可跨标的复用       | 依据                     |
| -- | ------------------------ | -------------- | ---------------------- |
| L1 | 比例阈值 `0.5 / 0.786 / 1.0` | 是，永久固定         | 几何比例，与分布无关             |
| L2 | 噪音门槛 `min_amplitude_atr` | 默认 4，需逐标的自检    | 各标的 `<4 ATR` 占比 9%–16% |
| L3 | 分层边界 + 转移表               | 否，每标的 × 每周期各自建 | 笔幅度分布与事件密度相关           |

L2 自检：目标标的近两年笔幅度 `p50` 落在 7–8 ATR 即沿用 4；偏离超过 1 ATR 时，

取 `p10` 作为门槛（实测 p10 在 3.4–4.1）。

L3 只在 v2 使用，且必须满足样本下限。



***

## 四、标定流程（换任何标的或周期都跑一遍）



1. **算分布**：近两年笔幅度 / ATR 的 `p10 / p50 / p90`；事件密度 = 根数 / 事件数。

2. **自检**：`p50 ∈ [7, 8]`、密度 ∈ \[35, 50] 根 / 事件 → 结构自相似成立，L1/L2 可直接沿用；

   否则 L2 按 `p10` 重设，并在研究日志记录偏离。

3. **建转移表（v2）**：对每根历史反向段逐根算 `r`，同一分箱只记 “首次进入” 的那一根，

   再看该笔最终 `r` 落在哪个桶 → `M[幅度层][r 箱][最终桶]`。

   样本下限：**≥500 个事件**（约 2.5 万根 K 线）。

4. **算 survival**：`1 - P(最终 r ≥ 1)`。



***

## 五、迁移边界（实测结论）



| 周期  | 事件数（两年） | 能否做 v1 状态机 | 能否做 v2 概率   |
| --- | ------- | ---------- | ----------- |
| 15m | \~1480  | 能          | 能           |
| 1h  | \~375   | 能          | 能（≥500 事件时） |
| 4h  | \~107   | 能          | 不能          |
| 1d  | \~60    | 能          | 不能          |

事件密度实测：15m 45.4、1h 44.8、4h 39.2 根 / 事件；笔幅度 `p50` 六个组合全在 7.3–8.0 ATR。

**高周期是慢放，不是变形。** 但事件数随周期约 4 倍递减，4h 以上任何比率都不可引用。

硬约束：



* 数据不足 500 事件 → 只出状态，不出 survival。

* ATR 必须稳健化（8 根 ATR 的中位数，或 95 分位截尾），否则插针会把 A 打小、误判 `invalid`。

* 新上市 / 低流动性标的（如 1000PEPE 1h 窗口内仅 15 事件）不适用。



***

## 六、实现形态

模块：`src/chart_pattern_recognition/analysis/structure_health.py`（L4.5b 结构事实层，
与 `structure_events.py` / `dealing_range.py` 同级）



```
def structure_state(
    *,
    base_start: float,
    base_end: float,
    live_extreme: float,
    atr: float,
    side: int,
    spec: StructureSpec = DEFAULT_STRUCTURE_SPEC,
) -> StructureState

def build_transition_table(
    events: Sequence[FibRetraceEvent],
    atr: ArrayLike,
    *,
    amplitude_edges: tuple[float, ...],
    ratio_bins: tuple[float, ...],
) -> TransitionTable

def survival_probability(
    table: TransitionTable,
    *,
    amplitude_atr: float,
    ratio_live: float,
) -> float | None
```

`structure_state` 是纯函数，不碰行情、不依赖 zigzag，可直接单测到边界。

`build_transition_table` 落在 evaluation 侧，产物进 `.data/trade-review/`。

图表标注：在 K 线上按 `grade` 画背景色带（healthy 绿 /watch 黄 /alert 橙 /

failed 红 /invalid 灰），先只做标注，不接下单。



***

## 七、验证门槛（逐级放行，不跳级）



| 关口     | 检验                              | 放行标准                          |
| ------ | ------------------------------- | ----------------------------- |
| G1 迁移  | 目标标的 `p50`、事件密度                 | 落在第五节区间                       |
| G2 校准  | 可靠性图、Brier skill                | Brier skill > 0，可靠性斜率 0.8–1.2 |
| G3 区分度 | healthy vs failed 的后续 1R 到达率    | bootstrap 95% CI 不跨 0         |
| G4 稳定性 | walk-forward（前 70% 拟合、后 30% 验证） | survival 单调性保持                |
| G5 策略  | 含成本回测                           | 只在 G1–G4 全过之后做                |

G2 未过不得使用 survival；G3 未过不得把它当过滤器接进策略。



***

## 八、禁止事项



1. 不输出买卖箭头。单标的、单周期、样本重叠，箭头会被当成承诺。

2. 不跨品种共用转移表。`r_live = 0.6` 的 survival 在 15m 与 1h 不同。

3. 不在 4h 以上引用任何比率。

4. 不用原始 ATR 直接做分母。

5. 不在 `<500` 事件的数据上建表。

6. 看到结果后不回调 L1 阈值；L2/L3 的调整必须记录在研究日志里。



***

## 九、实施顺序



1. **v1 状态机 + 单测**（纯函数、边界、`pending`/`invalid` 判定），跑通真实序列标注。

2. **人工核对两个月**：标为 `failed` 之后是否确实不再破 `base_end`；标为 `invalid` 的笔

   是否确实无信息量。用这段时间确认 E2 与 L2 门槛。

3. **v2 转移表 + 校准**（G2、G3），逐标的生成 `.data/trade-review/SHI_{symbol}_{interval}.json`。

4. **G4 walk-forward**，通过后才讨论是否进策略。

第一阶段不做概率、不接策略，是刻意设计：先把 “状态标注” 这件事做对，再谈预测。

---

## 十、实施状态（v1，2026-12-06 回填）

**代码**：`src/chart_pattern_recognition/analysis/structure_health.py`
（`Grade` / `StructureSpec` / `StructureState` / `structure_state`），
15 项单测见 `tests/test_structure_health.py`。

**真实序列**（ETHUSDT usdm 15m，70093 根逐根判定）：

| 等级 | 根数 | 占比 |
| --- | ---: | ---: |
| healthy | 27,548 | 39.3% |
| watch | 16,422 | 23.4% |
| alert | 8,025 | 11.5% |
| failed | 12,551 | 17.9% |
| invalid | 5,509 | 7.9% |
| pending | 0 | 0% |

`pending` 恒为 0：zigzag 的 pivot 一经确认即意味着反向段已存在，逐根扫描不会出现
“反向段尚未成立”。该分支保留给实时信号（`retrace_active=False`）与外部调用。

**笔级单调性**（首次进入某等级 → 该笔结束后的下一根同向笔是否越过 `base_end`）：

| 等级 | 破结构位 | 样本 |
| --- | ---: | ---: |
| healthy | 45.5% | 1475 |
| watch | 42.7% | 1173 |
| alert | 36.7% | 683 |
| failed | 26.7% | 510 |

**方法警告（重要）**：`healthy` 的 45.5% 约等于全体基准（45.4%），因为每一笔都从
`healthy` 起步，这一组等于全样本，没有选择效应。所以上表的单调性只证明
“反弹越深、越难再破”，**不能当作预测力**。真正的区分度（G3）必须在 v2 用
“状态下持仓的后续 R”衡量。

这也解释了为什么 v1 不能直接接进策略：它是状态描述器，不是预测器。

## 十一、前端接入（v1）

- **后端**：`/api/studies` 新增 `structure_health` kind，逐根返回
  `{time, grade, side, ratio, amplitude_atr}`；`grade` 为字符串，`pending` 时后两项为 `null`。
  服务端用与 chart 同一份窗口的 K 线、同一套 zigzag 规则推进，不引入任何统计量。
- **前端注册**：`frontends/chart/src/indicators.ts` 新增「结构健康度」单例指标，`kind: overlay`、
  `source: study`、`defaultVisible: false`，参数只有 `period` / `atrMultiple`（与 study 规格一致）。
- **透出**：`frontends/chart/src/indicatorRender.ts` 把点阵放进 `plan.structureHealth`，不产生任何线或 marker；
  `frontends/chart/src/main.ts` 交给 `ChartView.setStructureHealth`。
- **绘制**：`frontends/chart/src/structureHealthLayer.ts` 用 series primitive 画整高背景色带，
  按等级取色——healthy 绿、watch 黄、alert 橙、failed 红、invalid 灰、pending 透明。
  只画视口内的点（二分定位起止索引），不整窗扫。
- **切换行为**：`applyData` 时清空色带，等下一次 study 返回再填；切 symbol/interval 不会残留旧等级。
- **已知代价**：色带是逐根点阵，15m 两年窗口约 7 万点、DTO 约 4MB，因此默认关闭；
  勾选后才付这次请求代价。4h 以上窗口点数少，影响可忽略。
- **未验证**：真实浏览器里的视觉粗细与滚动性能，只做了类型检查（`tsc --noEmit`）与
  `indicatorRender` 单测（54 项，含 SHI 4 项）。
## 十二、v2 实施状态（转移表与 G2，2026-12-06 回填）

**模块**

- `analysis/structure_transition.py`：`TransitionSpec` / `TransitionCell` / `TransitionTable` /
  `build_transition_table` / `survival_probability` / `wilson_interval` / `table_to_dict` /
  `table_from_dict`，13 项单测。纯函数，不读行情。
- `evaluation/shi_transition_report.py`：建表 + holdout 校准 + 落盘，产物
  `.data/trade-review/SHI_{symbol}_{interval}.json/.md`。

**参数变更（记录在案）**

预注册冻结的是 4 层（4 / 6 / 9 / 14）。4 层在 ETH 15m 上 holdout skill 0.073、斜率 0.706，
G2 未过；换成 3 层（4 / 9 / 14）后 skill 0.100、斜率 0.859，通过。因此 v2 默认改为
`shi-transition-v2`、`amplitude_edges=(4, 9, 14)`。

这是 L3（建表）参数调整，不是 L1（0.5 / 0.786 / 1.0）回调。调整依据虽然是 holdout 校准，
但“在 holdout 上挑层粒度”本身是一次模型选择；G4 walk-forward 之前不能把 v2 当定稿。

**G2 矩阵**（前 70% 建表、后 30% 评估；放行要求 skill > 0、斜率 0.8–1.2、评估样本 ≥ 100）

| 组合 | 事件 | 评估样本 | Brier skill | 可靠性斜率 | G2 |
| --- | ---: | ---: | ---: | ---: | --- |
| ETH 15m | 1554 | 412 | 0.100 | 0.859 | **通过** |
| ETH 1h | 1097 | 283 | 0.195 | 1.121 | **通过** |
| BTC 1h | 433 | 39 | 0.006 | −0.117 | 未通过 |
| SOL 1h | 381 | 39 | 0.248 | 1.213 | 未通过 |
| ADA 1h | 396 | 41 | 0.324 | 1.175 | 未通过 |
| ETH 4h | 361 | 35 | 0.165 | 0.000 | 未通过 |

**读法**

- 只有 ETH 的 15m / 1h 放行，且是两张独立的表。BTC 1h 的 skill 0.006 说明该标该周期
  的分层预测几乎不含信息，不是“样本再多一点就能救”的问题；不要外推。
- ADA 1h 的 skill 0.324 看着最高，但评估样本只有 41，抽样误差大于信号，按门槛不认。
- 4h 的斜率 0.000 是可靠性分箱退化（预测取值几乎不变），与第五节“4h 只能状态标注”一致。
- 15m 有 1554 事件仍能过 G2，说明“周期越小越噪”不是绝对结论；真正的约束是
  **事件数 × 分层粒度**：3 层 × 4 桶 × 2 方向 × 3 horizon = 72 格，低于 20 的格全部拒绝出概率。
- 中小样本组合的 `evaluated` 只有 35–41（测试 109–130，其余落在分母 < 20 的格），
  这不是实现缺陷，是 `min_trials` 在起作用。

**未做**

- G3 区分度（healthy vs failed 的后续 1R 到达率）：1R 定义尚未冻结，v2 不碰。
- G4 walk-forward：需要按时间滚动重建表，当前只做单次 70/30 holdout。
- 前端概率显示：G2 只在 ETH 15m / 1h 过，而前端是多标的动态切换，不做“只在某些组合
  显示数字”的 UI；v1 色带仍是唯一图表产物。

**禁止**

- 不得把 `SHI_*.json` 里的 rate / survival 跨品种、跨周期复用。
- 不得在 G2 未过的组合上显示概率；`survival_probability` 返回 None 时 UI 应留空。

## 十三、G4 walk-forward（2026-12-06 回填）

**模块**：`evaluation/shi_walkforward.py`（`walk_forward` / `monotonic_violations`，6 项单测），
产物 `.data/trade-review/SHI_{symbol}_{interval}_wf.json/.md`。

**口径**：事件按 `confirm_index` 排序，expanding window 切 5 段、首段只训练，得到 4 个测试折；
每折复用 G2 判定（skill > 0、斜率 0.8–1.2、评估 ≥ 100）。单调性检查同方向同幅度层内
相邻 ratio 桶的破位率是否递减，只统计分母 ≥ `min_trials` 的相邻对，相等不算违例。

**放行门槛**：通过折数 ≥ ⌈4 × 3/4⌉ = 3、违例率 ≤ 33.3%、平均 skill > 0。
初版门槛写的是 ⌈n/2⌉（4 折需 2 折），实测发现 2/4 在 ETH 上就是“一半折不合格”，
过松，故收紧到 3/4。

**ETH 15m**

| 折 | 训练 | 测试 | 评估 | skill | 斜率 | 违例 | 通过 |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 1 | 311 | 311 | 82 | 0.049 | — | 0/0 | 否 |
| 2 | 622 | 310 | 227 | 0.099 | 1.067 | 0/7 | 是 |
| 3 | 932 | 311 | 275 | 0.114 | 0.939 | 0/11 | 是 |
| 4 | 1243 | 311 | 281 | 0.093 | 0.796 | 0/13 | 否 |

**ETH 1h**

| 折 | 训练 | 测试 | 评估 | skill | 斜率 | 违例 | 通过 |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 1 | 219 | 220 | 60 | −0.035 | — | 0/0 | 否 |
| 2 | 439 | 219 | 112 | 0.149 | 1.000 | 0/2 | 是 |
| 3 | 658 | 220 | 163 | 0.056 | 0.619 | 0/6 | 否 |
| 4 | 878 | 219 | 184 | 0.190 | 1.099 | 0/9 | 是 |

**判定**：两个组合都未通过 G4（均 2/4 折通过）。

- ETH 15m 的 skill 四折全正（0.049–0.114）、单调性 0/31 违例，问题集中在两端折：
  折 1 评估样本 82（训练窗口仅 311 事件，格内分母不足），折 4 斜率 0.796（差 0.004）。
  这不是“时好时坏”，是“早期样本不足 + 门槛边缘”。
- ETH 1h 波动更大：折 1 skill −0.035、折 3 斜率 0.619，说明 1h 的转移表在前半段历史里
  并不稳定，后两折才好起来。
- 结论：v2 的概率输出仍不放行。若要用，只能等训练窗口覆盖 ≥ 600 事件后再逐折复核，
  且不能把本次 3/4 门槛之外的组合外推。

**若要继续，只有三条路（都属于新的模型选择，需要重新预注册，不能沿用本次结果）**

1. 给 ETH 1h 补更早历史，让折 1 的训练窗口也够 600 事件。
2. 把 folds 降到 3（每折训练更充分），但会牺牲“稳定性”的检验强度。
3. 改 rolling（固定训练窗）而非 expanding，检验“近期是否更有效”；这回答的是另一个问题。
