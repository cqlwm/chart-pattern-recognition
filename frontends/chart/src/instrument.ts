/**
 * Binance 行情身份：与 Python `instruments.py` 同表的别名解析与展示。
 *
 * 浏览器只负责把用户输入解析成 `{market, symbol}`，请求后端时一律发送官方
 * symbol + market；`.P` 不会进入 API 契约。
 */

import type { Market } from "./types";

export interface Instrument {
  market: Market;
  symbol: string;
}

export interface ResolvedInstrument extends Instrument {
  alias: string;
}

export type ParseAliasResult =
  | { ok: true; value: ResolvedInstrument }
  | { ok: false; message: string };

const SYMBOL_PATTERN = /^[A-Z0-9]{5,20}$/;
const COINM_BASE_PATTERN = /^[A-Z0-9]{2,20}USD$/;
const COINM_SYMBOL_PATTERN = /^[A-Z0-9]{2,20}USD_(?:PERP|\d{6})$/;

const MARKET_LABELS: Record<Market, string> = {
  spot: "现货",
  usdm: "U 本位永续",
  coinm: "币本位永续",
};

export function marketLabel(market: Market): string {
  return MARKET_LABELS[market];
}

export function isSupportedMarket(market: Market): market is "spot" | "usdm" {
  return market === "spot" || market === "usdm";
}

export function sameInstrument(a: Instrument, b: Instrument): boolean {
  return a.market === b.market && a.symbol === b.symbol;
}

/** 缓存恢复用：只校验官方 symbol 形态，不接受 `.P` 等展示别名。 */
export function isValidSymbol(value: string): boolean {
  return SYMBOL_PATTERN.test(value);
}

export function instrumentKey(instrument: Instrument): string {
  return `binance:${instrument.market}:${instrument.symbol}`;
}

/** 给用户看的 TradingView 风格别名。 */
export function displayAlias(instrument: Instrument): string {
  if (instrument.market === "spot") {
    return instrument.symbol;
  }
  if (instrument.market === "usdm") {
    return `${instrument.symbol}.P`;
  }
  if (instrument.symbol.endsWith("_PERP")) {
    return `${instrument.symbol.slice(0, -"_PERP".length)}.P`;
  }
  return instrument.symbol;
}

/**
 * 把用户输入解析为受支持的 Instrument。
 *
 * - `BTCUSDT` → 现货
 * - `BTCUSDT.P` → U 本位永续
 * - `BTCUSD.P` / `BTCUSD_PERP` → 币本位，明确提示暂不支持
 * - `BTCUSDT_261225` → 交割合约，明确提示暂不支持
 */
export function parseAlias(text: string): ParseAliasResult {
  const normalized = text.trim().toUpperCase();
  if (normalized === "") {
    return { ok: false, message: "交易对不能为空" };
  }

  if (normalized.endsWith(".P")) {
    const base = normalized.slice(0, -2);
    if (COINM_BASE_PATTERN.test(base)) {
      return parseCoinm(`${base}_PERP`);
    }
    return parseUsdm(base);
  }

  if (normalized.endsWith("_PERP")) {
    const base = normalized.slice(0, -"_PERP".length);
    if (COINM_BASE_PATTERN.test(base)) {
      return parseCoinm(normalized);
    }
  }

  if (normalized.includes("_")) {
    return {
      ok: false,
      message: `本版本仅支持现货与 U 本位永续，暂不支持交割合约：${normalized}`,
    };
  }

  if (!SYMBOL_PATTERN.test(normalized)) {
    return {
      ok: false,
      message: `非法的 Binance symbol：${normalized}；只能包含大写字母和数字，长度 5-20`,
    };
  }
  return {
    ok: true,
    value: { market: "spot", symbol: normalized, alias: normalized },
  };
}

function parseUsdm(symbol: string): ParseAliasResult {
  if (symbol.includes("_")) {
    return {
      ok: false,
      message: `本版本仅支持 U 本位永续，暂不支持交割合约：${symbol}`,
    };
  }
  if (!SYMBOL_PATTERN.test(symbol)) {
    return {
      ok: false,
      message: `非法的 Binance symbol：${symbol}；只能包含大写字母和数字，长度 5-20`,
    };
  }
  return {
    ok: true,
    value: { market: "usdm", symbol, alias: `${symbol}.P` },
  };
}

function parseCoinm(symbol: string): ParseAliasResult {
  if (!COINM_SYMBOL_PATTERN.test(symbol)) {
    return {
      ok: false,
      message: `非法的币本位 symbol：${symbol}；应为 BTCUSD_PERP 或 BTCUSD_261225`,
    };
  }
  return { ok: false, message: "币本位合约暂不支持，请使用 spot 或 usdm" };
}
