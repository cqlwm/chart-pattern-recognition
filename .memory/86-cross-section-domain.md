# 横截面研究域（XS）契约（v1，2026-12-28）

> 入口：`.memory/47-system-book.md` 总纲。本文只写横截面线的边界、分层与验收门；
> 逐笔 R 线的口径见 `.memory/04-evaluation.md` 原有各节。

## 定位

横截面线与现有逐笔 R 线并行：不回答“某笔交易赚不赚 R”，而回答
“同一时点、多个标的之间，过去信息能否预测未来相对收益，并在成本后组成可交易组合”。

- 复用：L0 行情/面板/资格（`evaluation/coin_panel_report.py`）、成本假设、
  `research/` 的证据/台账/manifest/统计。
- **不复用**：Episode、三重屏障、每笔 R、单品种事件引擎。横截面线的样本单位是
  「调仓期 × 截面」，主指标是期级多空价差，不是 R。

## 五条不变量

1. **两套口径隔离**：逐笔 R 与横截面期级价差不混表、不混台账结论；XS 不写 `Episode`。
2. **因果**：特征/排序只用到 `t` 根收盘为止的数据；标签 `forward = close[t+h]/close[t] − 1`
   只在评估侧使用，不得进入信号。
3. **净值**：每腿往返成本 14bp（taker 5bp + 滑点 2bp 单边）；永续资金费单列，
   只有覆盖子集时只做描述，不得冒充全样本净值（见 04 第三十五节）。
4. **预算**：每条 XS spec 可哈希、先预注册、后跑数据；写预注册即冻结，不得看结果改参数；
   每条 spec 入 `evidence/trials.jsonl`，按 `family = xs-*` 计 M（默认预算 50）。
5. **判定**：只看 holdout；三态 `SURVIVES / KILLED / INSUFFICIENT`；
   `SURVIVES` 只映射 `EvidenceTier.C`（线索），升级候选必须靠独立窗口或前向 paper；
   `survivor-conditional` 必须写在报告头部（面板来自当前 top-100 快照）。

## 分层（XS-P0–P5）

| 层 | 职责 | 入口 / 状态 |
| --- | --- | --- |
| P0 面板 | 4h × symbol 宽表 + as-of 资格 | `evaluation/coin_panel_report.py`（已落地，`.data/panels/coin_4h_*.parquet`） |
| P1 标签 | forward return、横截面 rank、时间切分 | `evaluation/xs_weekly_report.py`（v1 竖切，已落地） |
| P2 信号/特征 | 单因子 / 横截面标准化特征 | v1：7d 横截面动量；后续 `research/features.py`（规划） |
| P3 预测模型 | GBDT 基线、walk-forward、RankIC / 十分位价差 | 规划；入口 `evaluation/xs_model_report.py`（未建） |
| P4 组合 | 分位权重、约束、风险预算、成本感知再平衡 | 规划；复用 `portfolio_paper.py` 的预算/回撤节流思路 |
| P5 执行/风控/归因 | 参与率滑点、组合级敞口/强平距离/熔断、L7 归因 | 规划；未建 |

**顺序铁律（沿用 44 号）**：P1–P2 的竖切（holdout 净价差 CI 下界）没有正数，
不写 P3 特征库与 P4 组合优化器。每一层都先预注册、再跑数据。

## 验收门

| 门 | 条件 | 不通过的含义 |
| --- | --- | --- |
| G1（竖切） | 预注册单 spec；holdout 净价差均值 > 0 且 95% 时间块 bootstrap CI 下界 > 0；train 同号；holdout 正年份 ≥ 2/3 | 7d 横截面动量不成立 → KILLED，停在竖切 |
| G2（模型） | G1 通过后，GBDT/线性模型的 holdout 净价差 CI 下界 > 0 且优于 G1 基线（动量） | 停止，不写组合层 |
| G3（组合） | 扣费后 OOS 净值 > 0、回撤/换手在预设内、成本可拆解 | 回 P3 调整 |
| G4（前向） | paper 与回测偏差可解释；A/B 级证据才允许 live | 不接 live |

## 模块与依赖

- 新报告/规则：`src/chart_pattern_recognition/evaluation/xs_*.py`；纯规则与 IO 入口同文件，
  但纯函数部分必须可用内存对象直接测试（不读网络/磁盘）。
- 依赖方向：`evaluation/xs_*` 可以 import `evaluation/coin_panel_report.py`、
  `evaluation/coin_xs_report.py`、`research/*`、`evidence_tier`；
  **不得** import `server/`、`strategy/`、`trading/`。
- 报告产物：`.data/trade-review/XS_*.md/.json`；证据：`evidence/xs_*.json`；
  台账：`evidence/trials.jsonl`（append-only，重跑幂等）。

## 非目标（本阶段）

- 不先上 Transformer / LLM Agent / RL；
- 不给已关闭的逐笔事件族套 ML；
- 不在横截面净价差过闸前写组合优化器与 L6/L7；
- 不把 XS 的期级价差换算成 R 与旧表比较。