/** 界面反馈：加载态、状态栏、错误条与 Toast 的显示状态管理。 */

import { requireElement } from "./dom.ts";

export interface FeedbackElements {
  submitButton: HTMLButtonElement;
  rangeToolButton: HTMLButtonElement;
  statusText: HTMLElement;
  statusWrap: HTMLElement;
  errorBox: HTMLElement;
  toast: HTMLElement;
}

export interface FeedbackHost {
  hasData(): boolean;
  setTimeout(callback: () => void, delayMs: number): number;
  clearTimeout(handle: number): void;
}

const TOAST_DURATION_MS = 4200;

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export class FeedbackUi {
  private loading = false;
  private toastTimer: number | null = null;

  private readonly elements: FeedbackElements;
  private readonly host: FeedbackHost;

  constructor(elements: FeedbackElements, host: FeedbackHost) {
    this.elements = elements;
    this.host = host;
  }

  get isLoading(): boolean {
    return this.loading;
  }

  setLoading(next: boolean): void {
    this.loading = next;
    const { submitButton, rangeToolButton, statusText, statusWrap } =
      this.elements;
    submitButton.disabled = next;
    submitButton.textContent = next ? "加载中…" : "加载";
    rangeToolButton.disabled = next || !this.host.hasData();
    if (next) {
      statusText.textContent = "加载中…";
      statusWrap.classList.add("busy");
      statusWrap.classList.remove("error");
    }
  }

  setStatus(text: string, error = false): void {
    const { statusText, statusWrap } = this.elements;
    statusText.textContent = text;
    statusWrap.classList.toggle("error", error);
    statusWrap.classList.remove("busy");
  }

  showError(message: string): void {
    const { errorBox } = this.elements;
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  hideError(): void {
    const { errorBox } = this.elements;
    errorBox.hidden = true;
    errorBox.textContent = "";
  }

  showToast(message: string): void {
    const { toast } = this.elements;
    toast.textContent = message;
    toast.hidden = false;
    if (this.toastTimer !== null) {
      this.host.clearTimeout(this.toastTimer);
    }
    this.toastTimer = this.host.setTimeout(() => {
      toast.hidden = true;
      this.toastTimer = null;
    }, TOAST_DURATION_MS);
  }
}

export function createFeedbackUi(host: { hasData(): boolean }): FeedbackUi {
  return new FeedbackUi(
    {
      submitButton: requireElement<HTMLButtonElement>("#load"),
      rangeToolButton: requireElement<HTMLButtonElement>("#range-tool"),
      statusText: requireElement<HTMLSpanElement>("#status-text"),
      statusWrap: requireElement<HTMLDivElement>("#status"),
      errorBox: requireElement<HTMLDivElement>("#error"),
      toast: requireElement<HTMLDivElement>("#toast"),
    },
    {
      hasData: host.hasData,
      setTimeout: (callback, delayMs) => window.setTimeout(callback, delayMs),
      clearTimeout: (handle) => window.clearTimeout(handle),
    },
  );
}
