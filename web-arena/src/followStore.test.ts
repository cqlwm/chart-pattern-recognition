/** 关注列表纯函数测试：解析、序列化与切换。 */

import {
  parseFollowed,
  serializeFollowed,
  toggleFollow,
} from "./followStore.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`followStore: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

assertEqual(parseFollowed(null).length, 0, "空值返回空列表");
assertEqual(parseFollowed("not-json").length, 0, "非法 JSON 返回空列表");
assertEqual(parseFollowed('{"a":1}').length, 0, "非数组返回空列表");
assertEqual(
  parseFollowed('["agent_01", 2, "agent_02", ""]').join(","),
  "agent_01,agent_02",
  "过滤非字符串与空串",
);
assertEqual(
  parseFollowed('["agent_01","agent_01"]').join(","),
  "agent_01",
  "去重",
);
assertEqual(
  serializeFollowed(["agent_01", "agent_02"]),
  '["agent_01","agent_02"]',
  "序列化",
);
assertEqual(
  toggleFollow(["agent_01"], "agent_02").join(","),
  "agent_01,agent_02",
  "追加关注",
);
assertEqual(
  toggleFollow(["agent_01", "agent_02"], "agent_01").join(","),
  "agent_02",
  "取消关注",
);
assertEqual(toggleFollow([], "agent_01").join(","), "agent_01", "空列表添加");

console.log("followStore.test.ts 通过");
