/** 自动刷新间隔偏好：默认 30 秒、保存后读回、非法值回退默认。 */

import {
  DEFAULT_AUTO_REFRESH_SECONDS,
  loadAutoRefreshInterval,
  saveAutoRefreshInterval,
} from "./prefs.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`autoRefreshPrefs: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const store = new Map<string, string>();
const fakeStorage = {
  get length(): number {
    return store.size;
  },
  key(index: number): string | null {
    return [...store.keys()][index] ?? null;
  },
  getItem(key: string): string | null {
    return store.get(key) ?? null;
  },
  setItem(key: string, value: string): void {
    store.set(key, value);
  },
  removeItem(key: string): void {
    store.delete(key);
  },
};
Object.defineProperty(globalThis, "window", {
  value: { localStorage: fakeStorage },
  configurable: true,
});

assertEqual(
  loadAutoRefreshInterval(),
  DEFAULT_AUTO_REFRESH_SECONDS,
  "未保存时默认 30 秒",
);
assertEqual(DEFAULT_AUTO_REFRESH_SECONDS, 30, "默认间隔应为 30 秒");

saveAutoRefreshInterval(60);
assertEqual(loadAutoRefreshInterval(), 60, "保存 60 秒后可读回");

saveAutoRefreshInterval(0);
assertEqual(loadAutoRefreshInterval(), 0, "保存不刷新后可读回");

for (const invalid of ["15", "30", "true", "null", "{}"]) {
  store.set("cpr.auto-refresh.v2", invalid);
  assertEqual(
    loadAutoRefreshInterval(),
    DEFAULT_AUTO_REFRESH_SECONDS,
    `非法值 ${invalid} 回退默认 30 秒`,
  );
}

fakeStorage.setItem = () => {
  throw new Error("quota");
};
let threw = false;
try {
  saveAutoRefreshInterval(30);
} catch {
  threw = true;
}
assertEqual(threw, false, "存储写入失败时静默降级不抛错");