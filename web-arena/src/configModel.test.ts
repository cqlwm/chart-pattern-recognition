/** 配置页纯逻辑测试：单位换算、校验、模型筛选与标识校验。 */

import {
  FIXED_TICK_SECONDS,
  cleanNumber,
  engineFormFromConfig,
  engineInputFromForm,
  formatOptionalNumber,
  isValidApiKeyEnv,
  isValidBaseUrl,
  isValidModelId,
  isValidProviderId,
  modelsForProvider,
  parseIntegerInRange,
  parseNumberInRange,
  parseOptionalTemperature,
  symbolsFromText,
  symbolsToText,
} from "./configModel.ts";
import type { EngineConfig, LLMProvider } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`configModel: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function assertClose(actual: number, expected: number, message: string): void {
  assert(
    Math.abs(actual - expected) < 1e-9,
    `${message}；期望 ${expected}，实际 ${actual}`,
  );
}

function assertThrows(action: () => void, message: string): void {
  let thrown = false;
  try {
    action();
  } catch {
    thrown = true;
  }
  assert(thrown, `${message} 应该抛出错误`);
}

const defaultConfig: EngineConfig = {
  symbols: ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", "BNBUSDT"],
  initial_balance: 10_000,
  taker_fee: 0.0005,
  maker_fee: 0.0002,
  slippage: 0.0002,
  max_leverage: 5,
  maintenance_margin_rate: 0.005,
  funding_interval_seconds: 28_800,
  default_funding_rate: 0.0001,
  wage_per_hour: 200,
  tick_seconds: 60,
  history_bars: 1_440,
  max_equity_points: 2_880,
  min_work_seconds: 60,
  max_work_seconds: 86_400,
};

assertEqual(cleanNumber(0.0005 * 100), "0.05", "百分比换算无浮点噪音");
assertEqual(cleanNumber(0.005 * 100), "0.5", "维持保证金率换算");
assertEqual(formatOptionalNumber(null), "", "空温度显示为空");
assertEqual(formatOptionalNumber(0.3), "0.3", "温度显示");

assertEqual(symbolsToText(["BTCUSDT", "ETHUSDT"]), "BTCUSDT, ETHUSDT", "标拼接");
assertEqual(
  symbolsFromText(" btcusdt, ethusdt，BTCUSDT\nsolusdt ").join(","),
  "BTCUSDT,ETHUSDT,SOLUSDT",
  "标的解析去重并大写",
);
assertEqual(symbolsFromText(" , ").length, 0, "空标的文本");

assert(isValidProviderId("openai"), "合法提供商 ID");
assert(isValidProviderId("my-provider_2"), "合法提供商 ID 含符号");
assert(!isValidProviderId("Bad ID"), "非法提供商 ID");
assert(isValidModelId("gpt-4o-mini"), "合法模型 ID");
assert(isValidModelId("deepseek-chat.v2"), "合法模型 ID 含点");
assert(!isValidModelId("Bad Model"), "非法模型 ID");
assert(isValidApiKeyEnv("OPENAI_API_KEY"), "合法环境变量名");
assert(!isValidApiKeyEnv("bad-env"), "非法环境变量名");
assert(isValidBaseUrl("https://api.openai.com/v1"), "合法 https 地址");
assert(isValidBaseUrl("http://127.0.0.1:8000/v1"), "合法 http 地址");
assert(!isValidBaseUrl("ftp://example.test/v1"), "非法协议");
assert(!isValidBaseUrl("https://"), "缺少主机名");

assertEqual(parseNumberInRange("0.2", "温度", 0, 2), 0.2, "范围内数字");
assertEqual(parseIntegerInRange("6", "步数", 1, 20), 6, "范围内整数");
assertEqual(parseOptionalTemperature(""), null, "空温度");
assertEqual(parseOptionalTemperature(" 0.7 "), 0.7, "温度解析");
assertThrows(() => parseOptionalTemperature("3"), "温度超上限");
assertThrows(() => parseOptionalTemperature("abc"), "温度非数字");
assertThrows(() => parseIntegerInRange("1.5", "步数", 1, 20), "整数校验");
assertThrows(() => parseNumberInRange("3", "温度", 0, 2), "范围校验");

const providers: LLMProvider[] = [
  {
    id: "openai",
    name: "OpenAI",
    base_url: "https://api.openai.com/v1",
    api_key_env: "OPENAI_API_KEY",
    api_key_available: true,
    enabled: true,
    temperature: 0.2,
    timeout_seconds: 60,
    updated_at: 1,
    models: [
      {
        provider_id: "openai",
        id: "gpt-4o",
        model_name: "gpt-4o",
        display_name: "GPT-4o",
        enabled: true,
        temperature: null,
        sort_order: 2,
        updated_at: 1,
      },
      {
        provider_id: "openai",
        id: "gpt-4o-mini",
        model_name: "gpt-4o-mini",
        display_name: "GPT-4o mini",
        enabled: true,
        temperature: null,
        sort_order: 1,
        updated_at: 1,
      },
    ],
  },
];
assertEqual(
  modelsForProvider(providers, "openai").map((model) => model.id).join(","),
  "gpt-4o-mini,gpt-4o",
  "模型按排序值排序",
);
assertEqual(modelsForProvider(providers, "missing").length, 0, "未知提供商无模型");

const form = engineFormFromConfig(defaultConfig);
assertEqual(form.symbols, "BTCUSDT, ETHUSDT, SOLUSDT, DOGEUSDT, BNBUSDT", "标表单");
assertEqual(form.taker_fee_pct, "0.05", "taker 费率百分比");
assertEqual(form.maker_fee_pct, "0.02", "maker 费率百分比");
assertEqual(form.slippage_pct, "0.02", "滑点百分比");
assertEqual(form.maintenance_margin_rate_pct, "0.5", "维持保证金率百分比");
assertEqual(form.funding_interval_hours, "8", "资金费间隔小时");
assertEqual(form.default_funding_rate_pct, "0.01", "资金费率百分比");
assertEqual(form.min_work_seconds_min, "1", "最短打工分钟");
assertEqual(form.max_work_seconds_hours, "24", "最长打工小时");
assertEqual(form.history_bars, "1440", "历史根数");
assertEqual(form.max_equity_points, "2880", "曲线点数");

const roundtrip = engineInputFromForm(form);
assertEqual(roundtrip.symbols.join(","), defaultConfig.symbols.join(","), "标的往返");
assertClose(roundtrip.initial_balance, defaultConfig.initial_balance, "初始资金往返");
assertClose(roundtrip.taker_fee, defaultConfig.taker_fee, "taker 往返");
assertClose(roundtrip.maker_fee, defaultConfig.maker_fee, "maker 往返");
assertClose(roundtrip.slippage, defaultConfig.slippage, "滑点往返");
assertClose(roundtrip.max_leverage, defaultConfig.max_leverage, "杠杆往返");
assertClose(
  roundtrip.maintenance_margin_rate,
  defaultConfig.maintenance_margin_rate,
  "维持保证金率往返",
);
assertEqual(
  roundtrip.funding_interval_seconds,
  defaultConfig.funding_interval_seconds,
  "资金费间隔往返",
);
assertClose(
  roundtrip.default_funding_rate,
  defaultConfig.default_funding_rate,
  "资金费率往返",
);
assertClose(roundtrip.wage_per_hour, defaultConfig.wage_per_hour, "时薪往返");
assertEqual(roundtrip.tick_seconds, FIXED_TICK_SECONDS, "tick 固定 60 秒");
assertEqual(roundtrip.history_bars, defaultConfig.history_bars, "历史根数往返");
assertEqual(
  roundtrip.max_equity_points,
  defaultConfig.max_equity_points,
  "曲线点数往返",
);
assertEqual(roundtrip.min_work_seconds, defaultConfig.min_work_seconds, "最短打工往返");
assertEqual(roundtrip.max_work_seconds, defaultConfig.max_work_seconds, "最长打工往返");

assertThrows(
  () => engineInputFromForm({ ...form, symbols: " " }),
  "空标的",
);
assertThrows(
  () => engineInputFromForm({ ...form, symbols: "btc-usdt" }),
  "非法标的",
);
assertThrows(
  () => engineInputFromForm({ ...form, taker_fee_pct: "-0.1" }),
  "负费率",
);
assertThrows(
  () => engineInputFromForm({ ...form, maker_fee_pct: "100" }),
  "费率上限",
);
assertThrows(
  () => engineInputFromForm({ ...form, min_work_seconds_min: "120", max_work_seconds_hours: "1" }),
  "最短打工超过最长",
);
assertThrows(
  () => engineInputFromForm({ ...form, max_work_seconds_hours: "25" }),
  "最长打工超过 24 小时",
);
assertThrows(
  () => engineInputFromForm({ ...form, history_bars: "1.5" }),
  "历史根数非整数",
);
assertThrows(
  () => engineInputFromForm({ ...form, max_leverage: "0.5" }),
  "杠杆小于 1",
);

const negativeFunding = engineInputFromForm({
  ...form,
  default_funding_rate_pct: "-0.02",
});
assertClose(negativeFunding.default_funding_rate, -0.0002, "负资金费率");

console.log("configModel.test.ts 通过");
