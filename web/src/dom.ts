/** 页面元素查询：缺失时立即抛出可读错误，避免后续空引用。 */

export function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}
