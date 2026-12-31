# 目录结构方案

状态：**已执行**（2026-12-31）。D1–D5 已确认，按 `.memory/96-directory-migration-plan.md` 分批执行；结果见该文档「执行记录」与文末「执行结果附记」。

## 一、现状的问题

以三个隔离标准衡量，当前目录是「平面式」的——源码、前端、数据、产出、文档、历史遗留全部平铺在顶层，没有「谁是源、谁是产物、谁是归档」的物理区分：

| 类别 | 现状位置 | 问题 |
| --- | --- | --- |
| 源代码 | `chart_pattern_recognition/`（与根目录其它目录平级） | 包根 = 源码根 = 仓库根，三者混同；`strategy/` 里混着 5 个 `*_report.py` 报告脚本 |
| 前端 | `web/`、`web-arena/` | 两条独立构建链与源码平级，看不出归属 |
| 产物/数据 | `.data/`、`evidence/`、`reports/`、根目录 `leg_chip_*.txt` | 四处分散，新增产出靠记忆决定放哪 |
| 一次性历史 | `demos/`、`migrations/`、`cloudflare/`、`evidence/*.bak-*` | 常驻主目录，没人知道能不能删 |
| 文档/研究 | `.memory/`（95 篇平铺）、`README.md`（1198 行） | 体量大但属于审计资产，保留 |
| 研究脚本 | `evaluation/`（144 文件 79,377 行，105 个带 `main`） | 与产品运行代码同包，目录本身不区分「被引用的库」和「一次性脚本」 |

核心判断：**问题不是「不整齐」，而是缺少归类规则**——每新增一个文件都要重新判断放哪，所以每次清理完一个月又回到原样。

## 二、目标原则

1. **三个隔离**：代码 ↔ 代码（产品/研究/归档）、代码 ↔ 产出（源与运行产物不同区）、功能 ↔ 功能（每个功能域一个目录）。
2. **每个分区各有唯一出口**：源码输出到 `src/`，运行数据只落 `.data/`，审计证据只落 `evidence/`，报告只落 `reports/`，文档只落 `.memory/`。**根目录不放任何产出文件。**
3. **依赖方向可机检**：产品域不得 import 研究脚本；core 不得 import 业务域。用 `import-linter` + pyproject 契约固化，而不是靠人记。
4. **归档不删除**：一次性产物进 `archive/` 或 `_archive/`，保留可追溯性，同时与活动代码物理隔离，一眼能看出「这堆不用读」。

## 三、目标顶层结构

```
chart-pattern-recognition/
├── src/
│   └── chart_pattern_recognition/     # 唯一源码根（决策 D1）
│       ├── core/                      # 指标/结构底座：atr、instruments、zigzag、intervals、
│       │                              #   alpha_trend_indicator、patterns、indicators、oscillators、
│       │                              #   squeeze_momentum、trend_bars、entries、exits、evidence_tier
│       ├── pipelines/                 # 数据管道/采集：pull、jobs、convergence_jobs、pipeline、data_probe
│       ├── market/  analysis/  strategy/  trading/  derivatives/
│       ├── review/  replay/  arena/   # 业务域（含 server/ cli/）
│       ├── research/                  # 研究基建：evidence、ledger、stats、base_rates、samples、
│       │                              #   episodes、manifest、reviews、setup_samples、base_rate_gate
│       │                              #   被 strategy/server 依赖，稳定，属于运行路径
│       ├── evaluation/                # 研究脚本（一次性评估；不进入运行路径）
│       │   └── _archive/              # 已出结论、不再产出 evidence 的脚本
│       ├── server/  cli/
├── frontends/
│   ├── chart/                         # 原 web/
│   └── arena/                         # 原 web-arena/
├── tests/                             # 测试（可选镜像分目录，决策 D4）
├── .data/                             # 运行时数据唯一出口（gitignore）
│   ├── probes/                        #   临时探针/诊断输出（原根目录 leg_chip_*.txt）
│   └── ...                            #   现有 klines/trade-review/... 不动
├── evidence/                          # 研究审计台账唯一出口（入库）；清掉 *.bak-*
├── reports/                           # 研究报告唯一出口：reports/<topic>/
│   └── smc_zigzag_sweep_choch/
├── .memory/                           # 决策/预注册/架构文档（不动）
├── archive/                           # 一次性历史：demos/、migrations/、paper_demo
├── ops/                               # 部署与运维：docker/nginx、cloudflare/（决策 D2）
├── doc-assets?                        # 无
├── CLI/                               # 命令行入口脚本 + 说明（决策 D3）
└── pyproject.toml / Dockerfile / docker-compose.yml / start.sh / README.md
```

## 四、包内分层与依赖方向规则

| 层 | 目录 | 允许被谁依赖 | 允许依赖谁 |
| --- | --- | --- | --- |
| 底座 | `core/` | 所有人 | 仅标准库 + `core` 内 |
| 管道 | `pipelines/` | `cli`、`server`、`evaluation` | `core`、`market`、`research` |
| 业务域 | `market/ analysis/ strategy/ trading/ derivatives/ review/ replay/ arena/ server/ cli/` | 产品内 | `core`、`pipelines`、`research`、业务域之间按既有调用 |
| 研究基建 | `research/` | 产品域 + evaluation | `core` |
| 研究脚本 | `evaluation/` | **无人**（叶子） | 任何层 |

**禁令（import-linter 契约）：**

1. 产品域（除 `evaluation/` 外任何包）→ `evaluation`：**禁止**
2. `core` → 业务域：**禁止**
3. `research` → `evaluation`：**禁止**
4. `strategy` 下不得出现独立入口的报告脚本（`*_report.py`）：由目录结构保证

**现状违规点（迁移时一并修）：**

- `server/query_api.py:38`、`cli/app.py:11`、`pull.py`、`jobs.py` 共 4 处 import `evaluation` 模块（`perp_bos_forward` 的呈报/台账读取逻辑）→ 把被共享的读取逻辑上移到 `research/`，`evaluation/perp_bos_forward` 只保留脚本入口。
- `strategy/` 下 5 个 `*_report.py`：`alpha_breakout_no_overlap_levels_report.py`（1,194 行）、`alpha_breakout_no_overlap_report.py`、`alpha_double_break_fvg_report.py`、`alpha_fvg_break_report.py`、`alpha_zigzag_fvg_pullback_report.py`、`money_report.py`（0 引用）→ 迁 `evaluation/`（或归档）。
- `evaluation/` 内部有 798 条相对 import、共享基建（`corpus`、`setup_registry`、`notes_claims` 等 30+ 个被 import 的模块），**所以不整体搬出包外**，只做「活动 / `_archive/`」二分。

## 五、产物分区与准入规则

| 分区 | 性质 | 准入规则 | 是否入库 |
| --- | --- | --- | --- |
| `src/`、`frontends/`、`ops/` | 源 | 只有人会编辑的代码/配置 | 是 |
| `tests/` | 源 | 只放测试 | 是 |
| `.data/` | 运行产物 | 运行期读写、可删可重建 | 否 |
| `evidence/` | 审计证据 | 只由研究流程追加；禁止手改与留备份 | 是 |
| `reports/<topic>/` | 研究产出 | 每个研究一个子目录（md + csv + 驱动脚本） | 是 |
| `.memory/` | 决策/文档 | 架构、预注册、结论凭据 | 是 |
| `archive/`、`evaluation/_archive/` | 历史 | 一次性产物；不再更新 | 是 |

## 六、迁移映射表

| # | 现位置 | 目标位置 | 动作 | 成本 | 风险 |
| --- | --- | --- | --- | --- | --- |
| 1 | `web/` | `frontends/chart/` | git mv；改 Dockerfile、docker-compose、start.sh | 中 | 低 |
| 2 | `web-arena/` | `frontends/arena/` | 同上 | 中 | 低 |
| 3 | `chart_pattern_recognition/` | `src/chart_pattern_recognition/` | git mv；改 pyproject（packages、pythonpath）、pyrightconfig、Dockerfile、CLI wrapper、文档路径 | 中 | 低 |
| 4 | 包顶层 19 个 .py | 13 个 → `core/`；5 个 → `pipelines/`；`paper_demo.py` → `archive/` | git mv + 批量改绝对/相对 import | 中 | 中（引用面广：instruments 208 处、zigzag 171、atr 97） |
| 5 | `strategy/*_report.py` ×5 及 `money_report.py` | `evaluation/` 或 `archive/` | git mv + 改 import | 低 | 低 |
| 6 | `evaluation/` 中已出结论、不在运行路径的脚本 | `evaluation/_archive/` | 按「结论已进 README / 90 天无改动 / 无 evidence 产出」清单批量 mv；同步处理对应测试 | 中 | 中 |
| 7 | `demos/`、`migrations/` | `archive/` | git mv | 低 | 低 |
| 8 | `cloudflare/`、`docker/nginx.conf` | `ops/cloudflare/`、`ops/nginx.conf` | git mv + 改 Dockerfile | 低 | 低 |
| 9 | 根目录 `leg_chip_*.txt` ×2 | `.data/probes/` | mv + `.gitignore` 规则改为 `.data/probes/` | 低 | 零 |
| 10 | `evidence/*.bak-*` ×9 | 删除 | git rm（git 历史已保留） | 低 | 零 |
| 11 | `tests/` 305 个平铺 | `tests/<域>/` 镜像源码目录 | 可选批次（决策 D4） | 中 | 低 |

**明确不动：** `.memory/`（95 篇，审计链）、`.data/` 主体（651MB，300+ 处引用）、`evidence/`（44 处 trials.jsonl 引用）、`reports/`（扶正为唯一报告出口）、`README.md`（精简另案）、`CLI/`（决策 D3）。

## 七、分批执行与验收

每批独立 commit，**上一批全绿才进下一批**；`git mv` 保留历史。

| 批次 | 内容 | 验收 |
| --- | --- | --- |
| B1 零风险收纳 | #5 #7 #9 #10 + 建 `archive/`、`ops/` | `uv run pytest`、`uv run pyright`、`uv run ruff check .` 全绿 |
| B2 前端归位 | #1 #2 #8 | `npm test`、`npm run build`（两个前端）、`docker build --target web`、`--target arena_web`、`./start.sh --dry-run` |
| B3 源码树 | #3 #4 | 三重验证 + `uv run cpr --help` + `docker build --target app` |
| B4 边界固化 | 修 4 处 evaluation 反向引用；加 `import-linter` 契约 3 条；#6 归档拆分 | 三重验证 + `uv run lint-imports` |
| B5 可选 | #11 测试分目录 | 三重验证 |

## 八、待拍板

| 编号 | 决策 | 选项 | 建议 |
| --- | --- | --- | --- |
| D1 | 是否上 `src/` 布局 | A 上（源码唯一根） / B 不上（保持 `chart_pattern_recognition/` 在根） | A：物理隔离「源」区，代价是改 ~8 处路径配置 |
| D2 | 部署文件放哪 | A 全放根（惯例） / B 进 `ops/` | A：`Dockerfile`、`docker-compose.yml`、`start.sh` 留根；`docker/`、`cloudflare/` 进 `ops/` |
| D3 | `CLI/` 目录去留 | A 保留 / B 并入 `docs` + `bin/` | A：仅 2 个文件，且 README 已引用 `./CLI/cpr` |
| D4 | `tests/` 是否镜像分目录 | A 分 / B 暂不动 | A：收益在可读性，可延后到 B5 |
| D5 | `arena` 产品线 | A 留在本仓 / B 拆独立仓库 | A：先留在本仓 `arena/` 与 `frontends/arena/`，拆分是独立议题 |

## 九、迁移完成后的长期约束（防止再次膨胀）

1. **新增研究假设** = `evaluation/<topic>.py` + `.memory/<n>-preregistration-<topic>.md` + `evidence/<topic>.json` 三件套；结论进 README 后脚本移 `evaluation/_archive/`。
2. **新增业务功能** = 在 `src/chart_pattern_recognition/<域>/` 下单建模块，不修改 `core/` 以外的共享层。
3. **新增产出** = 按第五节的准入表落位，根目录零产物。
4. **结构检查** = `uv run lint-imports` 纳入提交前必跑（与 pytest/pyright/ruff 并列）。
5. **每季度**：跑一次「90 天无引用 → 归档」清单，只动 `_archive/` 与 `archive/`。

## 十、执行结果附记（2026-12-31）

按 96 计划执行完毕（commit 7fa84f8 起）。与方案的关键差异：

1. `migrations/` 实际位于包内 `chart_pattern_recognition/migrations/`（不在根目录），已迁 `archive/migrations/`；其测试 `tests/test_migration_instruments.py` 随迁移模块一并归档。
2. `cloudflare/` 只剩未入库的 `node_modules` 残留、无源码，直接删除（未建 `ops/cloudflare/`）；`docker/` → `ops/docker/`。
3. `evaluation` 归档判定：原计划「90 天无提交」在迁移窗口失效（项目仅 3 个月、近期批量改路径普遍有改动），改用**引用规则**——未被 tests 引用且无其它 evaluation 模块引用（inbound=0）的脚本 → `evaluation/_archive/`，共 **25 个**；`cost_frontier`、`execution_cost` 因被 tests 以 `from evaluation import x` 引用而保留。
4. 边界检查复用并扩展 `tests/test_module_boundaries.py`（AST 扫描），新增 3 条：`core` 只依赖自身；除 `evaluation` 外包禁止 import `evaluation`；`pipelines` 禁 `server`/`strategy`/`cli`/`evaluation`。未引入 import-linter（避免双工具）。
5. `evaluation/perp_bos_forward.py`、`evaluation/base_rate_forward.py` 上移至 `research/`（被 jobs/server/cli/pull 引用）；共享原语拆出 `research/squeeze_scan.py`（挤压扫描核心）与 `research/funding.py`（资金费读取）。
6. `tests/` 按域分目录仍按 D4 延后，本次未做。
