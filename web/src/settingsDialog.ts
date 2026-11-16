/** 指标/策略参数弹窗：统一的表单、默认值与回测范围设置。 */

import type { BacktestSegment } from "./types";

export interface SettingParam {
  name: string;
  label: string;
  kind: "int" | "float" | "bool";
  default: number;
  min: number;
  max: number;
  step: number;
}

export const DEFAULT_FEE_PERCENT = 0.05;
export const DEFAULT_SLIPPAGE_PERCENT = 0.02;
export const MAX_COST_PERCENT = 10;

export interface SettingsExtra {
  bars?: number;
  segment?: BacktestSegment;
  feePercent?: number;
  slippagePercent?: number;
}

export interface SettingsConfig {
  kind: "indicator" | "strategy";
  title: string;
  description: string;
  params: SettingParam[];
  values: Record<string, number>;
  extra?: SettingsExtra;
  defaultExtra?: SettingsExtra;
  onSubmit: (values: Record<string, number>, extra: SettingsExtra) => void;
}

export interface SettingsDialogOptions {
  root: HTMLElement;
  kind: HTMLElement;
  title: HTMLElement;
  desc: HTMLElement;
  body: HTMLElement;
  reset: HTMLButtonElement;
  cancel: HTMLButtonElement;
  close: HTMLButtonElement;
  apply: HTMLButtonElement;
}

export const BARS_OPTIONS: readonly number[] = [1000, 5000, 20000];
const SEGMENT_OPTIONS: ReadonlyArray<readonly [BacktestSegment, string]> = [
  ["full", "整段（含 holdout，仅看图）"],
  ["train", "训练段 70%"],
  ["holdout", "Holdout 30%（写台账，仅一次）"],
];

export class SettingsDialog {
  private readonly options: SettingsDialogOptions;
  private config: SettingsConfig | null = null;
  private fields = new Map<string, HTMLInputElement>();
  private barsSelect: HTMLSelectElement | null = null;
  private segmentSelect: HTMLSelectElement | null = null;
  private feeInput: HTMLInputElement | null = null;
  private slippageInput: HTMLInputElement | null = null;

  constructor(options: SettingsDialogOptions) {
    this.options = options;
    this.options.close.addEventListener("click", () => this.close());
    this.options.cancel.addEventListener("click", () => this.close());
    this.options.reset.addEventListener("click", () => this.reset());
    this.options.apply.addEventListener("click", () => this.apply());
    this.options.root.addEventListener("click", (event) => {
      const target = event.target;
      if (target instanceof HTMLElement && target.dataset["settingsClose"] !== undefined) {
        this.close();
      }
    });
    this.options.root.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        this.close();
      }
    });
  }

  open(config: SettingsConfig): void {
    this.config = config;
    this.options.kind.textContent =
      config.kind === "indicator" ? "指标设置" : "策略设置";
    this.options.title.textContent = config.title;
    this.options.desc.textContent = config.description;
    this.renderBody(config);
    this.options.root.hidden = false;
    const first = this.fields.values().next().value;
    if (first !== undefined) {
      first.focus();
      first.select();
    }
  }

  close(): void {
    this.options.root.hidden = true;
    this.config = null;
    this.fields.clear();
    this.barsSelect = null;
    this.segmentSelect = null;
    this.feeInput = null;
    this.slippageInput = null;
  }

  private renderBody(config: SettingsConfig): void {
    const nodes: HTMLElement[] = [];
    for (const param of config.params) {
      nodes.push(this.paramField(param, config.values[param.name] ?? param.default));
    }

    if (config.kind === "strategy") {
      const bars = selectField(
        "回测根数",
        BARS_OPTIONS.map((bars) => [String(bars), `最近 ${bars} 根`] as const),
        String(config.extra?.bars ?? 5000),
      );
      this.barsSelect = bars.select;
      nodes.push(bars.label);
      const segment = selectField(
        "统计口径",
        SEGMENT_OPTIONS,
        config.extra?.segment ?? "full",
      );
      this.segmentSelect = segment.select;
      nodes.push(segment.label);
      const fee = percentField(
        "手续费（单边 %）",
        config.extra?.feePercent ?? DEFAULT_FEE_PERCENT,
      );
      this.feeInput = fee.input;
      nodes.push(fee.label);
      const slippage = percentField(
        "滑点（单边 %）",
        config.extra?.slippagePercent ?? DEFAULT_SLIPPAGE_PERCENT,
      );
      this.slippageInput = slippage.input;
      nodes.push(slippage.label);
      const hint = document.createElement("p");
      hint.className = "settings-hint";
      hint.textContent =
        "Holdout 会写入试验台账，同一 spec 只能消费一次。往返成本 = 2 × (手续费 + 滑点)，两者填 0 可查看未扣成本的价格毛收益。";
      nodes.push(hint);
    }

    if (config.params.length === 0 && config.kind === "indicator") {
      const empty = document.createElement("p");
      empty.className = "settings-empty";
      empty.textContent = "该指标暂无可调参数。";
      nodes.push(empty);
    }

    this.options.body.replaceChildren(...nodes);
  }

  private paramField(param: SettingParam, value: number): HTMLElement {
    const label = document.createElement("label");
    label.className = "settings-field";
    const term = document.createElement("span");
    term.className = "settings-label";
    term.textContent = param.label;

    if (param.kind === "bool") {
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = value !== 0;
      input.dataset["kind"] = "bool";
      input.name = param.name;
      this.fields.set(param.name, input);
      const toggle = document.createElement("span");
      toggle.className = "settings-toggle";
      toggle.append(input, document.createElement("i"));
      label.append(term, toggle);
      return label;
    }

    const input = document.createElement("input");
    input.type = "number";
    input.name = param.name;
    input.value = formatNumber(param, value);
    input.min = String(param.min);
    input.max = String(param.max);
    input.step = String(param.step);
    input.dataset["kind"] = param.kind;
    this.fields.set(param.name, input);
    label.append(term, input);
    return label;
  }

  private reset(): void {
    const config = this.config;
    if (config === null) {
      return;
    }
    for (const param of config.params) {
      const field = this.fields.get(param.name);
      if (field === undefined) {
        continue;
      }
      if (param.kind === "bool") {
        field.checked = param.default !== 0;
      } else {
        field.value = formatNumber(param, param.default);
      }
    }
    const defaults = config.defaultExtra ?? config.extra;
    if (this.barsSelect !== null) {
      this.barsSelect.value = String(defaults?.bars ?? 5000);
    }
    if (this.segmentSelect !== null) {
      this.segmentSelect.value = defaults?.segment ?? "full";
    }
    if (this.feeInput !== null) {
      this.feeInput.value = String(defaults?.feePercent ?? DEFAULT_FEE_PERCENT);
    }
    if (this.slippageInput !== null) {
      this.slippageInput.value = String(
        defaults?.slippagePercent ?? DEFAULT_SLIPPAGE_PERCENT,
      );
    }
  }

  private apply(): void {
    const config = this.config;
    if (config === null) {
      return;
    }
    const values: Record<string, number> = {};
    for (const param of config.params) {
      const field = this.fields.get(param.name);
      if (field === undefined) {
        continue;
      }
      if (param.kind === "bool") {
        values[param.name] = field.checked ? 1 : 0;
        continue;
      }
      const raw = Number(field.value);
      if (!Number.isFinite(raw)) {
        values[param.name] = param.default;
        continue;
      }
      const clamped = Math.min(param.max, Math.max(param.min, raw));
      values[param.name] =
        param.kind === "int" ? Math.round(clamped) : clamped;
    }

    const extra: SettingsExtra = { ...config.extra };
    if (this.barsSelect !== null) {
      extra.bars = Number(this.barsSelect.value);
    }
    if (this.segmentSelect !== null) {
      const segment = this.segmentSelect.value;
      extra.segment =
        segment === "train" || segment === "holdout" ? segment : "full";
    }
    if (this.feeInput !== null) {
      extra.feePercent = clampPercent(this.feeInput.value, DEFAULT_FEE_PERCENT);
    }
    if (this.slippageInput !== null) {
      extra.slippagePercent = clampPercent(
        this.slippageInput.value,
        DEFAULT_SLIPPAGE_PERCENT,
      );
    }
    this.close();
    config.onSubmit(values, extra);
  }
}

function selectField(
  labelText: string,
  options: ReadonlyArray<readonly [string, string]>,
  value: string,
): { label: HTMLLabelElement; select: HTMLSelectElement } {
  const label = document.createElement("label");
  label.className = "settings-field";
  const term = document.createElement("span");
  term.className = "settings-label";
  term.textContent = labelText;
  const select = document.createElement("select");
  for (const [optionValue, optionLabel] of options) {
    const option = document.createElement("option");
    option.value = optionValue;
    option.textContent = optionLabel;
    select.append(option);
  }
  select.value = value;
  label.append(term, select);
  return { label, select };
}

function percentField(
  labelText: string,
  value: number,
): { label: HTMLLabelElement; input: HTMLInputElement } {
  const label = document.createElement("label");
  label.className = "settings-field";
  const term = document.createElement("span");
  term.className = "settings-label";
  term.textContent = labelText;
  const input = document.createElement("input");
  input.type = "number";
  input.min = "0";
  input.max = String(MAX_COST_PERCENT);
  input.step = "0.01";
  input.value = String(value);
  label.append(term, input);
  return { label, input };
}

function clampPercent(raw: string, fallback: number): number {
  const value = Number(raw);
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(MAX_COST_PERCENT, Math.max(0, value));
}

function formatNumber(param: SettingParam, value: number): string {
  if (param.kind === "int") {
    return String(Math.round(value));
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}
