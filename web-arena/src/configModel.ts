/** 配置页纯逻辑：单位换算、表单校验、模型筛选与标识校验。 */

import type { EngineConfig, LLMModel, LLMProvider } from "./types.ts";

export const FIXED_TICK_SECONDS = 60;

export interface EngineFormValues {
  symbols: string;
  initial_balance: string;
  taker_fee_pct: string;
  maker_fee_pct: string;
  slippage_pct: string;
  max_leverage: string;
  maintenance_margin_rate_pct: string;
  funding_interval_hours: string;
  default_funding_rate_pct: string;
  wage_per_hour: string;
  history_bars: string;
  max_equity_points: string;
  min_work_seconds_min: string;
  max_work_seconds_hours: string;
}

const _SYMBOL_PATTERN = /^[A-Z0-9]{5,20}$/;
const _PROVIDER_ID_PATTERN = /^[a-z0-9][a-z0-9_-]{0,31}$/;
const _MODEL_ID_PATTERN = /^[a-z0-9][a-z0-9_.-]{0,63}$/;
const _API_KEY_ENV_PATTERN = /^[A-Z_][A-Z0-9_]{0,63}$/;

export function cleanNumber(value: number): string {
  if (!Number.isFinite(value)) {
    return "";
  }
  const rounded = Number(value.toPrecision(12));
  return String(rounded);
}

export function formatOptionalNumber(value: number | null): string {
  return value === null ? "" : cleanNumber(value);
}

export function isValidProviderId(value: string): boolean {
  return _PROVIDER_ID_PATTERN.test(value);
}

export function isValidModelId(value: string): boolean {
  return _MODEL_ID_PATTERN.test(value);
}

export function isValidApiKeyEnv(value: string): boolean {
  return _API_KEY_ENV_PATTERN.test(value);
}

export function isValidBaseUrl(value: string): boolean {
  if (/\s/.test(value)) {
    return false;
  }
  try {
    const url = new URL(value);
    return (
      (url.protocol === "http:" || url.protocol === "https:") &&
      url.hostname.length > 0
    );
  } catch {
    return false;
  }
}

export function symbolsToText(symbols: readonly string[]): string {
  return symbols.join(", ");
}

export function symbolsFromText(text: string): string[] {
  const seen = new Set<string>();
  const symbols: string[] = [];
  for (const raw of text.split(/[\s,，]+/)) {
    const symbol = raw.trim().toUpperCase();
    if (symbol.length === 0 || seen.has(symbol)) {
      continue;
    }
    seen.add(symbol);
    symbols.push(symbol);
  }
  return symbols;
}

export function modelsForProvider(
  providers: readonly LLMProvider[],
  providerId: string,
): LLMModel[] {
  const provider = providers.find((item) => item.id === providerId);
  if (provider === undefined) {
    return [];
  }
  return [...provider.models].sort(
    (left, right) =>
      left.sort_order - right.sort_order || left.id.localeCompare(right.id),
  );
}

function parseFiniteNumber(text: string, label: string): number {
  const trimmed = text.trim();
  if (trimmed.length === 0) {
    throw new Error(`${label}不能为空`);
  }
  const value = Number(trimmed);
  if (!Number.isFinite(value)) {
    throw new Error(`${label}必须是数字`);
  }
  return value;
}

export function parsePositiveNumber(text: string, label: string): number {
  const value = parseFiniteNumber(text, label);
  if (value <= 0) {
    throw new Error(`${label}必须大于 0`);
  }
  return value;
}

export function parseNonNegativeNumber(text: string, label: string): number {
  const value = parseFiniteNumber(text, label);
  if (value < 0) {
    throw new Error(`${label}不能为负数`);
  }
  return value;
}

export function parseNumberInRange(
  text: string,
  label: string,
  min: number,
  max: number,
): number {
  const value = parseFiniteNumber(text, label);
  if (value < min || value > max) {
    throw new Error(`${label}必须在 ${min} 到 ${max} 之间`);
  }
  return value;
}

export function parseIntegerInRange(
  text: string,
  label: string,
  min: number,
  max: number,
): number {
  const value = parseFiniteNumber(text, label);
  if (!Number.isInteger(value)) {
    throw new Error(`${label}必须是整数`);
  }
  if (value < min || value > max) {
    throw new Error(`${label}必须在 ${min} 到 ${max} 之间`);
  }
  return value;
}

export function parseOptionalTemperature(text: string): number | null {
  const trimmed = text.trim();
  if (trimmed.length === 0) {
    return null;
  }
  const value = Number(trimmed);
  if (!Number.isFinite(value)) {
    throw new Error("温度必须是数字");
  }
  if (value < 0 || value > 2) {
    throw new Error("温度必须在 0 到 2 之间");
  }
  return value;
}

export function engineFormFromConfig(config: EngineConfig): EngineFormValues {
  return {
    symbols: symbolsToText(config.symbols),
    initial_balance: cleanNumber(config.initial_balance),
    taker_fee_pct: cleanNumber(config.taker_fee * 100),
    maker_fee_pct: cleanNumber(config.maker_fee * 100),
    slippage_pct: cleanNumber(config.slippage * 100),
    max_leverage: cleanNumber(config.max_leverage),
    maintenance_margin_rate_pct: cleanNumber(config.maintenance_margin_rate * 100),
    funding_interval_hours: cleanNumber(config.funding_interval_seconds / 3600),
    default_funding_rate_pct: cleanNumber(config.default_funding_rate * 100),
    wage_per_hour: cleanNumber(config.wage_per_hour),
    history_bars: String(config.history_bars),
    max_equity_points: String(config.max_equity_points),
    min_work_seconds_min: cleanNumber(config.min_work_seconds / 60),
    max_work_seconds_hours: cleanNumber(config.max_work_seconds / 3600),
  };
}

export function engineInputFromForm(form: EngineFormValues): EngineConfig {
  const symbols = symbolsFromText(form.symbols);
  if (symbols.length === 0) {
    throw new Error("交易标的不能为空");
  }
  for (const symbol of symbols) {
    if (!_SYMBOL_PATTERN.test(symbol)) {
      throw new Error(`交易标的格式非法：${symbol}`);
    }
  }
  const initialBalance = parsePositiveNumber(form.initial_balance, "初始资金");
  const takerPct = parseNonNegativeNumber(form.taker_fee_pct, "Taker 费率");
  const makerPct = parseNonNegativeNumber(form.maker_fee_pct, "Maker 费率");
  const slippagePct = parseNonNegativeNumber(form.slippage_pct, "滑点");
  if (takerPct >= 100) {
    throw new Error("Taker 费率必须小于 100%");
  }
  if (makerPct >= 100) {
    throw new Error("Maker 费率必须小于 100%");
  }
  if (slippagePct >= 100) {
    throw new Error("滑点必须小于 100%");
  }
  const maxLeverage = parsePositiveNumber(form.max_leverage, "最大杠杆");
  if (maxLeverage < 1) {
    throw new Error("最大杠杆必须 >= 1");
  }
  if (maxLeverage > 125) {
    throw new Error("最大杠杆不能超过 125");
  }
  const maintenancePct = parseNonNegativeNumber(
    form.maintenance_margin_rate_pct,
    "维持保证金率",
  );
  if (maintenancePct >= 100) {
    throw new Error("维持保证金率必须小于 100%");
  }
  const fundingHours = parsePositiveNumber(
    form.funding_interval_hours,
    "资金费结算间隔",
  );
  const fundingSeconds = Math.round(fundingHours * 3600);
  if (fundingSeconds <= 0) {
    throw new Error("资金费结算间隔过小");
  }
  const fundingRatePct = parseFiniteNumber(
    form.default_funding_rate_pct,
    "默认资金费率",
  );
  if (fundingRatePct <= -100 || fundingRatePct >= 100) {
    throw new Error("默认资金费率必须在 -100% 到 100% 之间（不含端点）");
  }
  const wagePerHour = parseNonNegativeNumber(form.wage_per_hour, "打工时薪");
  const historyBars = parseIntegerInRange(
    form.history_bars,
    "历史 K 线根数",
    1,
    10_080,
  );
  const maxEquityPoints = parseIntegerInRange(
    form.max_equity_points,
    "净值曲线保留点数",
    1,
    100_000,
  );
  const minWorkMinutes = parsePositiveNumber(
    form.min_work_seconds_min,
    "最短打工时长",
  );
  const minWorkSeconds = Math.round(minWorkMinutes * 60);
  if (minWorkSeconds < 60) {
    throw new Error("最短打工时长不能小于 1 分钟");
  }
  const maxWorkHours = parsePositiveNumber(
    form.max_work_seconds_hours,
    "最长打工时长",
  );
  const maxWorkSeconds = Math.round(maxWorkHours * 3600);
  if (maxWorkSeconds > 86_400) {
    throw new Error("最长打工时长不能超过 24 小时");
  }
  if (maxWorkSeconds < minWorkSeconds) {
    throw new Error("最长打工时长不能小于最短打工时长");
  }
  return {
    symbols,
    initial_balance: initialBalance,
    taker_fee: takerPct / 100,
    maker_fee: makerPct / 100,
    slippage: slippagePct / 100,
    max_leverage: maxLeverage,
    maintenance_margin_rate: maintenancePct / 100,
    funding_interval_seconds: fundingSeconds,
    default_funding_rate: fundingRatePct / 100,
    wage_per_hour: wagePerHour,
    tick_seconds: FIXED_TICK_SECONDS,
    history_bars: historyBars,
    max_equity_points: maxEquityPoints,
    min_work_seconds: minWorkSeconds,
    max_work_seconds: maxWorkSeconds,
  };
}
