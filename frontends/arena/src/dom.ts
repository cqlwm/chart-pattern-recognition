/** 轻量 DOM 构造助手。 */

export type Child = Node | string | null | undefined | false;

export interface ElementProps {
  class?: string;
  id?: string;
  text?: string;
  title?: string;
  href?: string;
  type?: "button" | "submit";
  style?: Record<string, string>;
  dataset?: Record<string, string>;
  ariaLabel?: string;
}

export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: ElementProps = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (props.class !== undefined && props.class.length > 0) {
    node.className = props.class;
  }
  if (props.id !== undefined) {
    node.id = props.id;
  }
  if (props.text !== undefined) {
    node.textContent = props.text;
  }
  if (props.title !== undefined) {
    node.title = props.title;
  }
  if (props.href !== undefined) {
    node.setAttribute("href", props.href);
  }
  if (props.type !== undefined && tag === "button") {
    (node as HTMLButtonElement).type = props.type;
  }
  if (props.ariaLabel !== undefined) {
    node.setAttribute("aria-label", props.ariaLabel);
  }
  if (props.style !== undefined) {
    for (const [name, value] of Object.entries(props.style)) {
      node.style.setProperty(name, value);
    }
  }
  if (props.dataset !== undefined) {
    for (const [name, value] of Object.entries(props.dataset)) {
      node.dataset[name] = value;
    }
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) {
      continue;
    }
    node.append(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

export function clear(node: Element): void {
  node.replaceChildren();
}
