import type {
  IChartApiBase,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  Logical,
  SeriesAttachedParameter,
  Time,
} from "lightweight-charts";
import type { CanvasRenderingTarget2D } from "fancy-canvas";

const RISK_FILL = "rgba(239, 83, 80, 0.16)";
const RISK_BORDER = "rgba(239, 83, 80, 0.65)";
const REWARD_FILL = "rgba(38, 166, 154, 0.16)";
const REWARD_BORDER = "rgba(38, 166, 154, 0.65)";
const ENTRY_LINE = "rgba(88, 166, 255, 0.95)";

export interface SignalBox {
  startIndex: number;
  endIndex: number;
  entry: number;
  stop: number;
  target: number;
}

/** 类似 TradingView 的多头/空头仓位工具：从信号 K 线延伸到出场 K 线。 */
class SignalBoxPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<"Candlestick"> | null = null;
  private requestUpdate: (() => void) | null = null;
  private box: SignalBox | null = null;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.renderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        this.paint(target);
      },
    };
    this.views = [
      {
        zOrder: () => "bottom",
        renderer: () => this.renderer,
      },
    ];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart;
    this.series = param.series as ISeriesApi<"Candlestick">;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.series = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setBox(box: SignalBox | null): void {
    this.box = box;
    this.requestUpdate?.();
  }

  clear(): void {
    this.box = null;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    const series = this.series;
    const box = this.box;
    if (chart === null || series === null || box === null) {
      return;
    }
    const timeScale = chart.timeScale();
    const left = timeScale.logicalToCoordinate(box.startIndex as Logical);
    const right = timeScale.logicalToCoordinate(box.endIndex as Logical);
    const entryY = series.priceToCoordinate(box.entry);
    const stopY = series.priceToCoordinate(box.stop);
    const targetY = series.priceToCoordinate(box.target);
    if (
      left === null ||
      right === null ||
      entryY === null ||
      stopY === null ||
      targetY === null
    ) {
      return;
    }
    const width = Math.max(1, right - left);

    target.useMediaCoordinateSpace(({ context }) => {
      const risk = {
        top: Math.min(entryY, stopY),
        height: Math.abs(stopY - entryY),
      };
      const reward = {
        top: Math.min(entryY, targetY),
        height: Math.abs(targetY - entryY),
      };

      context.fillStyle = REWARD_FILL;
      context.fillRect(left, reward.top, width, reward.height);
      context.strokeStyle = REWARD_BORDER;
      context.lineWidth = 1;
      context.strokeRect(left, reward.top, width, reward.height);

      context.fillStyle = RISK_FILL;
      context.fillRect(left, risk.top, width, risk.height);
      context.strokeStyle = RISK_BORDER;
      context.strokeRect(left, risk.top, width, risk.height);

      context.strokeStyle = ENTRY_LINE;
      context.setLineDash([4, 3]);
      context.beginPath();
      context.moveTo(left, entryY);
      context.lineTo(left + width, entryY);
      context.stroke();
      context.setLineDash([]);
    });
  }
}

export class SignalBoxLayer {
  private readonly primitive = new SignalBoxPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  show(box: SignalBox): void {
    this.primitive.setBox(box);
  }

  clear(): void {
    this.primitive.clear();
  }
}
