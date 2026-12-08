# 宇宙普查（Universe Census）v1

- **状态**：2026-12-07 冻结口径；只做事实层，不产生信号、不进台账、不做收益。
- **定位**：在讨论任何横截面/类别/全市场策略之前，先回答“我看到的名单是谁、
  有多长历史、能不能交易、本地有多少数据”。
- **代码**：`derivatives/universe.py`（端点解析）+ `evaluation/universe_census_report.py`。
- **产物**：`.data/universe/snapshots/<UTC>/`（原始快照）与
  `.data/trade-review/UNIVERSE_CENSUS.md/.json`。

## 一、非目标

- 不选币、不排序、不生成交易信号。
- 不下载全市场 K 线；只 join 本地已有缓存。
- 不估计点差：`/fapi/v1/ticker/24hr` 不返回 bid/ask，不用高低价差冒充。
- 不把当前快照当历史宇宙；退市偏差单独标注。

## 二、数据源与快照

| 端点 | 用途 | 关键字段 |
| --- | --- | --- |
| `/fapi/v1/exchangeInfo` | 合约目录、类别、上市日、状态、精度 | `symbol`、`baseAsset`、`underlyingType`、`underlyingSubType`、`contractType`、`status`、`onboardDate`、`deliveryDate`、filters |
| `/fapi/v1/ticker/24hr` | 当前流动性/涨跌 | `lastPrice`、`priceChangePercent`、`quoteVolume`、`count`、`highPrice`、`lowPrice` |

原始响应按 UTC 时间戳落盘，append-only；同一时刻重跑覆盖同目录。`main --offline`
读取最近一次快照，不触网。

## 三、口径

| 项 | 取值 |
| --- | --- |
| 可交易 | `status == TRADING`；`SETTLING` / `PENDING_TRADING` 单列，不进可交易池 |
| 合约类型 | `PERPETUAL` / `TRADIFI_PERPETUAL` / `CURRENT_QUARTER` / `NEXT_QUARTER`；季度合约单列 |
| 类别 | `underlyingType`；未知值记 `UNKNOWN`，不丢弃 |
| 去重 | 原始合约数 + unique `(baseAsset)` 两个口径都给 |
| 历史长度 | `now - onboardDate`（上市日，不是首根 K 线） |
| 本地覆盖 | `.data/klines/usdm/{symbol}_{interval}.parquet`；按 `5m`/`1h`/`4h` 优先 |
| 流动性 | 24h `quoteVolume`；分桶 `<1M` / `1–10M` / `≥10M` USD |
| 波动代理 | `(highPrice - lowPrice) / lastPrice`，只作描述 |
| 存活代理 | `SETTLING` 数量按类别统计；这只是**近期**退市，不是完整退市历史 |

## 四、输出

1. **类别概览**：每个 `underlyingType` 的合约数、可交易数、unique base、本地有缓存数、
   24h 成交额中位数、上市天数中位数、上市 <1 年占比。
2. **年龄分桶**（可交易）：`<90d`、`90–365d`、`1–2y`、`2–5y`、`>5y`。
3. **流动性分桶**（可交易）：按类别统计 `quoteVolume` 三分桶。
4. **本地覆盖**：有任意 USD-M K 线的品种数、按 interval 的覆盖；列出
   “成交额最高的未缓存品种”前 20，作为补数优先级。
5. **状态与合约类型**：`TRADING` / `SETTLING` / `PENDING_TRADING` 与四种 contractType。

## 五、后续研究闸门（写死，不因结果调整）

- **G1 类别对比**：某类别 `TRADING ≥ 30` 且上市 ≥1 年的品种 `≥ 30`，才允许做类别
  收益对比；否则只报事实。
- **G2 横截面样本**：品种需 ≥500 根目标周期 K 线、24h `quoteVolume ≥ $1M`、
  `status=TRADING`，才进入横截面排序研究；资格必须 as-of，不能用今天的流动性。
- **G3 退市**：拿不到完整退市名单时，所有宇宙级结论必须写
  “survivor-conditional”，不得写“全市场”。

## 六、禁止

- 不得用一次 `ticker/24hr` 快照回测“涨幅榜”；它只能驱动实时 paper。
- 不得把 `SETTLING` / `PENDING_TRADING` 当可交易。
- 不得把 `PERPETUAL` 与季度合约混算。
- 不得用统一 14bp 成本代替按品种成本；本报告不估计成本，只给流动性事实。
- 不得把 `UNKNOWN` 类别静默合并进 `COIN`。

## 七、首次执行（2026-12-07）

快照 `.data/universe/snapshots/20261207T155151Z/`；报告
`.data/trade-review/UNIVERSE_CENSUS.md/.json`。

| 项 | 数值 |
| --- | --- |
| 合约总数 | 965（TRADING 822 / SETTLING 138 / PENDING_TRADING 5） |
| 合约类型 | PERPETUAL 705 / TRADIFI_PERPETUAL 256 / 季度 4 |
| 本地有任意 USD-M K 线 | 36 / 965（5m 26、1h 31、4h 21） |
| 上市 <1 年（TRADING） | 327 / 822（39.8%） |
| 上市 <2 年（TRADING） | 550 / 822（66.9%） |
| 24h 成交额 ≥$10M | 205；$1–10M 416；<$1M 201 |

**类别结论**：

- **只有 COIN 具备多年度历史**：568 个 TRADING、519 个 unique base、上市天数中位数
  717 天、<1 年占比 13.2%。
- **所有 TradFi 类别都是 100% <1 年**：EQUITY 中位数 158 天、HK 119 天、
  COMMODITY 294 天、KR 116 天、TW 5 天、CN 111 天、FX 77 天。它们目前只能做
  前向观察，不能做跨 regime 回测。
- **G1 直接失败**：EQUITY 虽然有 209 个 TRADING，但 0 个上市满 1 年；COMMODITY
  只有 8 个，达不到 ≥30。类别收益对比当前不可做。
- **流动性不差，历史不够**：COMMODITY 24h 成交额中位数 $172.8M、EQUITY $1.7M，
  但都不足以支撑“类别 alpha”结论；它们的高成交额只说明可交易，不说明可回测。
- **补数优先级**：未缓存且 24h 成交额最高的是 BTCUSDC（$3.8B）、XAGUSDT（$1.06B）、
  SOXSUSDT（$889M）、POWERUSDT（$857M）、ANTUSDT（$837M）。

**判读**：下一步若做横截面，先限定在 COIN 的 519 个 unique base；TradFi 只能
做实时/前向观测，或等历史够长。任何“股票合约 vs 加密”的对比，今天写出来都是
拿 158 天样本讲 regime 故事。

## 八、COIN 面板（Stage 1a）

- **选择**：`underlyingType=COIN`、`status=TRADING`、24h `quoteVolume ≥ $1M`，
  按成交额降序取前 N（默认 100）。
- **周期**：4h（24h 回看 = 6 根），起点 `max(onboardDate, 2020-01-01)`。
- **下载**：复用 `server.quotes.load_ohlcv_range` → `.data/klines/usdm/`；
  单品种失败只记录，不中断批次。
- **面板**：宽表（time × symbol）的 close 与 4h quoteVolume；
  `.data/panels/coin_4h_close.parquet`、`coin_4h_quote_volume.parquet`。
- **as-of 资格**（每个 4h 时点独立判定）：
  1. 上市满 30 天（180 根）；
  2. 过去 30 天 4h quoteVolume 中位数 ≥ $1M；
  3. 当前 close 有效。
- **产物**：`.data/trade-review/COIN_PANEL.md/.json`；只报覆盖与资格，
  **不报收益、不做排序结论**。
- **存活偏差**：仍是当前名单；138 个 `SETTLING` 没有 K 线，面板不含退市品种。
  排序研究必须写 `survivor-conditional`，并另立预注册。
- **已知缺陷**：`币安人生USDT` 这类中文符号无法进入 `Instrument`（只允许大写字母
  与数字，长度 5–20），下载必然失败，在面板里占一列全 NaN。报告里的“从未达标
  品种”是这一限制，不是数据质量问题。要修就先改 `instruments.py` 的符号规则，
  会牵动全部工具链；本轮不修，只在面板里留痕。

## 九、24h 排序横截面（Stage 2a，探索性）

- **规则 `coin-xs-v1`**（`evaluation/coin_xs_report.py`，冻结）：
  每 6 根 4h（24h）调仓、回看 6 根、持有 6 根；按过去 24h 收益排序，
  做多输家、做空赢家，每边至少 5 个（额度上限 10%）；等权、美元中性；
  每腿 14bp 往返成本；时间块 bootstrap（30 天）。
- **定位**：单因子、单参数描述检验。**不进台账、不写成候选、不接 paper**。
- **执行（2026-12-07，2,469 期）**：毛 −0.194%、净 −0.474%
  （CI [−0.658, −0.312]，t −4.66）；多头腿 +0.112%、空头腿 +0.305%。
  即 24h 动量（做多赢家）毛约 +0.19%，但每腿毛均值仅 0.097%，低于每腿 14bp 成本。
- **分年幅度差一个数量级**：毛均值（反转腿）2020 −0.19、2021 −0.46、2022 −0.09、
  2023 −0.15、2024 **+0.05**、2025 −0.08、2026 −0.45（%）。换算成动量方向
  （取反）6/7 年为正：2021/2026 约 33bp/腿，2022/2025 只有 4bp/腿 —— 后者
  连手续费都不够。方向稳，幅度不稳，且平均幅度低于成本。
- **判读**：24h 涨幅榜/跌幅榜在 top-100 流动池上，信息量约 10bp/腿/日，
  与成本同量级；比“有没有 edge”更根本的问题是换手成本。要继续只能换更长的
  持有期或更便宜的成交假设，那是新的假设、新的预注册。
- **未扣**：资金费、点差、冲击、品种间相关。面板是当前 top-100，选择偏差与
  存活偏差同时存在。
