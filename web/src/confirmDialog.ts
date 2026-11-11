/** 与页面风格一致的确认弹窗，替代浏览器原生 confirm。 */

export interface ConfirmDialogOptions {
  root: HTMLElement;
  title: HTMLElement;
  message: HTMLElement;
  confirmButton: HTMLButtonElement;
  cancelButton: HTMLButtonElement;
  backdrop: HTMLElement;
}

export interface ConfirmRequest {
  title: string;
  message: string;
  confirmLabel: string;
}

export class ConfirmDialog {
  private readonly options: ConfirmDialogOptions;
  private resolver: ((confirmed: boolean) => void) | null = null;
  private previousFocus: HTMLElement | null = null;

  constructor(options: ConfirmDialogOptions) {
    this.options = options;
    options.confirmButton.addEventListener("click", () => this.finish(true));
    options.cancelButton.addEventListener("click", () => this.finish(false));
    options.backdrop.addEventListener("click", () => this.finish(false));
    document.addEventListener("keydown", this.handleKeyDown);
  }

  get isOpen(): boolean {
    return this.resolver !== null;
  }

  open(request: ConfirmRequest): Promise<boolean> {
    if (this.resolver !== null) {
      return Promise.resolve(false);
    }
    this.options.title.textContent = request.title;
    this.options.message.textContent = request.message;
    this.options.confirmButton.textContent = request.confirmLabel;
    this.previousFocus =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    this.options.root.hidden = false;
    // 破坏性操作默认聚焦「取消」，避免回车误确认。
    this.options.cancelButton.focus();
    return new Promise<boolean>((resolve) => {
      this.resolver = resolve;
    });
  }

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (!this.isOpen || event.key !== "Escape") {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    this.finish(false);
  };

  private finish(confirmed: boolean): void {
    const resolve = this.resolver;
    if (resolve === null) {
      return;
    }
    this.resolver = null;
    this.options.root.hidden = true;
    this.previousFocus?.focus();
    this.previousFocus = null;
    resolve(confirmed);
  }
}
