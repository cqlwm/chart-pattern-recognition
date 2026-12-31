/** 顶部「指标 / 策略」选择器：搜索、分类和已添加状态。 */

import { INDICATORS, type IndicatorDef } from "./indicators";
import type { StrategyRow } from "./types";

export type PickerKind = "indicator" | "strategy";

const EXIT_MODE_LABELS: Record<StrategyRow["exit_mode"], string> = {
  dynamic: "动态离场",
  static: "静态止盈止损",
  hybrid: "动态 + 静态",
};

export interface AddMenuOptions {
  root: HTMLElement;
  tabIndicator: HTMLButtonElement;
  tabStrategy: HTMLButtonElement;
  search: HTMLInputElement;
  list: HTMLElement;
  empty: HTMLElement;
  close: HTMLButtonElement;
  isActive: (kind: PickerKind, id: string) => boolean;
  onAddIndicator: (indicator: IndicatorDef) => void;
  onAddStrategy: (strategy: StrategyRow) => void;
}

export class AddMenu {
  private readonly options: AddMenuOptions;
  private kind: PickerKind = "indicator";
  private strategies: StrategyRow[] = [];
  private strategyError: string | null = null;

  constructor(options: AddMenuOptions) {
    this.options = options;
    this.options.tabIndicator.addEventListener("click", () => {
      this.kind = "indicator";
      this.options.search.value = "";
      this.render();
    });
    this.options.tabStrategy.addEventListener("click", () => {
      this.kind = "strategy";
      this.options.search.value = "";
      this.render();
    });
    this.options.search.addEventListener("input", () => this.render());
    this.options.close.addEventListener("click", () => this.close());
    this.options.root.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        this.close();
      }
    });
  }

  get isOpen(): boolean {
    return !this.options.root.hidden;
  }

  get currentKind(): PickerKind {
    return this.kind;
  }

  setStrategies(strategies: StrategyRow[]): void {
    this.strategies = strategies;
    this.strategyError = null;
    if (this.isOpen) {
      this.render();
    }
  }

  setStrategyError(message: string): void {
    this.strategyError = message;
    if (this.isOpen) {
      this.render();
    }
  }

  open(kind: PickerKind): void {
    this.kind = kind;
    this.options.search.value = "";
    this.render();
    this.options.root.hidden = false;
    this.options.search.focus();
  }

  close(): void {
    this.options.root.hidden = true;
  }

  private render(): void {
    const indicatorActive = this.kind === "indicator";
    this.options.tabIndicator.classList.toggle("active", indicatorActive);
    this.options.tabStrategy.classList.toggle("active", !indicatorActive);
    this.options.tabIndicator.setAttribute("aria-selected", String(indicatorActive));
    this.options.tabStrategy.setAttribute("aria-selected", String(!indicatorActive));

    const query = this.options.search.value.trim().toLowerCase();
    if (this.kind === "indicator") {
      this.renderIndicators(query);
      return;
    }
    this.renderStrategies(query);
  }

  private renderIndicators(query: string): void {
    const items = INDICATORS.filter((indicator) => matches(indicator, query));
    this.renderItems(
      items.map((indicator) => ({
        key: indicator.id,
        name: indicator.name,
        description: indicator.description,
        active: this.options.isActive("indicator", indicator.id),
        onAdd: () => {
          this.options.onAddIndicator(indicator);
          this.close();
        },
      })),
      "没有匹配的指标",
    );
  }

  private renderStrategies(query: string): void {
    if (this.strategyError !== null) {
      this.renderMessage(this.strategyError);
      return;
    }
    if (this.strategies.length === 0) {
      this.renderMessage("策略列表为空");
      return;
    }
    const items = this.strategies.filter((strategy) => matches(strategy, query));
    this.renderItems(
      items.map((strategy) => ({
        key: strategy.id,
        name: strategy.name,
        description: `${EXIT_MODE_LABELS[strategy.exit_mode]} · ${strategy.description}`,
        active: this.options.isActive("strategy", strategy.id),
        onAdd: () => {
          this.options.onAddStrategy(strategy);
          this.close();
        },
      })),
      "没有匹配的策略",
    );
  }

  private renderItems(
    items: Array<{
      key: string;
      name: string;
      description: string;
      active: boolean;
      onAdd: () => void;
    }>,
    emptyText: string,
  ): void {
    if (items.length === 0) {
      this.renderMessage(emptyText);
      return;
    }
    this.options.empty.hidden = true;
    const nodes = items.map((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "picker-item";
      button.disabled = item.active;

      const text = document.createElement("span");
      text.className = "picker-item-text";
      const name = document.createElement("span");
      name.className = "picker-item-name";
      name.textContent = item.name;
      const description = document.createElement("span");
      description.className = "picker-item-desc";
      description.textContent = item.description;
      text.append(name, description);

      const action = document.createElement("span");
      action.className = item.active ? "picker-item-add added" : "picker-item-add";
      action.textContent = item.active ? "已添加" : "+";

      button.append(text, action);
      button.addEventListener("click", item.onAdd);
      return button;
    });
    this.options.list.replaceChildren(...nodes);
  }

  private renderMessage(message: string): void {
    this.options.list.replaceChildren();
    this.options.empty.hidden = false;
    this.options.empty.textContent = message;
  }
}

function matches(
  item: { name: string; description: string; id: string },
  query: string,
): boolean {
  if (query === "") {
    return true;
  }
  return (
    item.name.toLowerCase().includes(query) ||
    item.description.toLowerCase().includes(query) ||
    item.id.toLowerCase().includes(query)
  );
}
