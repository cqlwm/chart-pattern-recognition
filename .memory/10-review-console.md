# 复盘台（Review Console）设计稿

> 状态：**P0+P1 已落地（2026-11-14）**。P2 的成交明细下钻与回放/盲测尚未实现。
> 目标读者：老李（评审）、后续实现者（含 AI）。

## 0. 落地范围（2026-11-14）

已落地：

- 后端 `review/` 领域包 + `/api/review` 四类接口；
- 108 笔仓位导入、并发敞口、规模分位、成交近似覆盖；
- MAE/MFE、捕获率、MAE 倍数、入场效率、出场后漂移（服务端计算并缓存）；
- 主图 `ReviewLayer` primitive（持仓带、入/出场、MAE/MFE）；
- 左侧队列 + 中间主图 + 右侧详情的三栏复盘模式；
- **复用主图工具**：绘图栏、Alpha/Zigzag/SMC、技术指标与「指标」按钮在复盘模式保持可用；
  绘图/区间框选激活时复盘快捷键自动让位，策略回测在复盘模式禁用（避免用 80 根窗口误跑回测）；
- 画像页签（KPI + 方向/持仓/规模/标的分组）与交叉筛选；
- 键盘 `J/K/Shift+J/K/Enter/1/2/3/F/Esc`；
- 标注 append-only 落盘、URL hash 恢复、localStorage UI 状态。

与初版设计稿的差异：

| 初版设计 | 实际落地 | 原因 |
| --- | --- | --- |
| 底部抽屉 | 三栏模式（左队列/中图/右详情） | 复盘需要纵向 K 线空间，底部抽屉会压扁持仓区间 |
| 结论四类（做对/做错/靠运气/噪音） | 过程三档（做对/做错/说不清）+ 自动盈亏结果 | 避免把「过程对但亏损」误判成做错 |
| `r_multiple` | `mae_multiple` | 外部交易无止损，`pnl_pct/|mae_pct|` 不是事前 R |
| 成交明细精确归属 | `fill_count/fill_coverage` 近似匹配 | Binance 成交流水没有 positionId |
| M1 只承诺逐笔 | 同时交付画像 + 交叉筛选 | 画像层才是「他靠什么赚钱」的入口 |

P2 未实现：成交级买卖点、逐根回放、盲测幕布、自动标签。接口与数据结构已预留。


## 1. 问题与目标

**现状缺口**

| 能力 | 现状 | 缺口 |
| --- | --- | --- |
| 逐笔复盘 | `evaluation/trade_review.py` 离线批处理，产出 `.data/trade-review/*.md` | 只能读报告，不能在图上逐笔跳转 |
| 交易清单 | 前端 `results-drawer` 的「交易清单」tab，绑定回测结果 | 只服务回测，无法加载外部交易集 |
| 图表聚焦 | `chart.focusTrade()` 仅横向滚到入场 K 线，不改缩放 | 看不到"入场→出场"全过程 |
| 键盘 | 无全局快捷键 | 108 笔只能靠鼠标点 |

**目标**：在现有图表终端内新增「复盘台」，把任意交易集变成可顺序浏览的对象——图上直接看到一笔交易从入场到出场的全过程，键盘一键前后跳转，可标注结论与备注。

**非目标**（红线）
- 不产生交易建议，不输出"该不该跟"
- 不替代 `evaluation/trade_review.py` 的离线归因，不改 Tier、不写 `evidence/`
- 不为外部交易集生成策略信号

## 2. 复用与新增

设计原则：**图表数据一律走 `/api/chart`，复盘 API 只提供交易与人工标注。**

| 能力 | 现状 | 本次处理 |
| --- | --- | --- |
| `/api/chart?start&end` | 已支持闭区间，自动覆盖 `[start, 最新]` | **零改动复用** |
| `chart.focusTrade()` | 横向滚动，不改缩放 | 新增 `focusWindow(start, end, padBars)`，保留旧方法 |
| `results-drawer` | 回测三 tab（概览/交易清单/研究记录） | 新增第四个场景：复盘台（独立 drawer，避免与回测语义混用） |
| `BacktestTrade` | `entry_time/exit_time/entry/exit/bars/net/mfe/mae` | 新增 `ReviewTrade`，不复用旧类型（字段语义不同） |
| 表格样式 | `.trade-table` 8 列 | 复用样式，列扩到 12 列 |
| 键盘 | 无 | 仅复盘台激活时接管 `J/K/Enter/1-4`，避免与绘图冲突 |

**不复用的理由**：`BacktestTrade` 的 `mfe/mae` 是回测撮合产出的净值口径；复盘台的 `mae_pct/mfe_pct` 是行情极值口径，且带 `metrics_source` 状态。混用会让「缺失」与「为 0」无法区分。

## 3. 信息架构

三处改动，不动主布局：

```
┌─ topbar ────────────────────────────────[复盘]──┐   ← 新增入口按钮
├──────────────────────────────────────────────────┤
│                                                  │
│                  图表（现有）                     │  ← 新增叠加层
│        持仓区间阴影 · 入/出场箭头 · MAE/MFE 虚线   │
│                                                  │
├─ review-drawer ──────────────────────────────────┤
│ 筛选条：全部/未复盘/盈利/亏损 · 进度 37/108      │
│ ┌──────────── 交易列表 40% ────────┬─ 详情 60% ─┐ │
│ │ # 标的 方向 持仓 盈亏 复盘状态   │ 指标 + 备注 │ │
│ └──────────────────────────────────┴────────────┘ │
└──────────────────────────────────────────────────┘
```

- **入口**：topbar「复盘」按钮，打开抽屉并恢复上次位置
- **列表在左、详情在右**：一屏内完成"看列表 → 看图 → 写结论"，不用来回切 tab
- **图表在上**：保持纵向三段式，与现有 `results-drawer` 的观感一致

## 4. 交互规格（核心）

### 4.1 点击一行发生什么

1. 读该笔 `opened/closed`
2. 按持仓时长自动选周期（见下表）
3. 调用 `/api/chart?symbol&interval&start&end`，加载与主图一致的 **1000 根**；
   窗口右端 = 出场后 40 根，其余历史用于指标/结构计算
4. 首屏用 `focusReviewWindow` 聚焦持仓区间；渲染叠加层并高亮该行，
   用户可缩放/平移到其余 1000 根历史

| 持仓时长 | 周期 | 加载根数 |
| --- | --- | --- |
| < 2h | 5m | 1000 |
| 2h – 12h | 15m | 1000 |
| 12h – 3d | 1h | 1000 |
| > 3d | 4h | 1000 |

规则目标：**数据深度与主图一致（默认 1000 根），首屏让持仓区间占视窗约 40%–60%**，
既不糊成一点，也不至于看不到前后文；指标/结构需要的历史由其余 K 线提供。

**周期入口只有一个：图表。** 复盘队列不再提供周期下拉；选中交易时按上表自动定周期，
需要细看时直接在图表顶栏或面板下拉切换，复盘按新周期重载当前交易并重算 MAE/MFE。
手动切换只作用于当前这笔，下一次选中交易（鼠标或 J/K）恢复自动周期。

### 4.2 键盘

| 键 | 动作 |
| --- | --- |
| `J` / `↓` | 下一笔 |
| `K` / `↑` | 上一笔 |
| `Enter` | 标记已复盘 |
| `1` `2` `3` `4` | 打结论：做对 / 做错 / 靠运气 / 噪音 |
| `F` | 切换「只看未复盘」 |
| `Esc` | 关闭复盘台 |

键盘仅在复盘台打开且焦点不在输入框时生效。绘图工具激活时自动让位。

### 4.3 状态记忆

- `localStorage`：当前数据集、当前交易 id、筛选条件
- URL hash：`#review/{dataset}/{trade_id}`，刷新与分享可复原
- 已复盘状态写回 `.data/review/{dataset}.notes.jsonl`，不依赖浏览器

### 4.4 详情卡字段

| 分区 | 字段 |
| --- | --- |
| 基本 | 标的、方向、杠杆、名义金额、开/平时间、持仓时长 |
| 结果 | 盈亏、收益率、R 倍数 |
| 解剖 | MAE、MFE、捕获率、入场效率、出场后漂移 |
| 人工 | 结论、标签、备注 |

MAE/MFE 用一对镜像条展示（以入场价为 0 轴，左负右正），比看数字更快。

## 5. 数据模型

```python
class ReviewSide(StrEnum):      LONG = "LONG";      SHORT = "SHORT"
class ReviewStatus(StrEnum):    PENDING = "PENDING"; REVIEWED = "REVIEWED"; SKIPPED = "SKIPPED"
class ReviewVerdict(StrEnum):   GOOD = "GOOD"; WRONG = "WRONG"; LUCKY = "LUCKY"; NOISE = "NOISE"
class MetricsSource(StrEnum):   COMPUTED = "COMPUTED"; PARTIAL = "PARTIAL"; MISSING = "MISSING"

class ReviewTrade(BaseModel):
    id: str                     # dataset 内唯一，用 positionId
    symbol: str
    side: ReviewSide
    leverage: float
    opened_ms: int
    closed_ms: int
    entry_px: float
    exit_px: float
    qty: float
    notional: float
    pnl: float
    mae_pct: float | None        # 缺失为 None，绝不用 0 填充
    mfe_pct: float | None
    capture: float | None
    r_multiple: float | None
    metrics_source: MetricsSource
```

**枚举统一放 `src/chart_pattern_recognition/enums.py`**（按 `03-coding-design.md` 的枚举集中约定），禁止散落字符串。

**存储分离**（原始数据只读，人工标注追加）：

```
.data/review/{dataset_id}.json          # 交易 + 计算指标，导入后不再改写
.data/review/{dataset_id}.notes.jsonl   # 结论/标签/备注，每行一条，追加写
```

用 JSONL 存标注而不是回写 JSON：避免并发写坏整份数据集，也便于 git diff。

## 6. 后端接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/review/datasets` | 数据集清单（名称、笔数、已复盘数） |
| `GET` | `/api/review/datasets/{id}` | 交易列表 + 指标 + 最新标注 |
| `POST` | `/api/review/datasets/{id}/notes` | 追加一条标注（不覆盖历史） |
| `POST` | `/api/review/import/binance` | 按 `portfolioId` 拉仓位历史并落盘 |

**图表不新增接口**：前端拿到 `trade` 后自行算出 `start/end` 调 `/api/chart`。这样复盘台天然继承图表的所有能力（指标、形态、SMC 图层），不必重复实现。

## 7. 指标计算

新增 `evaluation/review_metrics.py`，纯函数，便于测试：

```python
def compute_metrics(bars: pd.DataFrame, trade: ReviewTrade) -> TradeMetrics
```

| 指标 | 公式（LONG；SHORT 取反） |
| --- | --- |
| `mae_pct` | `min(low) / entry_px - 1` |
| `mfe_pct` | `max(high) / entry_px - 1` |
| `capture` | `pnl_pct / mfe_pct`，`mfe_pct <= 0` 时为 `None` |
| `r_multiple` | `pnl / (|mae_pct| × notional)`，`mae_pct == 0` 时为 `None` |

**边界处理（必须写测试）**
- 代币化股票休市：窗口内 K 线缺口 > 10% 的预期根数 → `PARTIAL`，报告里注明
- 窗口内无 K 线 → `MISSING`，前端显示「行情缺失」而不是画一条直线
- `entry_px` 为 0 或负 → 拒绝导入
- 开平仓时间相同 → 允许，`mae=mfe=0`，`capture=None`

## 8. 分阶段

| 阶段 | 范围 | 交付 |
| --- | --- | --- |
| **M1** | 导入 + 列表 + 跳转 + MAE/MFE + 键盘 | 能在一小时内把 108 笔过一遍 |
| M2 | 结论/标签/备注/进度 | 复盘结果可留存、可筛选 |
| M3 | 自动标签：入场时形态、ATR 分位、结构位距离 | 复用 `analysis/snapshot.py`，**必须 as-of** |
| M4 | 汇总统计：分组胜率、捕获率分布、结论与盈亏交叉表 | 回答"哪类交易他做得最好" |

M1 是唯一承诺交付的范围；M2 视使用频率决定。

## 9. 风险

| 风险 | 处置 |
| --- | --- |
| **后视偏差** | 指标只用 `[opened, closed]` 内数据；M3 自动标签强制 as-of，禁止未来函数 |
| 代币化股票休市 | `PARTIAL` 标记，统计时单独列出，不混入均值 |
| 样本量小 | 108 笔、分 4 类后每类 20 余笔，只做描述性统计，不做显著性结论 |
| 性能 | 单数据集 ≤ 500 笔，一次性返回；K 线走现有 `ttl` 缓存 |
| 与绘图工具抢键盘 | 键盘处理挂在与 `drawingController` 互斥的模式下 |

## 10. 验收标准

- [ ] 108 笔用键盘连续浏览一遍 < 60 秒，无需鼠标
- [ ] 单笔跳转 P95 < 300ms（缓存命中）
- [ ] MAE/MFE 与手工核算（同一根 K 线）误差 < 0.1%
- [ ] 行情缺失的样本在界面上明确可见，不出现假数据
- [ ] `uv run pytest` / `uv run pyright` / `uv run ruff check .` 全绿

## 11. 待老李确认的三件事

1. **入口位置**：topbar 按钮开独立抽屉（本文案），还是并入现有回测抽屉做第四 tab？前者语义干净，后者少一个抽屉。
2. **范围**：M1 就够用，还是 M1+M2 一起做？
3. **数据集**：只做「熬鹰资本」这一个，还是设计成通用导入（后续可接自己的纸面交易）？
