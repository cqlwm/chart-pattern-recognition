# 结构图谱计划（Phase 1）：AlphaTrend Zigzag 结构寻优

> 状态：Phase 1 完成（2026-12-09），结果为负；见
> `.memory/50-structure-atlas-findings.md` 与
> `.memory/51-preregistration-atlas-1h-failed-breakdown.md`。
> 目标：从已确认 Zigzag 结构中系统性地寻找“未来 N 笔方向有优势”的候选 motif，
> 为后续预注册与独立验证提供候选清单，而不是直接产出交易策略。
> 边界：本阶段只做**描述性研究**，不写 `evidence/`、不追加台账、不注册策略、
> 不修改任何 Tier；所有产物写 `.data/trade-review/`。

## 一、为什么做、不做什么

### 背景

- 前期已证伪：包含结构顺势延续、趋势线回踩/突破、SMC 扫单/订单块、Fib 回撤延续、
  收敛内破 1:1/2:1/3:1 等。共同问题不是“形态不够复杂”，而是：
  确认滞后、同锚点基线缺失、多重检验、成本占比。
- 本计划把“找形态”拆成两步：先做**结构图谱**（描述性、生成假设），
  再对少量 motif 做**预注册 + 独立样本验证**（证明）。
- 匹配算法不是瓶颈；瓶颈是零假设、样本切分和成本。

### 本阶段不做

- 不做全组合参数搜索，不按 holdout 结果调阈值。
- 不把图谱里的高 lift 直接当证据或策略。
- 不使用未来折点定义结构；结构只在最后折点 `confirm_index` 可知。
- 不使用深度学习 / 高维 kNN；样本量与 regime 漂移不支持。

## 二、冻结口径

### 数据

- 市场：`usdm`（USDT 永续）。
- 品种：`BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT, DOGEUSDT, ADAUSDT, LINKUSDT`。
- 周期：`5m, 15m, 1h, 4h`；缺失缓存跳过并记录，不触网补数。
- Zigzag：`zigzag_indicator` 默认 `atr_multiple=1.0, period=8`；只使用 `confirmed=True`
  且 `confirm_index <= settled_index` 的折点，`settled_index = len(bars) - 2`。

### 结构窗口

- 以连续腿组成窗口，腿数 `L ∈ {3, 4, 5, 6}`。
- 窗口终点折点即锚点；锚点 `confirm_index` 是结构可知时点。
- 每条腿的 token：
  - 端点标签：`HH / HL / LH / LL / EQH / EQL`（`pivot_label`，ATR(8)，epsilon 0.1）。
  - 幅度桶：`amp_atr = |end_price - start_price| / ATR[end_index]`，
    桶边界 `<2 / 2–4 / 4–8 / ≥8`。
  - 方向由标签与折点类型隐含，不额外编码。
- 主图谱只用 `L + 标签 + 幅度桶`；重叠/包含、时长、HTF 趋势作为第二阶段分层变量，
  不进入主 alphabet，避免组合爆炸。

### 未来结果

- 结构结果（主）：从锚点 `confirm_index` 的收盘价起，未来 `N ∈ {3,5,7,9}` 笔
  已确认腿的净位移 `(end_price - anchor_close) / ATR[anchor_confirm]`；
  `up = net > 0`；右截尾样本记 `observed=False`，不进分母。
- 交易结果（辅）：锚点确认根收盘入场，固定 `1 ATR` 止损、`1R/2R/3R` 目标、
  `60` 根时间屏障、同根双触按止损、14bp 往返成本；输出净 R。
- 基线：同品种 × 周期 × 锚点折点类型（HIGH/LOW）× 腿数 `L` 的无条件分布；
  `lift = 事件 up 率 − 基线 up 率`。报告必须同时给 n、Wilson 95%、品种广度、分年。

### 样本与门槛

- 描述性 cell：`n >= 30` 才展示比率；`n < 30` 标 `INSUFFICIENT`。
- 候选 motif 入围：`n >= 30`、`lift > 0`、broadth `>= 4/8`、
  discovery/holdout 同号（时间切分 2025 / 2026）。
- 正式证据门槛（本阶段不触发）：`n >= 200`、block bootstrap CI 下界 > 0、
  扣成本净均值 > 0、广度 `>= 5/8`、预注册 spec hash 冻结。

## 三、阶段与交付

### P0 盘点与规格冻结（完成）

- 盘点 8 品种 × 4 周期的缓存覆盖：5m/1h/4h 全部 8 品种可用；
  15m 只有 BTC（2026-07 起）与 ETH（2024-12 起），其余 6 个缺失，
  本阶段默认只跑 5m/1h/4h，15m 缺口记录在案。
- 读 `analysis/structure_stats.py`、`evaluation/structure_stats_report.py`，
  确认可复用 `pivot_label` / `atr_series` / `zigzag_indicator` / Wilson 口径；
  三笔窗口分类不复用，因为图谱需要 3–6 条腿。
- 冻结本文件的 alphabet、窗口、结果与基线口径。
- 交付：本计划文档 + 数据覆盖清单（写入报告 JSON）。

### P1 结构图谱扫描器（完成）

- 新增 `src/chart_pattern_recognition/analysis/structure_atlas.py`：
  - `AtlasSpec` / `StructureToken` / `AtlasWindow` / `AtlasForward` / `AtlasScan`；
  - `build_atlas_windows(symbol, interval, pivots, atr, *, settled_index, spec)`；
  - `measure_atlas_forward(scan, window, close, atr)`；
  - 纯函数，不 import `server/`、`evaluation/`。
- 测试：窗口构造、token 桶边界、锚点 confirm、未来右截尾、NA 标签过滤、
  无效 ATR、空样本；`tests/test_structure_atlas.py` 10 项全绿。
- 交付：模块 + 测试 + pyright/ruff 全绿。

### P2 图谱报告（8 品种 × 5m/1h/4h）

- 新增 `src/chart_pattern_recognition/evaluation/structure_atlas_report.py`：
  - 只读 `.data/klines/usdm/`，按品种 × 周期扫描；
  - 聚合 `L × 符号串` 的 n / up 率 / lift / Wilson / 广度 / 分年；
  - 交易口径 `1R/2R/3R` 净 R 留给 P3 的候选（全窗口逐笔模拟成本过高，
    且图谱本身只回答方向概率）；
  - 写 `.data/trade-review/STRUCTURE_ATLAS_{market}_{interval}.md/.json`。
- 报告开头明确“描述性、非证据、未预注册”。
- 交付：3 份周期报告 + JSON 明细；15m 因缓存不足跳过。

### P3 候选 motif 清单与预注册草案（完成，负结果）

- 从图谱中按 `lift`、n、广度、分年稳定性筛出 5–10 个候选；
- 每个候选写清经济逻辑（为什么这个结构可能有效），排除纯数据挖掘；
- **预声明交易翻译诊断**（1 ATR 止损、1R/2R/3R、60 根、14bp）显示：
  - 5m 候选成本/R ≈ 0.6，净均值 −0.48 ~ −0.65R；
  - 1h 候选 A 成本/R 0.144，净均值仍为 −0.17 ~ −0.19R；
  - 4h 0 候选。
- **结构止损复核**（用户质疑后补做）：结构止损风险中位 4.5 ATR，
  按 0.5–3 ATR 上限会跳过全部 A/B/D；放宽到 8 ATR 后，1h A
  样本内翻正（1R +0.147R、2R +0.198R、3R +0.230R），但广度仅 2–3/8，
  2025/2026 不稳定；5m B/D 仍为负或打平，C 显著为负。
- 因此不写“3 份看起来有希望”的草案；改为：
  - `.memory/50-structure-atlas-findings.md`：候选清单 + 1 ATR 诊断 +
    结构止损复核 + 负结果；
  - `.memory/51-preregistration-atlas-1h-failed-breakdown.md`：仅保留 1 份
    forward-only 草案（1h A + 结构止损 + 3–6 ATR 风险 + 200 根），
    旧样本不得复用。
- 5m B/C/D 标 `KILLED (diagnostic)`；1h A 标 `REGISTERED / FORWARD_ONLY v2`。
- 交付：候选清单 + 负结果 + 1 份 forward-only 草案 + 研究日志一条。

### P4（可选）冻结候选的诊断性 holdout（跳过）

- 不执行旧样本 holdout：1h A 的结构止损版本在旧样本上已是正净值，
  再用同一批样本做 holdout 只会自我确认，不是独立验证。
- 1h A v2 只能在新数据上前向验证（冻结日 2026-12-09），旧样本不再使用。
- 留待用户醒来后决定是否启动 forward-only 台账。

## 四、执行顺序与停止条件

1. P0 → P1 → P2 → P3；每步先测试后实现，每步结束跑三重验证。
2. 任一周期缺缓存：记录并跳过，不阻塞其他周期。
3. 停止条件：P2 的 4 份报告生成、P3 的候选清单与 3 份草案写完、
   研究日志更新、`pytest/pyright/ruff` 全绿。
4. 若同一阻塞连续 3 轮无法推进，标记 blocked 并说明原因。

## 五、进度记录

| 时间（UTC） | 阶段 | 状态 | 备注 |
| --- | --- | --- | --- |
| 2026-12-09 | P0 | 完成 | 缓存：5m/1h/4h 全 8 品种；15m 仅 BTC/ETH |
| 2026-12-09 | P1 | 完成 | `structure_atlas.py` + 10 项测试，pyright/ruff 全绿 |
| 2026-12-09 | P2 | 完成 | 5m 681k 记录 / 3959 cells / 311 候选；1h 231 cells / 3 候选；4h 0 候选 |
| 2026-12-09 | P3 | 完成（负） | 预声明 1 ATR/60 根翻译全部为负；仅留 1 份 forward-only 草案 |

## 六、风险与边界

- **过拟合**：图谱是假设生成器，不是证据；候选必须换独立样本。
- **确认滞后**：入场在 confirm 根收盘，结构极值早已发生；报告必须给
  `risk_atr` 与 `cost/R`，否则“高胜率”可能是假象。
- **样本重叠**：相邻窗口共享折点，Wilson 区间只作描述，不做二项检验。
- **regime 漂移**：必须给分年结果；2025 正、2026 负的候选不晋级。
- **数据口径**：全部 usdm；现货与永续不混用。
