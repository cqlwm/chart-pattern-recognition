# 06 · 研究与评估

`chart_pattern_recognition/evaluation/` 是项目最厚的一层（67 个文件）。它不是“回测脚本集合”，
而是一套**预注册 → 发现 → Holdout → 证据 → 审计**的研究基础设施。

```text
analysis/* 结构事实
       │
       ▼
evaluation/episodes.py         一段结构 → 一行假设性交易（三重屏障）
       │
       ▼
evaluation/setup_samples.py    触发 → Episode；生成方向匹配基线
       │
       ▼
evaluation/stats.py            bootstrap CI / 置换检验 / lift
       │
       ▼
evaluation/setup_registry.py   Tier + BH-FDR
       │
       ├─ evidence/*.json + samples/*.jsonl
       └─ evidence/trials.jsonl（append-only，M = distinct spec_hash）
```

---

## 1. 目录分组

### 1.1 评估底座

| 模块 | 职责 |
| --- | --- |
| [episodes.py](../chart_pattern_recognition/evaluation/episodes.py) | 已确认段 → `Episode`（三重屏障、MFE/MAE、regime） |
| [stats.py](../chart_pattern_recognition/evaluation/stats.py) | 分布、bootstrap CI、置换检验、lift |
| [barriers.py](../chart_pattern_recognition/analysis/barriers.py) | 屏障模拟（被 Episode 与报告共用） |
| [setup_samples.py](../chart_pattern_recognition/evaluation/setup_samples.py) | Setup 触发 → Episode；方向匹配基线 |
| [setup_registry.py](../chart_pattern_recognition/evaluation/setup_registry.py) | `classify_tier` + `bh_adjust` |
| [rule_stats.py](../chart_pattern_recognition/evaluation/rule_stats.py) | 按目标档位聚合事件记录：分布/lift/时间切分/广度/周期一致性/风险成本/重叠率 |
| [walk_forward.py](../chart_pattern_recognition/evaluation/walk_forward.py) | regime 分层 walk-forward：训练窗选组合，测试窗只评估 |
| [history.py](../chart_pattern_recognition/evaluation/history.py) | 分页拉取 + parquet 缓存；评估层唯一有 IO 的模块 |
| [corpus.py](../chart_pattern_recognition/evaluation/corpus.py) | 统一 `.data/klines/{market}/` 路径助手 |

### 1.2 证据与台账

| 模块 | 职责 |
| --- | --- |
| [evidence.py](../chart_pattern_recognition/evaluation/evidence.py) | 统一 `EvidenceRecord` / `EvidenceFile` / `spec_hash_of` |
| [ledger.py](../chart_pattern_recognition/evaluation/ledger.py) | `TrialRecord` / `TrialLedger` / 预算 / 近邻提示 |
| [samples.py](../chart_pattern_recognition/evaluation/samples.py) | `SampleRecord` 与 `evidence/samples/{hypothesis}.jsonl` |
| [spec.py](../chart_pattern_recognition/evaluation/spec.py) | 声明式假设 spec：可序列化、可哈希、参数校验 |
| [generator.py](../chart_pattern_recognition/evaluation/generator.py) | 枚举 spec、先验闸门、批次计划 |
| [manifest.py](../chart_pattern_recognition/evaluation/manifest.py) | 冻结代码/数据/产物指纹 |
| [reviews.py](../chart_pattern_recognition/evaluation/reviews.py) | 人工审计记录（append-only、绑定 manifest、过期推导） |

### 1.3 证据报告（写 `evidence/`）

| 脚本 | 假设 | 产物 |
| --- | --- | --- |
| `setup_report.py` | S1/S2/S3 | `setup_evidence.json`、样本、台账 |
| `zone_entry_report.py` | H3 `zone-entry-v1` | `zone_entry.json`、样本、台账 |
| `liquidity_sweep_report.py` | SMC1 `smc-sweep-v1` | `liquidity_sweep.json`、样本、台账 |
| `order_block_report.py` | SMC2 `smc-ob-v1` | `order_block.json`、样本、台账 |
| `smc_lth_report.py` | LTH 尺度检验 | `smc_lth.json`、样本、台账 |
| `divergence_report.py` | 背离 | `divergence.json`、样本、台账 |
| `generated_report.py` | 生成批次 | `generated_batch.json`、台账（Tier 上限 C） |
| `range_ablation.py` | S2/S3 × range 分层 | `range_ablation.json`（`exploratory=true`、`tier_gate=false`） |

### 1.4 预注册/诊断报告（写 `.data/trade-review/`，不改变 Tier）

| 脚本 | 内容 |
| --- | --- |
| `msf_break_report.py` | MSF 三笔结构突破事件表、随机/flip 对照、7 条主判据 |
| `msf_incremental_report.py` | MSF 相对 level BOS 的增量：分层置换 + 时间块 bootstrap |
| `retest_report.py` | 破位后回抽守住 vs 破位收盘；配对 + 符号翻转 + 双三态 |
| `compression_report.py` | 破位前 10/40 压缩比 × tight/loose；分层标签置换 |
| `level_bos_direction_report.py` | 4h level BOS 多空拆分 + 时间块 bootstrap |
| `perp_bos_funding_report.py` | USDT-M 4h BOS：毛利/手续费/真实资金费/净 R |
| `structure_breakout_report.py` | Zigzag BOS/CHoCH 前向结果与对照 |
| `structure_scan.py` | S1/S2/S3/H3 在统一 1 ATR 止损下的基率 |
| `trend_breakout_retest.py` | 4h 趋势 + 1h 突破 + 回抽确认 |
| `breakout_filters.py` | 突破回抽的预声明过滤器扫描 |
| `structural_exits.py` | 前高前低/测量幅度/AlphaValue/结构跟踪 |
| `trailing_exits.py` | 固定止盈 vs 移动止损 |
| `pct_brackets.py` | 固定百分比括号 vs 结构括号 |
| `exit_variants.py` | 同入场 × 多套止盈止损 |
| `pattern_confluence.py` | S3 × 同向已确认形态 |
| `mtf_pullback.py` | 1h H3 回调 × 15m 结构入场/出场 |
| `fvg_entry.py` | FVG 限价 vs 市价 |
| `fvg_hold.py` | FVG 首次触及后的反弹概率 |
| `trendline_report.py` / `trendline_wide.py` | 趋势线回踩/突破；1 ATR vs 10 ATR 宽括号 |
| `fib_retrace_report.py` | Fib 桶 × 后续同向笔刺破 |
| `structure_stats_report.py` | 三笔包含结构统计 |
| `shi_transition_report.py` / `shi_walkforward.py` | SHI v2 转移表与 walk-forward |
| `convergence_base_rate.py` | 对称三角/楔形基率 |
| `convergence_forward.py` | 对称三角 paper 前向台账 |
| `perp_bos_forward.py` | 4h BOS 空头前向 paper 台账 |
| `time_pattern_report.py` | 时段规律：基线、前向台账、每日候选板 |
| `trend_baseline.py` | EMA200 顺势 + 宽屏障 + 资金费基线 |
| `boundary_momentum.py` | 边界动量前向记录 |
| `range_false_break.py` | 区间假突破 fade |
| `smc_ob_v2.py` | 订单块 v2：资金费 + 时间块 CI + walk-forward |
| `excess_r.py` | 超额 R：扣除同方向随机入场基准 |
| `alpha_breakout_*` / `alpha_ema200_pyramid` / `alpha_htf_pyramid_oos` | AlphaTrend 家族诊断 |
| `entry_exit_matrix.py` / `entry_exit_report.py` | 入场 × 出场矩阵 |
| `pattern_exits.py` / `pattern_report.py` | 形态出场对照 |
| `walk_forward_report.py` | regime walk-forward 报告 |
| `trade_review.py` | 逐笔复盘，写 `.data/trade-review/` |
| `generated_report.py` | 生成批次执行器（同时写 evidence） |

> 判据：只有写 `evidence/` 且进入台账的才是证据；其余是诊断/预注册测量，
> 不改变 Tier、kill list、live gate。

---

## 2. Episode：研究的原子单位

[episodes.py:71](../chart_pattern_recognition/evaluation/episodes.py#L71-L96)

```python
Episode
├─ symbol / interval / episode_id
├─ pivot_index / pivot_kind / confirm_index
├─ direction / entry_price / atr_at_entry / segment_bars
├─ tp_price / sl_price
├─ outcome: TARGET | STOP | TIMEOUT | OPEN
├─ exit_index / exit_price
├─ r_gross / r_net
├─ mfe_atr / mae_atr
├─ label_atr / label_sign
└─ regime
```

核心假设：

1. 一个已确认段 = 一行样本，样本天然非重叠。
2. 入场价 = `confirm_index` 根收盘价；`pivot.price` 是过去的极值，不可能成交。
3. 结果用三重屏障判定：以入场 ATR 为风险单位，止盈/止损/段末三档，先到者为准。
4. 不依赖策略状态机——每段是一笔独立的假设性交易。

`EpisodeConfig` 默认：`tp_atr=2.0`、`sl_atr=1.0`、`fee=5bp`、`slippage=2bp`、
`vol_window=500`、`vol_bands=(1/3, 2/3)`。

`build_episodes` 批量生成；`build_episode(direction)` 生成单笔（供 setup 使用）。

---

## 3. 统计口径

### 3.1 StatsConfig

[stats.py:19](../chart_pattern_recognition/evaluation/stats.py#L19-L44)

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `block_size` | 1 | circular block bootstrap 块长（以样本计） |
| `n_boot` | 2000 | 重采样次数 |
| `n_perm` | 2000 | 置换次数 |
| `seed` | 0 | 随机种子（可复现） |
| `min_samples` | 30 | 低于该样本量只报“样本不足” |

### 3.2 函数

| 函数 | 说明 |
| --- | --- |
| `summarize(values, config)` | 均值/中位数/胜率/95% CI；空值或非有限值抛错 |
| `compare(pattern, baseline, config)` | `lift = 均值差`，p 值用置换检验；`sufficient` 标记样本是否足够 |
| `bh_adjust(pvalues, m=None)` | Benjamini-Hochberg FDR；`m` 是累计尝试数，传更大更保守 |

`LiftReport.sufficient=False` 时 `lift` 与 `p_value` 只作参考，**不得作为结论**。

### 3.3 为什么 M 来自台账

`TrialLedger.attempts(family)` 统计 distinct `spec_hash`，不是台账行数。
同一 spec 重跑不增加 M；生成批次、诊断脚本、holdout 都会让 M 增长。

---

## 4. Tier 判定

### 4.1 词表

[evidence_tier.py](../chart_pattern_recognition/evidence_tier.py)

| Tier | 含义 | 允许 live |
| --- | --- | --- |
| `REGISTERED` | 已登记，未评估 | 否 |
| `A` | 通过全部门槛 | 是 |
| `B` | 显著但广度/周期一致性不足 | 是（但应按小仓/paper） |
| `C` | 样本/显著性/切分不足 | 否 |
| `REJECTED` | 均值或 lift ≤ 0 | 否 |
| `INSUFFICIENT` | 样本或基线不足 | 否 |

### 4.2 classify_tier

[setup_registry.py:16](../chart_pattern_recognition/evaluation/setup_registry.py#L16-L65)

```text
n < 30                         → INSUFFICIENT
baseline_n is None 或 < 30     → INSUFFICIENT
mean <= 0                      → REJECTED
lift is None                   → INSUFFICIENT
lift <= 0                      → REJECTED
train/holdout 不同时为正       → C
p_adj is None 或 >= 0.10       → C
p_adj < 0.05 且广度 >= 50%
  且周期一致                   → A
其余显著                       → B
```

### 4.3 策略层 Tier 与证据层 Tier 的区别

- `strategy/stats.classify_strategy` 只看样本量、均值、是否有对照，最高给 `C`。
  API 回测的 `tier` 字段来自这里。
- 真正的 A/B 由证据报告的 `classify_tier` 给出，需要基线、train/holdout、BH-FDR、
  品种广度、周期一致性。
- 因此“API 显示 C”不代表“这个策略没价值”，只代表“还没有走完证据流程”。

### 4.4 读结果时的常见陷阱

| 陷阱 | 正确读法 |
| --- | --- |
| `baseline_n=0`、`lift=null` | 不可识别，不是“无差异” |
| CI 跨 0 | 不能宣称正期望 |
| 均值正但中位数为负 | 少数大赢家驱动，需看右尾 |
| train 正 / holdout 负 | 过拟合或窗口不稳 |
| 品种只有 6/8 为正 | 广度不足，Tier 最高 B |
| 生成批次 Tier C | 未进入 holdout，永远不能 live |

---

## 5. 证据行与样本

### 5.1 EvidenceRecord

[evaluation/evidence.py:39](../chart_pattern_recognition/evaluation/evidence.py#L39-L84)

必填统计量 + 可选基线/显著性/切分/广度/周期一致性 + `extras`。
`spec_hash` 是台账主键；`family` 决定 M 与预算。

### 5.2 EvidenceFile

```text
EvidenceFile
├─ generated_at
├─ data_start / data_end
├─ config
├─ records: EvidenceRecord[]
└─ schema_version
```

### 5.3 SampleRecord

[evaluation/samples.py:37](../chart_pattern_recognition/evaluation/samples.py#L37-L70)

一行样本包含：

- 身份：`sample_id/hypothesis_id/version/symbol/interval/direction/trigger_*`。
- 交易：`entry/stop/target/outcome/exit_*/r_net/r_gross/mfe_atr/mae_atr`。
- 结构：`label_atr/label_sign/regime/state/range_shape/range_location/width_atr/...`。
- `extras`：家族特有字段。

样本只描述“当时发生了什么”，不参与 Tier 判定，也不影响 M。

---

## 6. 试验台账与 Holdout

### 6.1 TrialRecord

见 [领域模型 §5.2](03-domain-model.md#52-trialrecord)。

### 6.2 预算与近邻

[ledger.py:21](../chart_pattern_recognition/evaluation/ledger.py#L21-L22)

- `DEFAULT_FAMILY_BUDGET = 50`：每个 family 最多 50 个 distinct spec。
- `guard_new_attempt`：预算用尽且 spec 历史上没出现 → `LedgerBudgetExceeded`。
- `near_duplicates(params, family, tolerance=0.05)`：数值参数相对距离 < 5% 视为变体，
  **只提示，不改变 M**。
- `m_for_fdr(family)`：至少为 1。

### 6.3 Holdout 门禁

`strategy/service.run_query`：

1. `segment == "holdout"`；
2. `acknowledge_holdout=True`；
3. `ledger.has_spec(spec_hash) == False`；
4. `ledger.guard_new_attempt(...)` 通过；
5. 写入 `TrialRecord`，`recorded=True`。

任一失败：`HoldoutRejectedError` / `LedgerBudgetExceeded`，API 映射 409。

### 6.4 为什么 full/train 不写台账

- `full` 包含 holdout，看成绩会污染后续判断；
- `train` 是 discovery，允许反复调参；
- 只有 holdout 是“一次性考试”，写一条记录后该 spec 不能再考。

---

## 7. 生成器

[generator.py](../chart_pattern_recognition/evaluation/generator.py)

```python
enumerate_specs(...)   # 参数级枚举
parameter_sanity(...)  # 参数自洽
apply_priors(...)      # 成本可达 ≤ 0.35R、台账去重/近邻/预算
plan_batch(...)        # 下一批候选
```

生成器**不计算收益、不写证据、不判定 Tier**；`generated_report.py` 只在前 70% 窗口跑候选，
Tier 上限 `C`，理由固定“未进入 holdout”。要成为证据，必须作为新 spec 走完整流程。

---

## 8. 审计（L4.8）

### 8.1 案件

`evidence/cases.json` 每个案件声明：

- `case_id / hypothesis_id / version / spec_path / spec_hashes`
- `command`（可复现命令）
- `data`（市场、路径模板、冻结窗口、序列）
- `outputs`（路径、kind、是否 append-only）
- `blocked_reason`

### 8.2 冻结

`build_manifest`（[manifest.py:221](../chart_pattern_recognition/evaluation/manifest.py#L221)）：

- 代码：`spec_path` 的 SHA-256。
- 数据：冻结窗口内每个 parquet 的行数、首末时间、缺口数/比例、digest。
- 环境：Python、平台、关键包版本。
- git：commit、是否脏。
- 产物：语义哈希；append-only 用 `rows + prefix_hash`。
- `manifest_hash` 排除 `created_at`。

写 `evidence/manifests/{case_id}.jsonl`（append-only，最新一行是当前对象）。
相同指纹重复冻结不追加。

### 8.3 校验

`verify_manifest` 只重算与比对，不执行研究命令、不写文件：

| 状态 | 含义 |
| --- | --- |
| `VERIFIED` | 全部检查通过 |
| `MISMATCH` | 产物/数据/代码指纹不一致 |
| `DIRTY_WORKTREE` | 工作区脏 |
| `BLOCKED` | 案件声明 blocked |

### 8.4 人工审计

`evidence/audits.jsonl`：

- 绑定 `manifest_hash`；
- 读取时推导是否过期（`review.manifest_hash != 最新 manifest` → expired）；
- 只记录“人检查了什么、结论是什么”，不重算统计、不改 Tier。

---

## 9. 前向 paper 台账

回测只能证明“这段历史里样本均值是正的”，不能证明未来还会正。因此部分假设有
**冻结后的前向台账**：

| 脚本 | 台账 |
| --- | --- |
| `perp_bos_forward.py` | `.data/trade-review/PERP_BOS_FORWARD_LEDGER.jsonl` |
| `convergence_forward.py` | `.data/trade-review/CONVERGENCE_FORWARD_LEDGER.jsonl` |
| `boundary_momentum.py` | `.data/trade-review/BOUNDARY_MOMENTUM_LEDGER.jsonl` |
| `time_pattern_report.py` | 每日候选板 + 前向记录 |

共同规则：

- 只接受冻结时间之后的新信号；
- 已收盘 bar、固定屏障、真实资金费（如适用）；
- 按 `symbol:confirm_time` 幂等，只追加新信号与更新未结算记录；
- 不回头补历史。

---

## 10. 研究工作流（操作版）

```bash
# 1) 生成/更新证据
uv run python -m chart_pattern_recognition.evaluation.setup_report
uv run python -m chart_pattern_recognition.evaluation.zone_entry_report
uv run python -m chart_pattern_recognition.evaluation.liquidity_sweep_report
uv run python -m chart_pattern_recognition.evaluation.order_block_report

# 2) 诊断（不写证据、不改 Tier）
uv run python -m chart_pattern_recognition.evaluation.trade_review
uv run python -m chart_pattern_recognition.evaluation.exit_variants
uv run python -m chart_pattern_recognition.evaluation.pattern_confluence
uv run python -m chart_pattern_recognition.evaluation.structure_scan

# 3) 生成批次
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 6
# 重建已记录 spec 的产物（幂等，不增加 M）
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 12 --include-tried

# 4) 前向 paper
uv run python -m chart_pattern_recognition.evaluation.perp_bos_forward

# 5) 审计
#    POST /api/audit/cases/{id}/freeze
#    POST /api/audit/cases/{id}/verify
```

操作纪律：

- 预注册后不原地调参；参数变更 = 新 spec。
- 先看 discovery，再决定是否消耗 holdout；holdout 只能一次。
- 证据与诊断分开写；诊断不能“顺手”改 evidence。
- 任何改动跑完 `pytest + pyright + ruff`。

---

## 11. 测试覆盖

研究层的测试重点：

| 测试文件 | 覆盖 |
| --- | --- |
| `test_episodes.py` | 三重屏障、同根先止损、空样本 |
| `test_stats.py` | CI、置换、lift、样本不足 |
| `test_evidence.py` | 证据序列化、schema、哈希 |
| `test_ledger.py` | 预算、幂等、近邻、M |
| `test_manifest.py` / `test_audit_api.py` / `test_audit_reviews.py` | 冻结/校验/过期 |
| `test_setup_report.py` / `test_zone_entry_report.py` 等 | 报告输出与 Tier |
| `test_walk_forward.py` | 训练/测试窗隔离 |
| `test_perp_bos_forward.py` | 前向台账幂等 |

下一章：[HTTP 服务与 API](07-server-api.md)
