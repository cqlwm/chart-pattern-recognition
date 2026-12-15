/** 页面元素查询：缺失时立即抛出可读错误，避免后续空引用。 */

export interface ElementRoot {
  querySelector<T extends Element>(selector: string): T | null;
}

export function requireElementIn<T extends Element>(
  root: ElementRoot,
  selector: string,
): T {
  const element = root.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

export function requireElement<T extends Element>(selector: string): T {
  return requireElementIn<T>(document, selector);
}
