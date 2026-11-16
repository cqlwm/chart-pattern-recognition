/** 百分比显示：界面与复制文本共用，固定两位小数。 */

export function percent(value: number): string {
  return `${(value * 100).toFixed(2)}%`;
}

export function signedPercent(value: number): string {
  const body = `${(Math.abs(value) * 100).toFixed(2)}%`;
  if (value > 0) {
    return `+${body}`;
  }
  if (value < 0) {
    return `-${body}`;
  }
  return body;
}

/** R 倍数显示：正数带 +，固定两位小数。 */
export function signedR(value: number): string {
  const body = `${Math.abs(value).toFixed(2)}R`;
  if (value > 0) {
    return `+${body}`;
  }
  if (value < 0) {
    return `-${body}`;
  }
  return body;
}
