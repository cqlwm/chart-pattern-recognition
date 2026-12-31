/** 收敛扫描设置弹窗：标的池数量 + 周期多选。 */

import {
  fetchConvergenceSettings,
  saveConvergenceSettings,
  type ConvergenceSettings,
} from "./convergenceApi";
import {
  DEFAULT_CONVERGENCE_INTERVALS,
  validateConvergenceSettings,
} from "./convergenceModel";

export interface ConvergenceSettingsDialogOptions {
  root: HTMLElement;
  universe: HTMLInputElement;
  intervals: HTMLElement;
  error: HTMLElement;
  save: HTMLButtonElement;
  cancel: HTMLButtonElement;
  close: HTMLButtonElement;
  reset: HTMLButtonElement;
  onSaved: (settings: ConvergenceSettings) => void;
}

export class ConvergenceSettingsDialog {
  private readonly options: ConvergenceSettingsDialogOptions;
  private supported: string[] = [];
  private selected = new Set<string>();
  private saving = false;

  constructor(options: ConvergenceSettingsDialogOptions) {
    this.options = options;
    options.close.addEventListener("click", () => this.close());
    options.cancel.addEventListener("click", () => this.close());
    options.reset.addEventListener("click", () => this.reset());
    options.save.addEventListener("click", () => {
      void this.save();
    });
    options.root.addEventListener("click", (event) => {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        target.dataset["convergenceSettingsClose"] !== undefined
      ) {
        this.close();
      }
    });
    options.root.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        this.close();
      }
    });
  }

  async open(): Promise<void> {
    this.options.root.hidden = false;
    this.options.error.hidden = true;
    this.options.error.textContent = "";
    this.options.intervals.replaceChildren();
    try {
      const settings = await fetchConvergenceSettings();
      this.supported = settings.supported_intervals;
      this.selected = new Set(settings.intervals);
      this.options.universe.value = String(settings.universe_size);
      this.renderIntervals();
      this.options.universe.focus();
      this.options.universe.select();
    } catch (error) {
      this.showError(errorMessage(error));
    }
  }

  close(): void {
    this.options.root.hidden = true;
  }

  private renderIntervals(): void {
    this.options.intervals.replaceChildren(
      ...this.supported.map((interval) => {
        const label = document.createElement("label");
        label.className = "convergence-interval-option";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.value = interval;
        checkbox.checked = this.selected.has(interval);
        checkbox.addEventListener("change", () => {
          if (checkbox.checked) {
            this.selected.add(interval);
          } else {
            this.selected.delete(interval);
          }
        });
        const text = document.createElement("span");
        text.textContent = interval;
        label.append(checkbox, text);
        return label;
      }),
    );
  }

  private reset(): void {
    this.options.universe.value = "100";
    this.selected = new Set(DEFAULT_CONVERGENCE_INTERVALS);
    this.renderIntervals();
  }

  private async save(): Promise<void> {
    if (this.saving) {
      return;
    }
    const universe = Number(this.options.universe.value);
    const intervals = this.supported.filter((interval) =>
      this.selected.has(interval),
    );
    const message = validateConvergenceSettings(universe, intervals);
    if (message !== null) {
      this.showError(message);
      return;
    }
    this.saving = true;
    this.options.save.disabled = true;
    try {
      const saved = await saveConvergenceSettings(universe, intervals);
      this.options.onSaved(saved);
      this.close();
    } catch (error) {
      this.showError(errorMessage(error));
    } finally {
      this.saving = false;
      this.options.save.disabled = false;
    }
  }

  private showError(message: string): void {
    this.options.error.textContent = message;
    this.options.error.hidden = false;
  }
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
