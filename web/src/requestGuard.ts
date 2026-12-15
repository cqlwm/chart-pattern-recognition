/** 单序列异步请求令牌：新请求发出或主动作废后，旧响应不再视为最新。 */

export class LatestRequest {
  private sequence = 0;

  /** 开始一次新请求，返回令牌并使更早的令牌失效。 */
  next(): number {
    this.sequence += 1;
    return this.sequence;
  }

  /** 主动作废所有进行中的请求（例如切换模式或重新加载）。 */
  invalidate(): void {
    this.sequence += 1;
  }

  isCurrent(token: number): boolean {
    return token > 0 && token === this.sequence;
  }
}
