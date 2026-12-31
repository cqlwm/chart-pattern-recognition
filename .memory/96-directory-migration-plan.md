# 目录迁移执行计划（2026-12-31）

依据：`.memory/95-directory-structure.md`。决策已确认：
D1 上 `src/` 布局 · D2 部署入口留根、`docker/` 与 `cloudflare/` 进 `ops/` · D3 保留 `CLI/` · D4 `tests/` 分目录延后（本次不做） · D5 `arena` 留本仓。

## 0. 基线与验收口径

- 起跑线：迁移前快照 commit（见文末执行记录）。
- 基线验证结果：
  - `uv run pytest -q`：**4441 passed / 1 failed / 1 skipped**（81.8s）。失败项 `tests/test_squeeze_midsmall_report.py::test_real_cache_reproduces_existing_midsmall_report` 为既有失败：依赖本地 `.data` 真实缓存、硬编码统计数字，属缓存数据漂移，与本次迁移无关。
  - `uv run pyright`：0 errors, 0 warnings。
  - `uv run ruff check .`：All checks passed。
  - `web`：67 个前端测试文件通过；`web-arena`：5 个通过。
- **验收口径**：不新增失败。每批结束后：pyright 0/0、ruff All passed、pytest 为 4441+ passed 且仅保留上述 1 个既有失败；前端批次追加两条前端的 `npm test` 通过。

## 1. 范围

本次执行 B1–B4 + 文档同步（B5 收尾）。`tests/` 按域分目录（D4 延后）不在本次范围。

| 批次 | 内容 | 产出 commit |
| --- | --- | --- |
| B1 | 零风险收纳：archive/、ops/、.data/probes/、清 .bak、strategy report 归位 | 1 个 |
| B2 | 前端归位：`web`→`frontends/chart`、`web-arena`→`frontends/arena` | 1 个 |
| B3 | 源码树：`src/` 布局 + 顶层 19 个 .py 归 `core/`（13）与 `pipelines/`（5），`paper_demo` 归档 | 1 个 |
| B4 | 边界固化：修 4 处 `evaluation` 反向引用；扩展 `test_module_boundaries.py`；`evaluation/` 活动与 `_archive/` 二分 | 1–2 个 |
| B5 | 文档与配置收尾：README/AGENTS/.memory 路径同步、.gitignore/.dockerignore、95 文档状态更新 | 1 个 |

## 2. 分批步骤

### B1 零风险收纳

1. 建目录：`archive/`、`ops/`、`.data/probes/`。
2. `git mv demos archive/demos`；`git mv migrations archive/migrations`；`git mv chart_pattern_recognition/paper_demo.py archive/paper_demo.py`（0 引用，demo 入口）。
3. `git rm evidence/*.bak-*`（9 个，git 历史保留）。
4. `mv leg_chip_*.txt .data/probes/`（未跟踪、`.gitignore` 已排除；删掉 `.gitignore` 的 `/leg_chip_*.txt` 规则）。
5. `strategy/*_report.py`：
   - `alpha_breakout_no_overlap_levels_report.py`、`alpha_breakout_no_overlap_report.py`、`alpha_double_break_fvg_report.py`、`alpha_fvg_break_report.py`、`alpha_zigzag_fvg_pullback_report.py` → `evaluation/`（改 `from .builtins/contracts/data/engine/registry/stats/money_management` 为 `from ..strategy.xxx`；`tests/test_alpha_*_report.py` 的 import 同步改）。
   - `money_report.py`（0 引用）→ `archive/`。
6. `git mv cloudflare ops/cloudflare`；`git mv docker ops/docker`（Dockerfile 的 nginx 配置路径随后在 B2 改到 `ops/docker/nginx.conf`）。
7. `git mv CLI archive/CLI`? 否——D3 保留 `CLI/` 原地。
8. 验证：`pytest`（应仍 4441 passed/1 failed）、`pyright`、`ruff`。

### B2 前端归位

1. `mkdir frontends`；`git mv web frontends/chart`；`git mv web-arena frontends/arena`；未跟踪的 `node_modules/`、`dist/` 用 `mv` 迁到新位置（若残留旧目录则删除空壳）。
2. 改引用：
   - `Dockerfile`：`COPY web/...` → `frontends/chart/...`；`COPY web-arena/...` → `frontends/arena/...`；`COPY docker/nginx.conf` → `ops/docker/nginx.conf`。
   - `start.sh`：`for web_dir in web web-arena` → `frontends/chart frontends/arena`；所有 `web`/`web-arena` 路径（`cd`、`npm`、提示）同步。
   - `.dockerignore`、`.gitignore`：`web/...` → `frontends/...`；`web/dist/` → `frontends/*/dist/`。
   - 检查 `frontends/chart/scripts/run-tests.mjs`、`vite.config.ts` 是否有硬编码父路径。
3. 验证：两个前端 `npm test`、`npm run build`；`docker build --target web .`、`--target arena_web .`；`./start.sh --dry-run`（若支持）。

### B3 源码树

1. `mkdir src && git mv chart_pattern_recognition src/chart_pattern_recognition`。
2. 建 `core/`、`pipelines/` 包（各含 `__init__.py`）：
   - `core/`：`alpha_trend_indicator.py`、`atr.py`、`entries.py`、`evidence_tier.py`、`exits.py`、`indicators.py`、`instruments.py`、`intervals.py`、`oscillators.py`、`patterns.py`、`squeeze_momentum.py`、`trend_bars.py`、`zigzag.py`。
   - `pipelines/`：`convergence_jobs.py`、`data_probe.py`、`jobs.py`、`pipeline.py`、`pull.py`。
3. 批量改 import（用 AST 脚本，按文件所在层级精确改写 `ast.ImportFrom.level/module`）：
   - 包内一级子包：`from ..X` → `from ..core.X` 或 `from ..pipelines.X`；二级子包：`from ...X` → `from ...core.X` 等。
   - 移动后的 `core/`、`pipelines/` 内部互引：同目录保留 `from .X`，跨目录改 `from ..core.X` / `from ..pipelines.X`。
   - tests：`from chart_pattern_recognition.X` → `...core.X` / `...pipelines.X`；同步字符串形式的 subprocess/monkeypatch 目标（如 `"chart_pattern_recognition.jobs.xxx"` → `"chart_pattern_recognition.pipelines.jobs.xxx"`）。
   - 同步 `cli/app.py` 等处 `from ..jobs import` 类引用。
4. 配置：
   - `pyproject.toml`：`packages = ["src/chart_pattern_recognition"]`；`pythonpath = ["src"]`。
   - `pyrightconfig.json`：`include = ["src/chart_pattern_recognition", "tests"]`，加 `"extraPaths": ["src"]`。
   - `Dockerfile`：`COPY src/chart_pattern_recognition ./src/chart_pattern_recognition`（保持 `packages` 路径可构建）。
   - `CLI/cpr`：若 `uv run` 找不到包则设 `PYTHONPATH=src`（先验证 `uv run cpr --help`）。
   - `tests/test_module_boundaries.py`：`_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "chart_pattern_recognition"`。
   - tests 中 `Path(__file__).resolve().parents[1]` 的相对项目根引用**不受影响**（tests 仍在根目录下一层）。
   - 扫描源码内其他 `Path(__file__)` 相对路径计算（目录深度变化）。
5. 验证：pytest / pyright / ruff / `uv run cpr --help` / `docker build --target app .`。

### B4 边界固化

1. 修 4 处 `evaluation` 反向引用：`server/query_api.py`、`cli/app.py`、`pipelines/pull.py`、`pipelines/jobs.py` 引用的 `evaluation.perp_bos_forward`（`LEDGER_PATH, Record, load_ledger`）共享读取逻辑上移到 `research/`（新模块 `research/forward_ledger.py`），`evaluation/perp_bos_forward.py` 改为 import 它。
2. 扩展 `tests/test_module_boundaries.py`（复用现有 AST 检查，不引入 import-linter）：
   - `core` 不 import 任何业务域/`pipelines`/`research`/`evaluation`；
   - 所有非 `evaluation` 包不 import `evaluation`（产品域 + `<core/pipelines/market/analysis/strategy/trading/derivatives/review/replay/arena/server/cli/research/social>`）；
   - `pipelines` 不 import `server`/`strategy`/`evaluation`。
3. `evaluation/` 活动/`_archive/` 二分：
   - 活动集判定：近 90 天有 git 提交 ∪ 被非 evaluation 代码引用 ∪ 被活动集 import ∪ 其同名测试被直接保留的脚本。
   - 其余移 `evaluation/_archive/`，同步修正测试 import（不改测试语义）。
   - 归档后验证 pytest 全绿；记录活动集/归档集清单到 `.memory/95` 附录或本文件。
4. 验证：pytest / pyright / ruff。

### B5 文档与配置收尾

1. 批量替换 README.md、AGENTS.md、.memory/01-system-architecture.md、.memory/03-coding-design.md、CLI/README.md 中的路径：
   - `web/` → `frontends/chart/`、`web-arena/` → `frontends/arena/`
   - `chart_pattern_recognition/atr.py` 等顶层模块路径 → `src/chart_pattern_recognition/core/atr.py`（只改路径示例，不改正文论述）
   - `docker/nginx.conf` → `ops/docker/nginx.conf`、`cloudflare/` → `ops/cloudflare/`
2. `.gitignore` / `.dockerignore` 终稿。
3. 更新 `.memory/95-directory-structure.md`：状态由「提议」改为「已执行」，附迁移结果与活动/归档清单。
4. 本文件末尾追加执行记录（commit hash、每批验证数字）。

## 3. 风险与回滚

- **每批一个 commit**；失败 → `git reset --hard <该批前 commit>` 后重做。
- 高危点：`__file__` 路径计算（tests 5 处，B3 需改 `test_module_boundaries.py`）、字符串形式的模块路径（tests 多处 monkeypatch / `-m`）、`evaluation/` 内部 798 条相对 import（B4 只做整文件移动 + 同层相对路径，不拆文件）。
- B3 的 import 改动用脚本执行（AST 解析 + 精确替换），改完由 pyright + pytest 双兜底。
- 不做的事：不改包名 `chart_pattern_recognition`、不改 `.data`/`evidence`/`reports`/`.memory` 目录名、不动测试逻辑。

## 4. 执行记录

（执行时逐批追加）

### 起跑线

- 迁移前快照：`7fa84f8 chore: 迁移前快照（smc 策略工作、目录结构方案与迁移计划）`
- 基线：pytest 4441 passed / 1 failed（既有 `test_real_cache_reproduces_existing_midsmall_report`：本地缓存数据漂移）/ 1 skipped；pyright 0 errors；ruff All passed；web 67、web-arena 5 个前端测试通过。

### B1 `e92861b` refactor: 目录迁移 B1——归档收纳、报告脚本迁回 evaluation

- 建 `archive/`、`ops/`、`.data/probes/`；`demos/`、包内 `migrations/`、`paper_demo.py`、`money_report.py` → `archive/`；`tests/test_migration_instruments.py` 随其迁移模块归档。
- 清 `evidence/*.bak-*` 共 9 个；根目录 `leg_chip_*.txt` → `.data/probes/`；`docker/` → `ops/docker/`；`cloudflare/` 为无源码空壳 → 删除。
- `strategy/*_report.py` 5 个 → `evaluation/`，同步改 import 与 5 个测试文件。
- 验证：pytest **4433 passed / 1 failed / 1 skipped**（-8 = 随迁移归档的测试）；pyright 0 errors；ruff All passed。

### B2 `8de61c2` refactor: 目录迁移 B2——前端归位 frontends/chart 与 frontends/arena

- `web/` → `frontends/chart/`；`web-arena/` → `frontends/arena/`；Dockerfile、start.sh、.gitignore、.dockerignore 同步；nginx 配置走 `ops/docker/nginx.conf`。
- 验证：两前端 `npm test`（67 + 5 文件）与 `npm run build` 通过；`docker build --target web|arena_web` 成功；`tests/test_start_script.py` 11 passed。

### B3 `4b5c23d` refactor: 目录迁移 B3——源码树 src/ 布局，顶层模块归入 core/ 与 pipelines/

- `chart_pattern_recognition/` → `src/chart_pattern_recognition/`；19 个顶层 `.py` → `core/`（13）/ `pipelines/`（5）/ `archive/`（paper_demo）。批量重写 396 个文件的 import（含 tests 的 monkeypatch 字符串与 `-m` 路径）。
- 配置：pyproject `packages`/`pythonpath = ["src", "."]`（tests 内 `from tests.xxx import` 需要 `.`）、pyrightconfig include + extraPaths、Dockerfile COPY、`test_module_boundaries` 的 `_PACKAGE`。
- 验证：pytest **4432 passed / 1 failed / 1 skipped**（-1 skip 为 `plotext` extra 被 `uv sync` 移除，已用 `uv sync --extra charts` 恢复）；pyright 0；ruff All passed；`uv run cpr --help`、`./CLI/cpr --help` 正常；`docker build --target app` 成功且镜像内 import 正常。

### B4 `278da8a` refactor: 目录迁移 B4——前向台账与共享基建下沉 research，未引用评估脚本归档 _archive

- 共享基建下沉：`research/squeeze_scan.py`（12 个符号，来自 squeeze_momentum_report）、`research/funding.py`（6 个符号，来自 smc_ob_v2）；`evaluation/perp_bos_forward.py`、`evaluation/base_rate_forward.py` → `research/`。
- 引用方同步：server/query_api、cli/app、pipelines/pull、pipelines/jobs、evaluation（candidate_beta_audit、squeeze_midsmall_report）、6 个测试文件。
- `evaluation/_archive/`：25 个无引用脚本（引用规则见 95 附录）；归档内相对 import 上升一层。
- 边界：`tests/test_module_boundaries.py` 新增 3 条契约（共 7 个边界测试通过）。
- 验证：pytest **4436 passed / 1 failed / 1 skipped**；pyright 0；ruff All passed。

### B5 `f098576` docs: 目录迁移 B5——文档路径同步与 95/96 方案执行记录

- README / AGENTS / CLI/README / .memory 共 25+ 篇文档路径同步：`src/chart_pattern_recognition/`、`frontends/chart|arena/`、`core/|pipelines/` 模块名、`research/` 前向模块、归档模块路径与 `_archive` 命令；README 目录块重写。
- 95 文档状态改为「已执行」并附执行结果附记；96 追加本记录。

### 终验（B5 后）

| 项 | 结果 |
| --- | --- |
| `uv run pytest -q --basetemp=.pytest-tmp` | 4436 passed / 1 failed（既有 squeeze 数据漂移）/ 1 skipped |
| `uv run pyright` | 0 errors, 0 warnings |
| `uv run ruff check .` | All checks passed |
| `uv run cpr --help` / `./CLI/cpr --help` | 正常 |
| `frontends/chart` npm test / build | 通过（67 个测试文件） |
| `frontends/arena` npm test / build | 通过（5 个测试文件） |
| `docker build --target app / web / arena_web` | 成功；镜像内 import 正常 |
