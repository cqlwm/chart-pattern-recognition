/** 关注列表：纯函数解析/切换 + localStorage 持久化。 */

const _STORAGE_KEY = "cpr-arena-followed";

export function parseFollowed(raw: string | null): string[] {
  if (raw === null || raw.length === 0) {
    return [];
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) {
    return [];
  }
  const result: string[] = [];
  for (const item of parsed) {
    if (typeof item !== "string" || item.length === 0) {
      continue;
    }
    if (!result.includes(item)) {
      result.push(item);
    }
  }
  return result;
}

export function serializeFollowed(ids: readonly string[]): string {
  return JSON.stringify(ids);
}

export function toggleFollow(ids: readonly string[], agentId: string): string[] {
  if (ids.includes(agentId)) {
    return ids.filter((id) => id !== agentId);
  }
  return [...ids, agentId];
}

export function loadFollowed(): string[] {
  try {
    return parseFollowed(window.localStorage.getItem(_STORAGE_KEY));
  } catch {
    return [];
  }
}

export function saveFollowed(ids: readonly string[]): void {
  try {
    window.localStorage.setItem(_STORAGE_KEY, serializeFollowed(ids));
  } catch {
    // 隐私模式或存储受限时仅保留内存态
  }
}
