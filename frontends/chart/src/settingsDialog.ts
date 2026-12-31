/** 指标/策略设置弹窗：指标仅参数；策略分「策略参数 / 回测设置」两页签。 */

import {
  DEFAULT_BACKTEST_BARS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  MAX_BACKTEST_BARS,
  MAX_COST_PERCENT,
  RANGE_HINTS,
  RANGE_OPTIONS,
  buildBacktestRange,
  clampAccountSettings,
  clampBacktestSettings,
  clampPercentValue,
  rangeChoice,
  type AccountSettings,
  type BacktestSettings,
  type RangeChoice,
} from "./backtestSettings.ts";
import type { BacktestSegment } from "./types.ts";

export interface SettingParam {
  name: string;
  label: string;
  kind: "int" | "float" | "bool";
  default: number;
  min: number;
  max: number;
  step: number;
}

export interface IndicatorSettingsConfig {
  kind: "indicator";
  title: string;
  description: string;
  params: SettingParam[];
  values: Record<string, number>;
  onSubmit: (values: Record<string, number>) => void;
}

export interface StrategySettingsConfig {
  kind: "strategy";
  title: string;
  description: string;
  params: SettingParam[];
  values: Record<string, number>;
  backtest: BacktestSettings;
  defaultBacktest: BacktestSettings;
  onSubmit: (values: Record<string, number>, backtest: BacktestSettings) => void;
}

export type SettingsConfig = IndicatorSettingsConfig | StrategySettingsConfig;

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

interface BacktestControls {
  rangeMode: HTMLSelectElement;
  rangeBars: HTMLInputElement;
  rangeStart: HTMLInputElement;
  rangeEnd: HTMLInputElement;
  segment: HTMLSelectElement;
  fee: HTMLInputElement;
  slippage: HTMLInputElement;
  initialCapital: HTMLInputElement;
  sizing: HTMLSelectElement;
  orderNotional: HTMLInputElement;
  leverageLong: HTMLInputElement;
  leverageShort: HTMLInputElement;
  sync: () => void;
}

const SEGMENT_OPTIONS: ReadonlyArray<readonly [BacktestSegment, string]> = [
  ["full", "整段（含 holdout，仅看图）"],
  ["train", "训练段 70%"],
  ["holdout", "Holdout 30%（写台账，仅一次）"],
];

const SIZING_OPTIONS: ReadonlyArray<readonly [AccountSettings["sizing"], string]> = [
  ["fixed_notional", "固定名义"],
  ["strategy_notional", "按成交名义"],
];

export class SettingsDialog {
  private readonly options: SettingsDialogOptions;
  private config: SettingsConfig | null = null;
  private paramFields = new Map<string, HTMLInputElement>();
  private backtest: BacktestControls | null = null;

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
    this.paramFields.clear();
    this.backtest = null;
    this.config = config;
    this.options.kind.textContent =
      config.kind === "indicator" ? "指标设置" : "策略设置";
    this.options.title.textContent = config.title;
    this.options.desc.textContent = config.description;
    this.renderBody(config);
    this.options.root.hidden = false;
    const first = this.paramFields.values().next().value;
    if (first !== undefined) {
      first.focus();
      first.select();
    }
  }

  close(): void {
    this.options.root.hidden = true;
    this.config = null;
    this.paramFields.clear();
    this.backtest = null;
  }

  private renderBody(config: SettingsConfig): void {
    const paramsPanel = document.createElement("div");
    paramsPanel.className = "settings-panel";
    if (config.params.length === 0) {
      const empty = document.createElement("p");
      empty.className = "settings-empty";
      empty.textContent =
        config.kind === "indicator" ? "该指标暂无可调参数。" : "该策略暂无可调参数。";
      paramsPanel.append(empty);
    } else {
      for (const param of config.params) {
        paramsPanel.append(
          this.paramField(param, config.values[param.name] ?? param.default),
        );
      }
    }

    if (config.kind === "indicator") {
      this.options.body.replaceChildren(paramsPanel);
      return;
    }

    const backtestPanel = document.createElement("div");
    backtestPanel.className = "settings-panel";
    backtestPanel.append(this.buildBacktestPanel(config.backtest));

    const tabBar = document.createElement("div");
    tabBar.className = "settings-tabs";
    tabBar.setAttribute("role", "tablist");
    const paramsTab = tabButton("策略参数", "settings-tab-params");
    const backtestTab = tabButton("回测设置", "settings-tab-backtest");
    const activate = (tab: "params" | "backtest"): void => {
      const showParams = tab === "params";
      paramsTab.classList.toggle("active", showParams);
      backtestTab.classList.toggle("active", !showParams);
      paramsTab.setAttribute("aria-selected", String(showParams));
      backtestTab.setAttribute("aria-selected", String(!showParams));
      paramsPanel.hidden = !showParams;
      backtestPanel.hidden = showParams;
    };
    paramsTab.addEventListener("click", () => activate("params"));
    backtestTab.addEventListener("click", () => activate("backtest"));
    tabBar.append(paramsTab, backtestTab);

    this.options.body.replaceChildren(tabBar, paramsPanel, backtestPanel);
    activate("params");
  }

  private buildBacktestPanel(initial: BacktestSettings): HTMLElement {
    const rangeMode = selectField(
      "回测区间",
      RANGE_OPTIONS,
      rangeChoice(initial.range),
    );
    const initialBars =
      initial.range.mode === "bars" ? initial.range.bars : DEFAULT_BACKTEST_BARS;
    const rangeBars = numericField(
      "K 线根数",
      initialBars,
      1,
      MAX_BACKTEST_BARS,
      100,
    );
    const customStart =
      initial.range.mode === "custom" ? initial.range.start : "";
    const customEnd = initial.range.mode === "custom" ? initial.range.end : "";
    const rangeStart = dateField("开始日期（UTC）", customStart);
    const rangeEnd = dateField("结束日期（UTC）", customEnd);
    const rangeHint = document.createElement("p");
    rangeHint.className = "settings-hint";

    const segment = selectField("统计口径", SEGMENT_OPTIONS, initial.segment);
    const fee = percentField("手续费（单边 %）", initial.feePercent);
    const slippage = percentField("滑点（单边 %）", initial.slippagePercent);
    const roundTripHint = document.createElement("p");
    roundTripHint.className = "settings-hint";

    const initialCapital = numericField(
      "初始资金（U）",
      initial.account.initialCapital,
      1,
      1_000_000_000,
      1_000,
    );
    const sizing = selectField("仓位模式", SIZING_OPTIONS, initial.account.sizing);
    const orderNotional = numericField(
      "每笔名义（U）",
      initial.account.orderNotional,
      1,
      1_000_000_000,
      1_000,
    );
    const leverageLong = numericField(
      "多头杠杆",
      initial.account.leverageLong,
      1,
      100,
      1,
    );
    const leverageShort = numericField(
      "空头杠杆",
      initial.account.leverageShort,
      1,
      100,
      1,
    );

    const sync = (): void => {
      const choice = parseRangeChoice(rangeMode.select.value);
      rangeBars.label.hidden = choice !== "bars";
      rangeStart.label.hidden = choice !== "custom";
      rangeEnd.label.hidden = choice !== "custom";
      rangeHint.textContent = RANGE_HINTS[choice];
      orderNotional.label.hidden = sizing.select.value !== "fixed_notional";
      const feeValue = clampPercentValue(
        Number(fee.input.value),
        DEFAULT_FEE_PERCENT,
      );
      const slippageValue = clampPercentValue(
        Number(slippage.input.value),
        DEFAULT_SLIPPAGE_PERCENT,
      );
      roundTripHint.textContent = `往返成本 = 2 × (${feeValue.toFixed(2)} + ${slippageValue.toFixed(2)}) = ${(2 * (feeValue + slippageValue)).toFixed(2)}%`;
    };

    rangeMode.select.addEventListener("change", sync);
    sizing.select.addEventListener("change", sync);
    fee.input.addEventListener("input", sync);
    slippage.input.addEventListener("input", sync);

    this.backtest = {
      rangeMode: rangeMode.select,
      rangeBars: rangeBars.input,
      rangeStart: rangeStart.input,
      rangeEnd: rangeEnd.input,
      segment: segment.select,
      fee: fee.input,
      slippage: slippage.input,
      initialCapital: initialCapital.input,
      sizing: sizing.select,
      orderNotional: orderNotional.input,
      leverageLong: leverageLong.input,
      leverageShort: leverageShort.input,
      sync,
    };
    sync();

    const container = document.createElement("div");
    container.className = "settings-sections";
    container.append(
      section("回测区间", [
        rangeMode.label,
        rangeBars.label,
        rangeStart.label,
        rangeEnd.label,
        rangeHint,
      ]),
      section("统计口径", [
        segment.label,
        hint("Holdout 会写入试验台账，同一 spec 只能消费一次。"),
      ]),
      section("交易成本", [
        fee.label,
        slippage.label,
        roundTripHint,
        hint("两者填 0 可查看未扣成本的价格毛收益。"),
      ]),
      section("账户模拟", [
        initialCapital.label,
        sizing.label,
        orderNotional.label,
        leverageLong.label,
        leverageShort.label,
        hint(
          "账户参数只影响 USDT 金额、回撤、CAGR、保证金等展示派生，不改变研究口径与台账。",
        ),
      ]),
    );
    return container;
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
      this.paramFields.set(param.name, input);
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
    this.paramFields.set(param.name, input);
    label.append(term, input);
    return label;
  }

  private reset(): void {
    const config = this.config;
    if (config === null) {
      return;
    }
    for (const param of config.params) {
      const field = this.paramFields.get(param.name);
      if (field === undefined) {
        continue;
      }
      if (param.kind === "bool") {
        field.checked = param.default !== 0;
      } else {
        field.value = formatNumber(param, param.default);
      }
    }
    if (config.kind === "indicator" || this.backtest === null) {
      return;
    }
    const controls = this.backtest;
    const defaults = config.defaultBacktest;
    controls.rangeMode.value = rangeChoice(defaults.range);
    controls.rangeBars.value = String(
      defaults.range.mode === "bars"
        ? defaults.range.bars
        : DEFAULT_BACKTEST_BARS,
    );
    controls.rangeStart.value =
      defaults.range.mode === "custom" ? defaults.range.start : "";
    controls.rangeEnd.value =
      defaults.range.mode === "custom" ? defaults.range.end : "";
    controls.segment.value = defaults.segment;
    controls.fee.value = String(defaults.feePercent);
    controls.slippage.value = String(defaults.slippagePercent);
    controls.initialCapital.value = String(defaults.account.initialCapital);
    controls.sizing.value = defaults.account.sizing;
    controls.orderNotional.value = String(defaults.account.orderNotional);
    controls.leverageLong.value = String(defaults.account.leverageLong);
    controls.leverageShort.value = String(defaults.account.leverageShort);
    controls.sync();
  }

  private apply(): void {
    const config = this.config;
    if (config === null) {
      return;
    }
    const values = this.collectParams(config.params);
    if (config.kind === "indicator") {
      this.close();
      config.onSubmit(values);
      return;
    }
    const controls = this.backtest;
    if (controls === null) {
      return;
    }
    const choice = parseRangeChoice(controls.rangeMode.value);
    const range = buildBacktestRange(
      choice,
      {
        bars: controls.rangeBars.value,
        start: controls.rangeStart.value,
        end: controls.rangeEnd.value,
      },
      DEFAULT_BACKTEST_BARS,
    );
    const segment = parseSegment(controls.segment.value);
    const feePercent = clampPercentValue(
      Number(controls.fee.value),
      DEFAULT_FEE_PERCENT,
    );
    const slippagePercent = clampPercentValue(
      Number(controls.slippage.value),
      DEFAULT_SLIPPAGE_PERCENT,
    );
    const account = clampAccountSettings({
      initialCapital: positiveNumber(
        controls.initialCapital.value,
        config.backtest.account.initialCapital,
      ),
      sizing:
        controls.sizing.value === "strategy_notional"
          ? "strategy_notional"
          : "fixed_notional",
      orderNotional: positiveNumber(
        controls.orderNotional.value,
        config.backtest.account.orderNotional,
      ),
      leverageLong: clampLeverage(
        controls.leverageLong.value,
        config.backtest.account.leverageLong,
      ),
      leverageShort: clampLeverage(
        controls.leverageShort.value,
        config.backtest.account.leverageShort,
      ),
    });
    const backtest = clampBacktestSettings({
      range,
      segment,
      feePercent,
      slippagePercent,
      account,
    });
    this.close();
    config.onSubmit(values, backtest);
  }

  private collectParams(defs: readonly SettingParam[]): Record<string, number> {
    const values: Record<string, number> = {};
    for (const param of defs) {
      const field = this.paramFields.get(param.name);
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
    return values;
  }
}

function tabButton(text: string, id: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "settings-tab";
  button.textContent = text;
  button.id = id;
  button.setAttribute("role", "tab");
  return button;
}

function section(title: string, children: readonly HTMLElement[]): HTMLElement {
  const wrapper = document.createElement("section");
  wrapper.className = "settings-section";
  const heading = document.createElement("h3");
  heading.className = "settings-section-title";
  heading.textContent = title;
  wrapper.append(heading, ...children);
  return wrapper;
}

function hint(text: string): HTMLElement {
  const paragraph = document.createElement("p");
  paragraph.className = "settings-hint";
  paragraph.textContent = text;
  return paragraph;
}

function selectField<T extends string>(
  labelText: string,
  options: ReadonlyArray<readonly [T, string]>,
  value: T,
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

function parseRangeChoice(raw: string): RangeChoice {
  const match = RANGE_OPTIONS.find(([choice]) => choice === raw);
  return match === undefined ? "bars" : match[0];
}

function parseSegment(raw: string): BacktestSegment {
  return raw === "train" || raw === "holdout" ? raw : "full";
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

function formatNumber(param: SettingParam, value: number): string {
  if (param.kind === "int") {
    return String(Math.round(value));
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}
