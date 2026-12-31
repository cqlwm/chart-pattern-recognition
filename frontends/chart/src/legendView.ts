/** 图例视图：指标与策略共用的行渲染、操作按钮和实时读数宿主。 */

import type { ChartPane } from "./chartWorkspace.ts";
import type { IndicatorReadoutValue } from "./indicatorReadouts.ts";

const ICONS = {
  eye: '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M2.5 9s2.4-4.2 6.5-4.2S15.5 9 15.5 9s-2.4 4.2-6.5 4.2S2.5 9 2.5 9Z"/><circle cx="9" cy="9" r="2.1"/></svg>',
  eyeOff:
    '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M2.5 9s2.4-4.2 6.5-4.2S15.5 9 15.5 9s-2.4 4.2-6.5 4.2S2.5 9 2.5 9Z"/><circle cx="9" cy="9" r="2.1"/><path d="m3 15 12-12" class="strike"/></svg>',
  gear: '<svg viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="2.5"/><path d="M9 2.6v1.6M9 13.8v1.6M2.6 9h1.6M13.8 9h1.6M4.5 4.5l1.1 1.1M12.4 12.4l1.1 1.1M13.5 4.5l-1.1 1.1M5.6 12.4l-1.1 1.1"/></svg>',
  trash:
    '<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M3.5 5h11M7 5V3.6h4V5M5 5l.6 9.4h6.8L13 5"/><path d="M7.5 7.5v4.5M10.5 7.5v4.5"/></svg>',
} as const;

type IconName = keyof typeof ICONS;

export interface LegendDocument {
  createElement(tag: string): HTMLElement;
}

export interface LegendViewHost {
  activePane(): ChartPane;
  visiblePanes(): readonly ChartPane[];
}

export interface LegendRowModel {
  key: string;
  /** 设置后该行包含实时读数宿主，供 applyReadouts 按 key 写入。 */
  valueHostKey?: string;
  color: string;
  name: string;
  meta: string;
  visible: boolean;
  active: boolean;
  warning?: boolean;
  onMain: () => void;
  onToggle: () => void;
  onSettings: () => void;
  onRemove: () => void;
}

export class LegendView {
  private readonly host: LegendViewHost;
  private readonly doc: LegendDocument;
  private readonly valueHosts = new Map<string, HTMLElement>();

  constructor(host: LegendViewHost, doc: LegendDocument) {
    this.host = host;
    this.doc = doc;
  }

  /** 全量渲染活动面板图例；行模型由指标/策略控制器各自提供。 */
  render(rows: readonly LegendRowModel[]): void {
    const active = this.host.activePane();
    this.valueHosts.clear();
    const elements: HTMLElement[] = [];
    for (const model of rows) {
      const { row, valueHost } = this.buildRow(model);
      if (model.valueHostKey !== undefined) {
        this.valueHosts.set(model.valueHostKey, valueHost);
      }
      elements.push(row);
    }

    if (elements.length === 0) {
      const empty = this.doc.createElement("div");
      empty.className = "legend-empty";
      empty.textContent = "从右上角添加指标或策略";
      active.legendEl.replaceChildren(empty);
      active.view.refreshReadouts();
    } else {
      active.legendEl.replaceChildren(...elements);
      active.view.refreshReadouts();
    }

    for (const pane of this.host.visiblePanes()) {
      if (pane.id !== active.id) {
        pane.legendEl.replaceChildren();
      }
    }
  }

  /** 把 ChartView 推送的实时读数写回各指标实例对应的图例行。 */
  applyReadouts(
    values: ReadonlyMap<string, readonly IndicatorReadoutValue[]>,
  ): void {
    for (const [instanceId, host] of this.valueHosts) {
      const entries = values.get(instanceId) ?? [];
      if (entries.length === 0) {
        host.textContent = "";
        host.hidden = true;
        continue;
      }
      host.textContent = entries
        .map((entry) =>
          entry.label === "" ? entry.text : `${entry.label} ${entry.text}`,
        )
        .join(" · ");
      host.hidden = false;
    }
  }

  private buildRow(config: LegendRowModel): {
    row: HTMLElement;
    valueHost: HTMLElement;
  } {
    const row = this.doc.createElement("div");
    row.className = "legend-row";
    if (!config.visible) {
      row.classList.add("is-hidden");
    }
    if (config.active) {
      row.classList.add("is-active");
    }
    if (config.warning === true) {
      row.classList.add("has-warning");
    }

    const main = this.doc.createElement("button") as HTMLButtonElement;
    main.type = "button";
    main.className = "legend-main";
    const dot = this.doc.createElement("span");
    dot.className = "legend-dot";
    dot.style.background = config.color;
    dot.style.color = config.color;
    const name = this.doc.createElement("span");
    name.className = "legend-name";
    name.textContent = config.name;
    const meta = this.doc.createElement("span");
    meta.className = "legend-meta";
    meta.textContent = config.meta;
    const valueHost = this.doc.createElement("span");
    valueHost.className = "legend-value";
    valueHost.hidden = true;
    main.append(dot, name, meta, valueHost);
    main.addEventListener("click", config.onMain);

    const actions = this.doc.createElement("div");
    actions.className = "legend-actions";
    actions.append(
      this.iconButton(
        config.visible ? "eye" : "eyeOff",
        config.visible ? "隐藏" : "显示",
        config.onToggle,
      ),
      this.iconButton("gear", "设置", config.onSettings),
      this.iconButton("trash", "移除", config.onRemove),
    );

    row.append(main, actions);
    return { row, valueHost };
  }

  private iconButton(
    icon: IconName,
    title: string,
    onClick: () => void,
  ): HTMLButtonElement {
    const button = this.doc.createElement("button") as HTMLButtonElement;
    button.type = "button";
    button.className = "legend-icon";
    button.title = title;
    button.setAttribute("aria-label", title);
    button.innerHTML = ICONS[icon];
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      onClick();
    });
    return button;
  }
}
