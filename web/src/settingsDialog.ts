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

export type RangeMode =
  | "bars"
  | "days7"
  | "days30"
  | "days90"
  | "days365"
  | "chart"
  | "all"
  | "custom";

export const DEFAULT_RANGE_MODE: RangeMode = "bars";

export const RANGE_OPTIONS: ReadonlyArray<readonly [RangeMode, string]> = [
  ["bars", "默认（最近 N 根）"],
  ["days7", "过去 7 天"],
  ["days30", "过去 30 天"],
  ["days90", "过去 90 天"],
  ["days365", "过去 365 天"],
  ["chart", "可用图表范围"],
  ["all", "整个历史（本地缓存）"],
  ["custom", "自定义日期范围"],
];

export interface AccountSettings {
  initialCapital: number;
  sizing: "fixed_notional" | "strategy_notional";
  orderNotional: number;
  leverageLong: number;
  leverageShort: number;
}

export const DEFAULT_ACCOUNT_SETTINGS: AccountSettings = {
  initialCapital: 100_000,
  sizing: "fixed_notional",
  orderNotional: 100_000,
  leverageLong: 1,
  leverageShort: 1,
};

export interface SettingsExtra {
  bars?: number;
  segment?: BacktestSegment;
  feePercent?: number;
  slippagePercent?: number;
  rangeMode?: RangeMode;
  rangeStart?: string;
  rangeEnd?: string;
  account?: AccountSettings;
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
  private rangeModeSelect: HTMLSelectElement | null = null;
  private rangeStartInput: HTMLInputElement | null = null;
  private rangeEndInput: HTMLInputElement | null = null;
  private initialCapitalInput: HTMLInputElement | null = null;
  private orderNotionalInput: HTMLInputElement | null = null;
  private sizingSelect: HTMLSelectElement | null = null;
  private leverageLongInput: HTMLInputElement | null = null;
  private leverageShortInput: HTMLInputElement | null = null;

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
    this.rangeModeSelect = null;
    this.rangeStartInput = null;
    this.rangeEndInput = null;
    this.initialCapitalInput = null;
    this.orderNotionalInput = null;
    this.sizingSelect = null;
    this.leverageLongInput = null;
    this.leverageShortInput = null;
  }

  private renderBody(config: SettingsConfig): void {
    const nodes: HTMLElement[] = [];
    for (const param of config.params) {
      nodes.push(this.paramField(param, config.values[param.name] ?? param.default));
    }

    if (config.kind === "strategy") {
      const bars = selectField(
        "回测根数（默认范围）",
        BARS_OPTIONS.map((bars) => [String(bars), `最近 ${bars} 根`] as const),
        String(config.extra?.bars ?? 5000),
      );
      this.barsSelect = bars.select;
      nodes.push(bars.label);
      const rangeMode = selectField(
        "测试期",
        RANGE_OPTIONS,
        config.extra?.rangeMode ?? DEFAULT_RANGE_MODE,
      );
      this.rangeModeSelect = rangeMode.select;
      nodes.push(rangeMode.label);
      const rangeStart = dateField(
        "自定义开始日期（UTC）",
        config.extra?.rangeStart ?? "",
      );
      this.rangeStartInput = rangeStart.input;
      nodes.push(rangeStart.label);
      const rangeEnd = dateField(
        "自定义结束日期（UTC）",
        config.extra?.rangeEnd ?? "",
      );
      this.rangeEndInput = rangeEnd.input;
      nodes.push(rangeEnd.label);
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

      const account = config.extra?.account ?? DEFAULT_ACCOUNT_SETTINGS;
      const initialCapital = numericField(
        "初始资金（U）",
        account.initialCapital,
        1,
        1_000_000_000,
        1_000,
      );
      this.initialCapitalInput = initialCapital.input;
      nodes.push(initialCapital.label);
      const sizing = selectField(
        "仓位模式",
        [
          ["fixed_notional", "固定名义"],
          ["strategy_notional", "按成交名义"],
        ],
        account.sizing,
      );
      this.sizingSelect = sizing.select;
      nodes.push(sizing.label);
      const orderNotional = numericField(
        "每笔名义（U）",
        account.orderNotional,
        1,
        1_000_000_000,
        1_000,
      );
      this.orderNotionalInput = orderNotional.input;
      nodes.push(orderNotional.label);
      const leverageLong = numericField(
        "多头杠杆",
        account.leverageLong,
        1,
        100,
        1,
      );
      this.leverageLongInput = leverageLong.input;
      nodes.push(leverageLong.label);
      const leverageShort = numericField(
        "空头杠杆",
        account.leverageShort,
        1,
        100,
        1,
      );
      this.leverageShortInput = leverageShort.input;
      nodes.push(leverageShort.label);

      const hint = document.createElement("p");
      hint.className = "settings-hint";
      hint.textContent =
        "Holdout 会写入试验台账，同一 spec 只能消费一次。往返成本 = 2 × (手续费 + 滑点)，两者填 0 可查看未扣成本的价格毛收益。";
      nodes.push(hint);
      const accountHint = document.createElement("p");
      accountHint.className = "settings-hint";
      accountHint.textContent =
        "测试期：日期类范围按 UTC 闭区间读取，整个历史只读本地缓存不触网。账户参数只影响 USDT 金额、回撤金额、CAGR、保证金等展示派生，不改变研究口径与台账。";
      nodes.push(accountHint);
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
    if (this.rangeModeSelect !== null) {
      this.rangeModeSelect.value = defaults?.rangeMode ?? DEFAULT_RANGE_MODE;
    }
    if (this.rangeStartInput !== null) {
      this.rangeStartInput.value = defaults?.rangeStart ?? "";
    }
    if (this.rangeEndInput !== null) {
      this.rangeEndInput.value = defaults?.rangeEnd ?? "";
    }
    const account = defaults?.account ?? DEFAULT_ACCOUNT_SETTINGS;
    if (this.initialCapitalInput !== null) {
      this.initialCapitalInput.value = String(account.initialCapital);
    }
    if (this.sizingSelect !== null) {
      this.sizingSelect.value = account.sizing;
    }
    if (this.orderNotionalInput !== null) {
      this.orderNotionalInput.value = String(account.orderNotional);
    }
    if (this.leverageLongInput !== null) {
      this.leverageLongInput.value = String(account.leverageLong);
    }
    if (this.leverageShortInput !== null) {
      this.leverageShortInput.value = String(account.leverageShort);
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
    if (this.rangeModeSelect !== null) {
      extra.rangeMode = parseRangeMode(this.rangeModeSelect.value);
    }
    if (this.rangeStartInput !== null) {
      extra.rangeStart = this.rangeStartInput.value.trim();
    }
    if (this.rangeEndInput !== null) {
      extra.rangeEnd = this.rangeEndInput.value.trim();
    }
    const accountDefaults = config.extra?.account ?? DEFAULT_ACCOUNT_SETTINGS;
    extra.account = {
      initialCapital: positiveNumber(
        this.initialCapitalInput?.value,
        accountDefaults.initialCapital,
      ),
      sizing:
        this.sizingSelect?.value === "strategy_notional"
          ? "strategy_notional"
          : "fixed_notional",
      orderNotional: positiveNumber(
        this.orderNotionalInput?.value,
        accountDefaults.orderNotional,
      ),
      leverageLong: clampLeverage(
        this.leverageLongInput?.value,
        accountDefaults.leverageLong,
      ),
      leverageShort: clampLeverage(
        this.leverageShortInput?.value,
        accountDefaults.leverageShort,
      ),
    };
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

function dateField(
  labelText: string,
  value: string,
): { label: HTMLLabelElement; input: HTMLInputElement } {
  const label = document.createElement("label");
  label.className = "settings-field";
  const term = document.createElement("span");
  term.className = "settings-label";
  term.textContent = labelText;
  const input = document.createElement("input");
  input.type = "date";
  input.value = value;
  label.append(term, input);
  return { label, input };
}

function numericField(
  labelText: string,
  value: number,
  min: number,
  max: number,
  step: number,
): { label: HTMLLabelElement; input: HTMLInputElement } {
  const label = document.createElement("label");
  label.className = "settings-field";
  const term = document.createElement("span");
  term.className = "settings-label";
  term.textContent = labelText;
  const input = document.createElement("input");
  input.type = "number";
  input.min = String(min);
  input.max = String(max);
  input.step = String(step);
  input.value = String(value);
  label.append(term, input);
  return { label, input };
}

function parseRangeMode(raw: string): RangeMode {
  const match = RANGE_OPTIONS.find(([mode]) => mode === raw);
  return match === undefined ? DEFAULT_RANGE_MODE : match[0];
}

function positiveNumber(raw: string | undefined, fallback: number): number {
  if (raw === undefined) {
    return fallback;
  }
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

function clampLeverage(raw: string | undefined, fallback: number): number {
  if (raw === undefined) {
    return fallback;
  }
  const value = Number(raw);
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(100, Math.max(1, value));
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
