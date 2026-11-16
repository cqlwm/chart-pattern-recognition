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
