/** studies 纯逻辑：key、规格收集、请求构造、dataset 索引与窗口校验。 */

import type { ChartQuery } from "./api.ts";
import { getIndicator, type IndicatorDef } from "./indicators.ts";
import {
  buildStudiesRequest,
  collectStudySpecs,
  datasetFor,
  indexStudyDatasets,
  studiesIdentityMatches,
  studiesWindowMatches,
  studyKey,
  studySpecFor,
} from "./indicatorStudies.ts";
import type { IndicatorInstance } from "./indicatorInstances.ts";
import type {
  AlphaPoint,
  ChartResponse,
  StudiesResponse,
  StudyDataset,
  StudyWindow,
} from "./types.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertDeepEqual(actual: unknown, expected: unknown, label: string): void {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(
      `${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    );
  }
}

function indicatorDef(id: string): IndicatorDef {
  const def = getIndicator(id);
  if (def === null) {
    throw new Error(`测试指标不存在：${id}`);
  }
  return def;
}

function instance(
  id: string,
  defId: string,
  params: Record<string, number> = {},
  visible = true,
): IndicatorInstance {
  return {
    instanceId: id,
    def: indicatorDef(defId),
    params,
    visible,
  };
}

function alphaStudy(key: string): StudyDataset {
  const points: AlphaPoint[] = [
    { time: 100, value: 1 },
    { time: 200, value: 2 },
  ];
  return {
    key,
    kind: "alpha_trend",
    period: 8,
    atr_multiple: 1,
    version: "alpha-trend-v1",
    points,
  };
}

function window(): StudyWindow {
  return { first_time: 100, last_time: 200, bars: 2, settled_time: 100 };
}

function chart(): ChartResponse {
  return {
    symbol: "BTCUSDT",
    interval: "1h",
    market: "spot",
    bars: [
      { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
      { time: 200, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20 },
    ],
    pivots: [],
    patterns: [],
    smc: { version: "v", as_of_time: 100, structure: [], dealing_range: null, liquidity: [] },
    trend_speed: null,
    stale: false,
    last_bar_time: 100,
    data_age_seconds: 0,
    warning: null,
  };
}

function response(): StudiesResponse {
  return {
    symbol: "BTCUSDT",
    interval: "1h",
    market: "spot",
    window: window(),
    datasets: [alphaStudy("alpha_trend:8:1.000000")],
  };
}

// 1. key 与服务端格式一致
{
  assertEqual(
    studyKey({ kind: "alpha_trend", period: 8, atrMultiple: 1 }),
    "alpha_trend:8:1.000000",
    "整数 ATR 倍数",
  );
  assertEqual(
    studyKey({ kind: "zigzag", period: 5, atrMultiple: 1.05 }),
    "zigzag:5:1.050000",
    "小数 ATR 倍数",
  );
  assertEqual(
    studyKey({ kind: "trend_channel", period: 8.4, atrMultiple: 2 }),
    "trend_channel:8:2.000000",
    "period 取整",
  );
  assertEqual(
    studyKey({
      kind: "squeeze_momentum",
      bbLength: 20,
      bbMultiple: 1.5,
      kcLength: 20,
      kcMultiple: 1.5,
      useTrueRange: true,
    }),
    "squeeze_momentum:20:1.500000:20:1.500000:1",
    "挤压动量默认 key",
  );
  assertEqual(
    studyKey({
      kind: "squeeze_momentum",
      bbLength: 10,
      bbMultiple: 1.8,
      kcLength: 12,
      kcMultiple: 2.2,
      useTrueRange: false,
    }),
    "squeeze_momentum:10:1.800000:12:2.200000:0",
    "挤压动量参数化 key",
  );
}

// 2. 只有 study 指标生成规格；local/layer 返回 null
{
  const spec = studySpecFor(instance("a", "alpha_trend", { period: 8, atrMultiple: 1 }));
  assertDeepEqual(spec, { kind: "alpha_trend", period: 8, atrMultiple: 1 }, "AlphaTrend 规格");
  assertEqual(studySpecFor(instance("e", "ema", { period: 20 })), null, "EMA 本地计算");
  assertEqual(studySpecFor(instance("s", "smc")), null, "SMC 全局图层");
  assertEqual(
    studySpecFor(instance("v", "volume")),
    null,
    "Volume 本地计算",
  );
  assertDeepEqual(
    studySpecFor(instance("d", "daily_ohlc")),
    { kind: "daily_ohlc", period: 8, atrMultiple: 1 },
    "日线 OHLC 无参数时使用默认 study 规格",
  );
  assertEqual(
    studyKey({ kind: "daily_ohlc", period: 8, atrMultiple: 1 }),
    "daily_ohlc:8:1.000000",
    "日线 OHLC study key",
  );
  assertDeepEqual(
    studySpecFor(
      instance("sq", "squeeze_momentum", {
        bbLength: 10,
        bbMultiple: 1.8,
        kcLength: 12,
        kcMultiple: 2.2,
        useTrueRange: 0,
      }),
    ),
    {
      kind: "squeeze_momentum",
      bbLength: 10,
      bbMultiple: 1.8,
      kcLength: 12,
      kcMultiple: 2.2,
      useTrueRange: false,
    },
    "挤压动量规格映射全部参数",
  );
  assertDeepEqual(
    studySpecFor(instance("sq-default", "squeeze_momentum")),
    {
      kind: "squeeze_momentum",
      bbLength: 20,
      bbMultiple: 1.5,
      kcLength: 20,
      kcMultiple: 1.5,
      useTrueRange: true,
    },
    "挤压动量缺省参数走默认规格",
  );
}

// 3. 规格按 key 去重，隐藏实例仍保留（切换显隐不需要重新请求）
{
  const specs = collectStudySpecs([
    instance("a1", "alpha_trend", { period: 8, atrMultiple: 1 }),
    instance("a2", "alpha_trend", { period: 8, atrMultiple: 1 }, false),
    instance("z", "zigzag", { period: 8, atrMultiple: 1 }),
    instance("c", "trend_channel", { period: 5, atrMultiple: 2 }),
    instance("e", "ema", { period: 20 }),
  ]);
  assertDeepEqual(
    specs,
    [
      { kind: "alpha_trend", period: 8, atrMultiple: 1 },
      { kind: "zigzag", period: 8, atrMultiple: 1 },
      { kind: "trend_channel", period: 5, atrMultiple: 2 },
    ],
    "study specs 去重与顺序",
  );
}

// 4. 请求体原样复用 chart 窗口，且只带 studies 需要的字段
{
  const query: ChartQuery = {
    market: "usdm",
    symbol: "ETHUSDT",
    interval: "4h",
    limit: 800,
    start: 1_700_000_000,
    end: 1_700_003_000,
    patternMinScore: 0.7,
  };
  const request = buildStudiesRequest(query, [
    instance("c", "trend_channel", { period: 8, atrMultiple: 1 }),
  ]);
  assertDeepEqual(
    request,
    {
      market: "usdm",
      symbol: "ETHUSDT",
      interval: "4h",
      limit: 800,
      start: 1_700_000_000,
      end: 1_700_003_000,
      studies: [{ kind: "trend_channel", period: 8, atr_multiple: 1 }],
    },
    "studies 请求体",
  );
  assertEqual(
    "patternMinScore" in (request ?? {}),
    false,
    "不发送图表专用参数",
  );
  assertEqual(buildStudiesRequest(query, [instance("e", "ema")]), null, "无 study 指标不请求");
  const squeezeRequest = buildStudiesRequest(query, [
    instance("sq", "squeeze_momentum", {
      bbLength: 14,
      bbMultiple: 2.5,
      kcLength: 16,
      kcMultiple: 1.2,
      useTrueRange: 0,
    }),
  ]);
  assertDeepEqual(
    squeezeRequest?.studies,
    [
      {
        kind: "squeeze_momentum",
        bb_length: 14,
        bb_multiple: 2.5,
        kc_length: 16,
        kc_multiple: 1.2,
        use_true_range: false,
      },
    ],
    "挤压动量请求体只带自己的参数",
  );
}

// 5. dataset 索引与实例映射
{
  const datasets = indexStudyDatasets([
    alphaStudy("alpha_trend:8:1.000000"),
  ]);
  assertEqual(datasets.size, 1, "索引大小");
  const alpha = instance("a", "alpha_trend", { period: 8, atrMultiple: 1 });
  assertEqual(
    datasetFor(datasets, alpha)?.key,
    "alpha_trend:8:1.000000",
    "实例映射 dataset",
  );
  const missing = instance("a2", "alpha_trend", { period: 5, atrMultiple: 1 });
  assertEqual(datasetFor(datasets, missing), null, "缺 dataset 返回 null");
  assertEqual(datasetFor(datasets, instance("e", "ema")), null, "local 实例不映射");
  const squeezeKey = studyKey({
    kind: "squeeze_momentum",
    bbLength: 20,
    bbMultiple: 1.5,
    kcLength: 20,
    kcMultiple: 1.5,
    useTrueRange: true,
  });
  const squeezeDatasets = indexStudyDatasets([
    {
      key: squeezeKey,
      kind: "squeeze_momentum",
      period: 8,
      atr_multiple: 1,
      version: "squeeze-momentum-v1",
      points: [{ time: 100, momentum: 1.5, state: 1 }],
    },
  ]);
  assertEqual(
    datasetFor(squeezeDatasets, instance("sq", "squeeze_momentum"))?.key,
    squeezeKey,
    "挤压动量实例映射 dataset",
  );
  assertEqual(
    datasetFor(
      squeezeDatasets,
      instance("sq2", "squeeze_momentum", { bbLength: 10 }),
    ),
    null,
    "参数不同映射不到 dataset",
  );
}

// 6. 窗口/身份校验
{
  assertEqual(studiesWindowMatches(window(), chart().bars), true, "窗口一致");
  assertEqual(
    studiesWindowMatches(window(), [
      chart().bars[0]!,
      { time: 300, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20 },
    ]),
    false,
    "末根不一致",
  );
  assertEqual(
    studiesWindowMatches({ ...window(), bars: 3 }, chart().bars),
    false,
    "根数不一致",
  );
  assertEqual(studiesIdentityMatches(response(), chart()), true, "身份一致");
  assertEqual(
    studiesIdentityMatches({ ...response(), symbol: "ETHUSDT" }, chart()),
    false,
    "symbol 不一致",
  );
  assertEqual(
    studiesIdentityMatches({ ...response(), interval: "4h" }, chart()),
    false,
    "interval 不一致",
  );
}

console.log("indicatorStudies: 33 checks passed");
