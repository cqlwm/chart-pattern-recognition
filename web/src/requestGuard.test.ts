/** 请求令牌：旧令牌在新请求或作废后失效。 */

import { LatestRequest } from "./requestGuard.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`requestGuard: ${message}`);
  }
}

const requests = new LatestRequest();
const first = requests.next();
assert(requests.isCurrent(first), "新令牌应有效");
const second = requests.next();
assert(!requests.isCurrent(first), "新请求应使旧令牌失效");
assert(requests.isCurrent(second), "最新令牌应有效");
requests.invalidate();
assert(!requests.isCurrent(second), "作废后旧令牌失效");
const third = requests.next();
assert(requests.isCurrent(third), "作废后可开始新请求");

// 初始状态下任意令牌都不有效。
const fresh = new LatestRequest();
assert(!fresh.isCurrent(0), "未开始请求时没有有效令牌");
