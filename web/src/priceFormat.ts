/** 价格精度：从 K 线 OHLC 推断小数位，供价格轴、读数与复制共用。 */

export interface OhlcPrices {
  open: number;
  high: number;
  low: number;
  close: number;
}

/** lightweight-charts 的 priceFormat.precision 上限为 8。 */
const MAX_PRECISION = 8;
/** 精度是交易品种的属性，只看最近一段 K 线，无需扫描整个加载窗口。 */
const SAMPLE_SIZE = 200;

const formatters = new Map<number, Intl.NumberFormat>();

/**
 * 最近 K 线 OHLC 中出现过的最大小数位。
 *
 * 单根 K 线的价格可能恰好以 0 结尾（如 0.12900 显示为 0.129），
 * 因此取一段窗口的最大值而不是只看最后一根；无有效数据时返回 null。
 */
export function inferPricePrecision(
  bars: readonly OhlcPrices[],
): number | null {
  let precision: number | null = null;
  const start = Math.max(0, bars.length - SAMPLE_SIZE);
  for (let index = start; index < bars.length; index += 1) {
    const bar = bars[index];
    if (bar === undefined) {
      continue;
    }
    for (const value of [bar.open, bar.high, bar.low, bar.close]) {
      const places = decimalPlaces(value);
      if (places !== null) {
        precision = Math.max(precision ?? 0, places);
      }
    }
  }
  return precision;
}

/** 按精度格式化价格（带千分位），与价格轴刻度的小数位一致。 */
export function formatPrice(value: number, precision: number): string {
  const digits = Math.min(MAX_PRECISION, Math.max(0, Math.round(precision)));
  let formatter = formatters.get(digits);
  if (formatter === undefined) {
    formatter = new Intl.NumberFormat("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
    formatters.set(digits, formatter);
  }
  return formatter.format(value);
}

function decimalPlaces(value: number): number | null {
  if (!Number.isFinite(value)) {
    return null;
  }
  const fixed = Math.abs(value).toFixed(MAX_PRECISION);
  const dot = fixed.indexOf(".");
  if (dot < 0) {
    return 0;
  }
  return fixed.slice(dot + 1).replace(/0+$/, "").length;
}
