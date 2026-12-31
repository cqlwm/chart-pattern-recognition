import type {
  IChartApi,
  ISeriesApi,
  MouseEventParams,
  Time,
} from "lightweight-charts";

export interface PriceAxisCrosshairTipOptions {
  chart: IChartApi;
  candles: ISeriesApi<"Candlestick">;
  container: HTMLElement;
}

/**
 * 价格轴十字光标提示：跟随鼠标纵向位置，显示鼠标所在行的价格，
 * 以及相对最新收盘价的涨跌百分比。
 *
 * lightweight-charts 的水平光标标签只能显示价格，无法追加百分比，
 * 因此由其接管价格轴的水平标签（图表侧已关闭默认的水平标签）。
 */
export class PriceAxisCrosshairTip {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly root: HTMLDivElement;
  private readonly priceText: HTMLDivElement;
  private readonly pctText: HTMLDivElement;

  constructor(options: PriceAxisCrosshairTipOptions) {
    this.chart = options.chart;
    this.candles = options.candles;

    this.root = document.createElement("div");
    this.root.className = "price-axis-tip";
    this.root.hidden = true;
    this.priceText = document.createElement("div");
    this.priceText.className = "price-axis-tip-price";
    this.pctText = document.createElement("div");
    this.pctText.className = "price-axis-tip-pct";
    this.root.append(this.priceText, this.pctText);
    options.container.append(this.root);
    this.syncWidth();
  }

  /** 价格轴宽度会随价格位数变化，提示条保持与轴同宽。 */
  syncWidth(): void {
    const width = this.chart.priceScale("right").width();
    this.root.style.width = `${Math.round(width)}px`;
  }

  /** 每次光标移动时刷新；移出图表或落在副图时隐藏。 */
  update(params: MouseEventParams<Time>, latestPrice: number | null): void {
    const point = params.point;
    if (point === undefined || params.paneIndex !== 0 || latestPrice === null) {
      this.root.hidden = true;
      return;
    }
    const price = this.candles.coordinateToPrice(point.y);
    if (price === null) {
      this.root.hidden = true;
      return;
    }

    // 与价格轴刻度共用同一格式化器，避免提示价与轴标签小数位不一致。
    this.priceText.textContent = this.candles.priceFormatter().format(price);
    this.pctText.textContent = formatPct(price, latestPrice);
    this.root.hidden = false;
    this.position(point.y);
  }

  private position(y: number): void {
    const paneHeight = this.chart.panes()[0]?.getHeight() ?? 0;
    const half = this.root.offsetHeight / 2;
    const top =
      paneHeight > 0
        ? Math.min(Math.max(y, half), Math.max(half, paneHeight - half))
        : y;
    this.root.style.top = `${top}px`;
  }
}

function formatPct(price: number, latestPrice: number): string {
  if (latestPrice <= 0) {
    return "—";
  }
  const raw = (price / latestPrice - 1) * 100;
  // 避免 -0.00%：小于半分位的涨跌按 0 处理。
  const pct = Math.abs(raw) < 0.005 ? 0 : raw;
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(2)}%`;
}
