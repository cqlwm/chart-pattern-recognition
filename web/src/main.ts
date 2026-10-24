import "./style.css";

import { fetchChart } from "./api";
import { ChartView } from "./chart";

const LIMIT = 500;

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

const form = requireElement<HTMLFormElement>("#controls");
const symbolInput = requireElement<HTMLInputElement>("#symbol");
const intervalSelect = requireElement<HTMLSelectElement>("#interval");
const submitButton = requireElement<HTMLButtonElement>("#load");
const chartContainer = requireElement<HTMLDivElement>("#chart");
const legend = requireElement<HTMLDivElement>("#legend");
const status = requireElement<HTMLDivElement>("#status");
const errorBox = requireElement<HTMLDivElement>("#error");

const view = new ChartView(chartContainer, legend);

function setLoading(loading: boolean): void {
  submitButton.disabled = loading;
  submitButton.textContent = loading ? "加载中…" : "加载";
}

function showError(message: string): void {
  errorBox.textContent = message;
  errorBox.hidden = false;
}

async function load(): Promise<void> {
  const symbol = symbolInput.value.trim().toUpperCase();
  symbolInput.value = symbol;
  if (!/^[A-Z0-9]{5,20}$/.test(symbol)) {
    showError("交易对只能包含字母和数字，长度 5-20，例如 BTCUSDT");
    return;
  }

  setLoading(true);
  errorBox.hidden = true;
  try {
    const data = await fetchChart({
      symbol,
      interval: intervalSelect.value,
      limit: LIMIT,
    });
    view.render(data);
    status.textContent =
      `${data.symbol} · ${data.interval} · ` +
      `${data.bars.length} 根 K 线 · ${data.pivots.length} 个折点`;
  } catch (error) {
    status.textContent = "";
    showError(error instanceof Error ? error.message : String(error));
  } finally {
    setLoading(false);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  void load();
});
intervalSelect.addEventListener("change", () => {
  void load();
});

void load();
