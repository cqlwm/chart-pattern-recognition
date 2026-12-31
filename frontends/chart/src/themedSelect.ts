/**
 * 原生 <select> 的主题化壳层。
 *
 * 原生 select 仍是唯一状态源：业务代码继续读写 select.value、监听 change。
 * 自定义 trigger / menu 只负责展示与交互，避免 macOS 原生弹层无法跟随暗色主题。
 */

const ENHANCED_ATTRIBUTE = "data-themed-select";
let activeInstance: ThemedSelect | null = null;
let instanceCount = 0;

export interface SelectRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
}

export interface MenuPosition {
  left: number;
  top: number;
  width: number;
  maxHeight: number;
}

const MENU_GAP = 4;
const MENU_MARGIN = 8;
const MENU_IDEAL_HEIGHT = 340;
const MENU_MIN_WIDTH = 200;

/** 计算固定定位菜单的位置，空间不足时向上翻转并夹在视口内。 */
export function computeMenuPosition(
  trigger: SelectRect,
  menuHeight: number,
  viewportWidth: number,
  viewportHeight: number,
): MenuPosition {
  const width = Math.min(
    Math.max(trigger.width, MENU_MIN_WIDTH),
    Math.max(MENU_MIN_WIDTH, viewportWidth - MENU_MARGIN * 2),
  );
  let left = trigger.left;
  if (left + width > viewportWidth - MENU_MARGIN) {
    left = trigger.right - width;
  }
  left = Math.max(
    MENU_MARGIN,
    Math.min(left, viewportWidth - MENU_MARGIN - width),
  );

  const below = trigger.bottom + MENU_GAP;
  const spaceBelow = viewportHeight - below - MENU_MARGIN;
  const spaceAbove = trigger.top - MENU_GAP - MENU_MARGIN;
  const desiredHeight = Math.min(menuHeight, MENU_IDEAL_HEIGHT);
  const openAbove =
    spaceBelow < Math.min(desiredHeight, 180) && spaceAbove > spaceBelow;
  const maxHeight = Math.max(
    120,
    Math.min(desiredHeight, openAbove ? spaceAbove : spaceBelow),
  );
  const height = Math.min(desiredHeight, maxHeight);
  const top = openAbove
    ? Math.max(MENU_MARGIN, trigger.top - MENU_GAP - height)
    : below;
  return { left, top, width, maxHeight };
}

class ThemedSelect {
  private readonly select: HTMLSelectElement;
  private readonly wrapper: HTMLDivElement;
  private readonly trigger: HTMLButtonElement;
  private readonly label: HTMLSpanElement;
  private readonly menu: HTMLDivElement;
  private readonly menuId: string;
  private open = false;
  private activeIndex = -1;

  constructor(select: HTMLSelectElement) {
    this.select = select;
    instanceCount += 1;
    this.menuId = `themed-select-menu-${instanceCount}`;

    this.wrapper = document.createElement("div");
    this.wrapper.className = "themed-select";

    this.trigger = document.createElement("button");
    this.trigger.type = "button";
    this.trigger.className = "themed-select-trigger";
    this.trigger.setAttribute("role", "combobox");
    this.trigger.setAttribute("aria-haspopup", "listbox");
    this.trigger.setAttribute("aria-expanded", "false");
    this.trigger.setAttribute("aria-controls", this.menuId);

    const fieldLabel = this.fieldLabelText();
    if (fieldLabel !== null) {
      this.trigger.setAttribute("aria-label", fieldLabel);
    }

    this.label = document.createElement("span");
    this.label.className = "themed-select-label";
    const chevron = document.createElement("span");
    chevron.className = "themed-select-chevron";
    this.trigger.append(this.label, chevron);

    this.menu = document.createElement("div");
    this.menu.className = "themed-select-menu";
    this.menu.id = this.menuId;
    this.menu.setAttribute("role", "listbox");
    this.menu.hidden = true;

    const parent = select.parentNode;
    select.setAttribute(ENHANCED_ATTRIBUTE, "true");
    select.classList.add("themed-select-native");
    parent?.insertBefore(this.wrapper, select);
    this.wrapper.append(select, this.trigger);

    const parentLabel = select.closest("label");
    if (parentLabel !== null) {
      parentLabel.addEventListener("click", (event) => {
        if (event.target instanceof Node && this.wrapper.contains(event.target)) {
          return;
        }
        event.preventDefault();
        this.trigger.focus();
      });
    }

    this.trigger.addEventListener("click", (event) => {
      event.preventDefault();
      this.toggle();
    });
    this.trigger.addEventListener("keydown", (event) => this.onKeyDown(event));
    this.menu.addEventListener("click", (event) => this.onMenuClick(event));

    const observer = new MutationObserver(() => this.sync());
    observer.observe(select, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: ["disabled"],
    });

    this.patchValue();
    this.sync();
  }

  private fieldLabelText(): string | null {
    const ariaLabel = this.select.getAttribute("aria-label");
    if (ariaLabel !== null && ariaLabel.trim() !== "") {
      return ariaLabel.trim();
    }
    const label = this.select.closest("label");
    const span = label?.querySelector("span");
    const text = span?.textContent?.trim();
    if (text === undefined || text === "") {
      return null;
    }
    return text;
  }

  /** 业务代码直接给 select.value 赋值时也要刷新壳层。 */
  private patchValue(): void {
    const descriptor = Object.getOwnPropertyDescriptor(
      HTMLSelectElement.prototype,
      "value",
    );
    if (descriptor?.get === undefined || descriptor.set === undefined) {
      return;
    }
    const getter = descriptor.get;
    const setter = descriptor.set;
    try {
      Object.defineProperty(this.select, "value", {
        configurable: true,
        enumerable: true,
        get: () => String(getter.call(this.select)),
        set: (value: string) => {
          setter.call(this.select, value);
          this.sync();
        },
      });
    } catch {
      // 个别浏览器不允许覆盖实例属性，change 与 MutationObserver 仍可保持同步。
    }
  }

  private sync(): void {
    const options = Array.from(this.select.options);
    const selected = this.select.selectedIndex;
    const selectedOption = options[selected];
    this.label.textContent = selectedOption?.text ?? "—";
    this.trigger.title = selectedOption?.text ?? "";
    this.trigger.disabled = this.select.disabled;
    this.wrapper.classList.toggle("disabled", this.select.disabled);

    this.menu.replaceChildren();
    if (options.length === 0) {
      const empty = document.createElement("div");
      empty.className = "themed-select-empty";
      empty.textContent = "无可选项";
      this.menu.append(empty);
    } else {
      options.forEach((option, index) => {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "themed-select-option";
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", String(index === selected));
        item.id = `${this.menuId}-option-${index}`;
        item.disabled = option.disabled;
        item.title = option.text;
        item.dataset.index = String(index);

        const check = document.createElement("span");
        check.className = "themed-select-check";
        check.textContent = index === selected ? "✓" : "";
        const text = document.createElement("span");
        text.className = "themed-select-option-label";
        text.textContent = option.text;
        item.append(check, text);
        this.menu.append(item);
      });
    }

    if (this.open) {
      this.updateActive();
      if (this.menu.isConnected) {
        this.positionMenu();
      }
    }
    if (this.select.disabled && this.open) {
      this.closeMenu(false);
    }
  }

  private toggle(): void {
    if (this.open) {
      this.closeMenu();
    } else {
      this.openMenu();
    }
  }

  private openMenu(): void {
    if (this.select.disabled || this.open) {
      return;
    }
    if (activeInstance !== null && activeInstance !== this) {
      activeInstance.closeMenu(false);
    }
    activeInstance = this;
    this.open = true;
    this.wrapper.classList.add("open");
    this.trigger.setAttribute("aria-expanded", "true");
    this.sync();

    const selected = this.select.selectedIndex;
    const selectedOption =
      selected >= 0 ? this.select.options[selected] : undefined;
    this.activeIndex =
      selectedOption !== undefined && !selectedOption.disabled
        ? selected
        : this.firstEnabledIndex();

    this.menu.hidden = false;
    document.body.append(this.menu);
    this.positionMenu();
    this.updateActive();

    window.addEventListener("scroll", this.onWindowChange, true);
    window.addEventListener("resize", this.onWindowChange);
    document.addEventListener(
      "pointerdown",
      this.onDocumentPointerDown,
      true,
    );
  }

  private closeMenu(restoreFocus = true): void {
    if (!this.open) {
      return;
    }
    this.open = false;
    this.wrapper.classList.remove("open");
    this.trigger.setAttribute("aria-expanded", "false");
    this.trigger.removeAttribute("aria-activedescendant");
    this.menu.hidden = true;
    this.menu.remove();
    window.removeEventListener("scroll", this.onWindowChange, true);
    window.removeEventListener("resize", this.onWindowChange);
    document.removeEventListener(
      "pointerdown",
      this.onDocumentPointerDown,
      true,
    );
    if (activeInstance === this) {
      activeInstance = null;
    }
    if (restoreFocus) {
      this.trigger.focus();
    }
  }

  private positionMenu(): void {
    if (!this.open) {
      return;
    }
    const rect = this.trigger.getBoundingClientRect();
    const menuHeight = Math.min(this.menu.scrollHeight, MENU_IDEAL_HEIGHT);
    const position = computeMenuPosition(
      rect,
      menuHeight,
      window.innerWidth,
      window.innerHeight,
    );
    this.menu.style.left = `${position.left}px`;
    this.menu.style.top = `${position.top}px`;
    this.menu.style.width = `${position.width}px`;
    this.menu.style.maxHeight = `${position.maxHeight}px`;
  }

  private updateActive(): void {
    const items = this.menu.querySelectorAll<HTMLButtonElement>(
      "button[data-index]",
    );
    for (const item of items) {
      const index = Number(item.dataset.index);
      const isActive = index === this.activeIndex;
      item.classList.toggle("active", isActive);
      if (isActive) {
        this.trigger.setAttribute("aria-activedescendant", item.id);
        item.scrollIntoView({ block: "nearest" });
      }
    }
    if (this.activeIndex < 0) {
      this.trigger.removeAttribute("aria-activedescendant");
    }
  }

  private firstEnabledIndex(): number {
    const options = this.select.options;
    for (let index = 0; index < options.length; index += 1) {
      const option = options[index];
      if (option !== undefined && !option.disabled) {
        return index;
      }
    }
    return -1;
  }

  private lastEnabledIndex(): number {
    const options = this.select.options;
    for (let index = options.length - 1; index >= 0; index -= 1) {
      const option = options[index];
      if (option !== undefined && !option.disabled) {
        return index;
      }
    }
    return -1;
  }

  private moveActive(delta: number): void {
    const count = this.select.options.length;
    if (count === 0) {
      return;
    }
    if (this.activeIndex < 0) {
      this.activeIndex =
        delta > 0 ? this.firstEnabledIndex() : this.lastEnabledIndex();
      this.updateActive();
      return;
    }
    let index = this.activeIndex;
    for (let step = 0; step < count; step += 1) {
      index = (index + delta + count) % count;
      const option = this.select.options[index];
      if (option !== undefined && !option.disabled) {
        this.activeIndex = index;
        this.updateActive();
        return;
      }
    }
  }

  private commitActive(): void {
    if (this.activeIndex < 0) {
      return;
    }
    const option = this.select.options[this.activeIndex];
    if (option === undefined || option.disabled) {
      return;
    }
    this.selectOption(this.activeIndex);
  }

  private selectOption(index: number): void {
    const option = this.select.options[index];
    if (option === undefined || option.disabled) {
      return;
    }
    this.select.selectedIndex = index;
    this.select.dispatchEvent(new Event("change", { bubbles: true }));
    this.closeMenu();
    this.sync();
  }

  private onKeyDown(event: KeyboardEvent): void {
    if (this.select.disabled) {
      return;
    }
    if (!this.open) {
      if (
        event.key === "ArrowDown" ||
        event.key === "ArrowUp" ||
        event.key === "Enter" ||
        event.key === " "
      ) {
        event.preventDefault();
        this.openMenu();
      }
      return;
    }
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        this.moveActive(1);
        break;
      case "ArrowUp":
        event.preventDefault();
        this.moveActive(-1);
        break;
      case "Home":
        event.preventDefault();
        this.activeIndex = this.firstEnabledIndex();
        this.updateActive();
        break;
      case "End":
        event.preventDefault();
        this.activeIndex = this.lastEnabledIndex();
        this.updateActive();
        break;
      case "Enter":
      case " ":
        event.preventDefault();
        this.commitActive();
        break;
      case "Escape":
        event.preventDefault();
        this.closeMenu();
        break;
      case "Tab":
        this.closeMenu(false);
        break;
      default:
        break;
    }
  }

  private onMenuClick(event: MouseEvent): void {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const item = target.closest<HTMLButtonElement>("button[data-index]");
    if (item === null || item.disabled) {
      return;
    }
    const index = Number(item.dataset.index);
    if (!Number.isInteger(index)) {
      return;
    }
    this.selectOption(index);
  }

  private readonly onWindowChange = (event: Event): void => {
    if (
      event.type === "scroll" &&
      event.target instanceof Node &&
      this.menu.contains(event.target)
    ) {
      return;
    }
    this.closeMenu(false);
  };

  private readonly onDocumentPointerDown = (event: PointerEvent): void => {
    const target = event.target;
    if (!(target instanceof Node)) {
      return;
    }
    if (this.menu.contains(target) || this.trigger.contains(target)) {
      return;
    }
    this.closeMenu(false);
  };
}

export function enhanceSelect(select: HTMLSelectElement): void {
  if (select.multiple || select.hasAttribute(ENHANCED_ATTRIBUTE)) {
    return;
  }
  new ThemedSelect(select);
}

export function enhanceSelects(root: ParentNode): void {
  for (const select of root.querySelectorAll<HTMLSelectElement>(
    "select:not([data-themed-select])",
  )) {
    enhanceSelect(select);
  }
}

/** 监听后续动态插入的 select（策略参数、设置弹窗等）。 */
export function observeThemedSelects(root: ParentNode = document.body): void {
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node instanceof HTMLSelectElement) {
          enhanceSelect(node);
        } else if (
          node instanceof Element &&
          node.querySelector("select") !== null
        ) {
          enhanceSelects(node);
        }
      }
    }
  });
  observer.observe(root, { childList: true, subtree: true });
}
