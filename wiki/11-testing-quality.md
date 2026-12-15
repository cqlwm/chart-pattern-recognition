# 11 · 测试与质量

项目把 TDD 当作**设计工具**而不是“补作业”。`AGENTS.md` 明确规定：没有不写测试的例外；
每个功能/Bug 修复都要走红-绿-重构，并同时通过 pytest、pyright strict、ruff。

---

## 1. 质量门禁

```bash
uv run pytest          # 功能：100% 通过
uv run pyright         # 类型：strict，0 error / 0 warning
uv run ruff check .    # Lint：All checks passed!

cd web
npm run typecheck      # tsc --noEmit
npm run test           # 24 个 Node 测试
npm run build          # tsc + vite build
```

配置：

| 文件 | 内容 |
| --- | --- |
| [pyproject.toml](../pyproject.toml) | `pytest.testpaths=["tests"]`、`pythonpath=["."]` |
| [pyrightconfig.json](../pyrightconfig.json) | `typeCheckingMode=strict`，包含 `chart_pattern_recognition` 与 `tests` |
| [web/tsconfig.json](../web/tsconfig.json) | `strict`、`noUncheckedIndexedAccess`、`noUnusedLocals/Parameters` |
| [web/package.json](../web/package.json) | `test` 脚本逐个执行 24 个测试文件 |

> 本 Wiki 未替代上述命令；任何变更后以实际输出为准。依赖需先 `uv sync` / `npm install`。

---

## 2. TDD 流程

```text
红：先写失败测试（正常 + 边界 + 异常一次写全）
  ↓ 运行，确认失败
绿：写刚好让测试通过的最小实现
  ↓ 运行，确认通过
重构：测试全绿后优化结构
  ↓ 全部测试仍绿
下一个功能
```

测试开发顺序（从下到上）：

1. 最底层原子操作（`save_record`）
2. 原子操作集合（关联查询）
3. 边界条件（阈值、分页）
4. 组合逻辑（多步流程）
5. 异常场景（事务回滚、404/500、并发）

黄金原则：底层测试覆盖率达到 95% 以上，才开始写上层逻辑。

### 必测 7 场景

| 场景 | 示例 |
| --- | --- |
| 正常路径 | `test_create_record_persists_fields` |
| 边界条件 | `test_exactly_at_max_limit` |
| 隔离机制 | `test_data_isolation_between_tenants` |
| 事务一致性 | `test_partial_failure_rolls_back_everything` |
| 优先级 | `test_validation_takes_priority_over_persisting` |
| 幂等性 | `test_calling_delete_twice_has_no_side_effect` |
| 空值/零值 | `test_empty_list_returns_empty_array` |

### 缺陷修复

- 修复前先写一个能复现 Bug 的失败测试。
- 修复后检查触发条件的正常/边界/异常覆盖，补回归用例。
- 判断标准：把 Bug 改回去，测试必须立刻变红。

---

## 3. 测试规模与分布

| 指标 | 数值 |
| --- | --- |
| 测试文件 | 175 个（`tests/*.py`） |
| 测试函数 | 约 2,074 个 |
| 测试代码 | 约 45,179 行 |
| 前端测试 | 24 个 `.test.ts` |

按领域粗分：

| 领域 | 文件数（约） | 代表 |
| --- | --- | --- |
| 分析/结构事实 | 64 | snapshot、patterns、FVG、SMC、MSF、trendline、divergence |
| 评估/研究 | 38 | episodes、stats、ledger、manifest、各报告 |
| 策略 | 38 | registry、engine、每个内置策略、limits、pyramid、trailing |
| 核心指标/形态 | 15 | alpha、indicators、zigzag、trend_bars、entries、exits |
| CLI | 7 | app、loader、view、render、triangle、timeparse |
| Server/API | 6 | server、studies、audit、research、review API |
| 交易 | 4 | ledger、paper、runtime、service |
| 复盘 | 3 | dataset、metrics、API |

---

## 4. 测试基础设施

### 4.1 不触网

- 所有行情用临时 parquet 或内存 DataFrame。
- `server/quotes` / `server/binance` 有注入点；`test_cache.py`、`test_klines_store.py` 用临时目录。
- 交易测试用 `tmp_path` 上的 SQLite；`TradingReader`/`TradingLedger` 可注入。
- 复盘测试替换模块级 `_SERVICE`，不读真实 `.data`。

### 4.2 内存实现优先

- 回测直接传 `frame=`，不读 parquet。
- 交易运行时接受 `MarketDataFeed` 替身（静态 DataFrame）。
- 回放的 `ReplaySession` / `ReplayTrader` 可在内存 DataFrame 上跑。
- 统计/屏障/结构事实都是纯函数。

### 4.3 测试独立

每个测试自带数据准备；不依赖执行顺序；使用 `tmp_path` 自动清理。

### 4.4 断言信息

```python
assert task.status == "done", f"应该已完成，但状态是 {task.status}"
assert len(updated_rows) == 1, "应该有且仅有一条记录被更新"
```

---

## 5. 关键测试地图

### 5.1 核心指标与结构

| 文件 | 守门内容 |
| --- | --- |
| `test_alpha_breakout_5m.py` / `test_alpha_breakout_structure.py` | AlphaTrend 信号与结构特征 |
| `test_indicators.py` / `test_indicators_conformance.py` | ATR/EMA/MFI 与 TA-Lib 一致性 |
| `test_zigzag.py` | 折点交替、极值、`confirm_index`、未确认末段 |
| `test_trend_bars.py` | 段聚合、翻转根归属、未完成段 |
| `test_patterns.py` | 7 种形态、forming/confirmed、去重、评分 |
| `test_snapshot.py` | as-of 可见性、regime、关键位、序列化/哈希 |
| `test_snapshot_replay.py` | 回放帧与截断重算逐位一致 |
| `test_guidance.py` | 恒 `no_trade`、理由优先级 |
| `test_setups.py` / `test_range.py` | S1/S2/S3、RangeContext |
| `test_market_structure.py` | MSF 笔/结构/重叠/突破、`known_at` |
| `test_structure_breakout.py` / `test_structure_events.py` | BOS/CHoCH、level 消费 |
| `test_liquidity.py` / `test_liquidity_sweep.py` / `test_order_block.py` | 流动性池/扫单/订单块 |
| `test_fvg.py` | 缺口几何、失效、HTF 映射 |
| `test_divergence.py` | 相邻同类折点、隐藏/常规、对照组 |
| `test_trendline.py` / `test_trend_channel.py` | 两点线、破线确认、valid_from |
| `test_structure_health.py` / `test_structure_transition.py` | SHI 分级/转移表 |
| `test_entries.py` / `test_exits.py` | 5 种入场、分层出场、成交模拟 |
| `test_barriers.py` | 同根先止损、超时、OPEN |

### 5.2 策略与回测

| 文件 | 守门内容 |
| --- | --- |
| `test_strategy_engine.py` / `test_engine_stepper.py` | 撮合顺序、单仓/并发、帧末 |
| `test_strategy_ports.py` | 策略协议与注册表 |
| `test_strategy_limits.py` / `test_strategy_max_concurrent.py` | 限价首触、并发名额 |
| `test_strategy_pyramid.py` / `test_strategy_trailing.py` / `test_strategy_structural_trail.py` | 加仓、移动止损、结构跟踪 |
| `test_strategy_<id>.py` | 每个内置策略的规则与边界 |
| `test_strategy_acceptance.py` | 端到端验收 |
| `test_strategy_status.py` / `test_strategy_evidence.py` | 研究台状态、证据行 |
| `test_strategy_registry.py` | 注册、参数校验 |

### 5.3 研究与审计

| 文件 | 守门内容 |
| --- | --- |
| `test_episodes.py` | 三重屏障、同根先止损、空样本 |
| `test_stats.py` | CI、置换、lift、样本不足 |
| `test_evidence.py` | 证据 schema/哈希 |
| `test_ledger.py` | 预算、幂等、近邻、M |
| `test_manifest.py` | 冻结、语义哈希、窗口外数据不影响 |
| `test_audit_api.py` / `test_audit_reviews.py` | freeze/verify/review/过期 |
| `test_walk_forward.py` | 训练/测试窗隔离 |
| `test_perp_bos_forward.py` | 前向台账幂等 |
| `test_setup_report.py` / `test_zone_entry_report.py` 等 | 报告产物与 Tier |

### 5.4 服务与交易

| 文件 | 守门内容 |
| --- | --- |
| `test_server.py` | 主路由、参数校验、错误码 |
| `test_server_replay.py` | 回放会话/推进/删除 |
| `test_studies.py` | 批量 study、去重、窗口对齐 |
| `test_research_api.py` | 研究只读接口 |
| `test_trading_ledger.py` | schema、事务、幂等命令、只读连接 |
| `test_paper_broker.py` | 数量取整、保证金、手续费、平仓 |
| `test_trading_runtime.py` | 幂等 bar、意图对账、失败处理 |
| `test_trading_service.py` | 账户/运行校验 |
| `test_trading_api.py` | 交易端点 |

### 5.5 CLI 与复盘

| 文件 | 守门内容 |
| --- | --- |
| `test_cli_app.py` | 参数树、退出码 |
| `test_cli_loader.py` | 缓存优先/离线 |
| `test_cli_view.py` | as-of 视图与 JSON |
| `test_cli_render.py` | CJK 对齐、K 线、报告 |
| `test_cli_triangle.py` | 三角统计规则 |
| `test_review_dataset.py` | 数据集发现、成交覆盖、并发 |
| `test_review_metrics.py` | MAE/MFE/捕获率/漂移 |
| `test_review_api.py` | 数据集/交易/指标/标注 |

---

## 6. 类型与 Lint

### 6.1 Pyright strict

- 覆盖 `chart_pattern_recognition` + `tests`。
- 不使用 `# type: ignore` 逃避（除非有明确理由并注释）。
- 数据契约用 `dataclass(frozen=True, slots=True)` / `Protocol` / Pydantic；
  避免 `Any` 扩散。
- `numpy` 数组用 `NDArray[np.float64]` / `NDArray[np.bool_]` 标注。
- pandas `DataFrame` 列访问集中在少数 helper，避免到处 `df["x"]` 推断失败。

### 6.2 Ruff

- 默认规则；提交前 `uv run ruff check .`。
- 可自动修复：`uv run ruff check --fix`，修完人工核对 diff。
- 行内 `# noqa` 只用于边界兜底（如 CLI 最外层 `except Exception`）。

### 6.3 TypeScript strict

- `noUncheckedIndexedAccess`：数组/字典索引必须判空。
- `verbatimModuleSyntax`：类型导入必须 `import type`。
- `noUnusedLocals/Parameters`：死代码直接报错。
- 纯逻辑模块不 import DOM，保证 Node 可直接跑。

---

## 7. 前端测试

```bash
cd web
npm run test
```

24 个文件，覆盖：

- 布局与工作区状态（`layout`、`workspaceState`、`chartSync`）。
- 指标实例/studies/渲染/读数（`indicator*`）。
- 绘图几何与仓位工具（`drawings`、`positionTool`）。
- 策略/交易标记与格式化（`strategyMarkers`、`tradeMarkers`、`tradeRows`、`tradeReport`、`tradingFormat`）。
- 回放播放器与图表映射（`replay`、`replayChart`）。
- 复盘周期、时段、时间轴、趋势通道。

原则：把可测逻辑从 `main.ts` 抽到独立模块；DOM 事件只做接线。

---

## 8. 新增测试清单

- [ ] 先写失败测试，确认失败原因是“功能缺失”而不是测试写错。
- [ ] 正常路径 + 边界 + 空值/零值。
- [ ] 因果性：未来数据不应影响 as-of 结果。
- [ ] 幂等：重复调用不产生副作用。
- [ ] 事务：多步写入失败全部回滚。
- [ ] 成本：`2 × (fee + slippage)` 口径。
- [ ] 断言信息能直接说明“为什么失败”。
- [ ] 测试名描述意图，不写 `test_1`。
- [ ] 不触网、不依赖真实 `.data`、不依赖执行顺序。
- [ ] `pytest + pyright + ruff` 全绿。

---

## 9. 已知边界

- 项目没有 CI 配置文件（`.github` 被 `.gitignore` 忽略）；质量门禁靠本地/提交前执行。
- 测试数量大，完整跑一遍可能较慢；开发时可按文件跑：
  `uv run pytest tests/test_zigzag.py -q`。
- TA-Lib 是 dev 依赖，仅用于一致性测试；生产不依赖它。
- 前端测试不是浏览器 E2E；交互回归仍需手动或用浏览器代理验证。

下一章：[运行手册](12-operations-runbook.md)
