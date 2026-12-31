/**
 * 统一 HTTP 请求层：JSON 解析、错误提取与 JSON 写请求。
 */

import { postJson, putJson, requestJson } from "./api.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`api: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

async function withFetch<T>(
  fake: typeof fetch,
  run: () => Promise<T>,
): Promise<T> {
  const original = globalThis.fetch;
  globalThis.fetch = fake;
  try {
    return await run();
  } finally {
    globalThis.fetch = original;
  }
}

await withFetch(
  async () => new Response(JSON.stringify({ ok: true }), { status: 200 }),
  async () => {
    const payload = await requestJson<{ ok: boolean }>("/api/ping");
    assertEqual(payload.ok, true, "成功响应应返回解析后的 JSON");
  },
);

await withFetch(
  async () =>
    new Response(JSON.stringify({ detail: "参数错误" }), { status: 422 }),
  async () => {
    let message = "";
    try {
      await requestJson("/api/ping");
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    assertEqual(message, "参数错误", "失败响应应抛出 detail 文案");
  },
);

await withFetch(
  async () => new Response("not json", { status: 500 }),
  async () => {
    let message = "";
    try {
      await requestJson("/api/ping");
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    assertEqual(message, "请求失败（HTTP 500）", "非 JSON 错误体应回退到状态码文案");
  },
);

let captured: { input: string; init: RequestInit | undefined } | null = null;
await withFetch(
  async (input, init) => {
    captured = { input: String(input), init };
    return new Response(JSON.stringify({ id: 1 }), { status: 200 });
  },
  async () => {
    const payload = await postJson<{ id: number }>("/api/items", { name: "x" });
    assertEqual(payload.id, 1, "postJson 应返回解析后的 JSON");
  },
);
assert(captured !== null, "postJson 应调用 fetch");
if (captured !== null) {
  const request = captured as { input: string; init: RequestInit | undefined };
  assertEqual(request.input, "/api/items", "postJson 应透传 URL");
  assertEqual(request.init?.method, "POST", "postJson 应使用 POST");
  assertEqual(request.init?.body, JSON.stringify({ name: "x" }), "postJson 应序列化请求体");
  const headers = request.init?.headers as Record<string, string>;
  assertEqual(headers["content-type"], "application/json", "postJson 应设置 JSON Content-Type");
}

let putMethod = "";
await withFetch(
  async (_input, init) => {
    putMethod = init?.method ?? "";
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  },
  async () => {
    await putJson("/api/items/1", { favorite: true });
  },
);
assertEqual(putMethod, "PUT", "putJson 应使用 PUT");
