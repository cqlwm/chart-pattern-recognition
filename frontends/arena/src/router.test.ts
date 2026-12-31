/** Hash 路由解析与生成测试。 */

import { parseRoute, routeHref } from "./router.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`router: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

assertEqual(parseRoute("").name, "arena", "空 hash 回首页");
assertEqual(parseRoute("#/").name, "arena", "根 hash 回首页");
assertEqual(parseRoute("#/unknown").name, "arena", "未知路由回首页");

const leaderboard = parseRoute("#/leaderboard?period=day");
assertEqual(leaderboard.name, "leaderboard", "排行榜路由");
assert(
  leaderboard.name === "leaderboard" && leaderboard.period === "day",
  "解析 day 周期",
);

const defaultLeaderboard = parseRoute("#/leaderboard");
assert(
  defaultLeaderboard.name === "leaderboard" &&
    defaultLeaderboard.period === "season",
  "默认赛季周期",
);

const invalidPeriod = parseRoute("#/leaderboard?period=month");
assert(
  invalidPeriod.name === "leaderboard" && invalidPeriod.period === "season",
  "非法周期回退赛季",
);

const agent = parseRoute("#/agent/agent_01");
assertEqual(agent.name, "agent", "选手详情路由");
assert(
  agent.name === "agent" && agent.agentId === "agent_01",
  "解析选手 id",
);

const encoded = parseRoute("#/agent/agent%20one");
assert(
  encoded.name === "agent" && encoded.agentId === "agent one",
  "解码选手 id",
);

assertEqual(parseRoute("#/agent/").name, "arena", "空选手 id 回首页");
assertEqual(parseRoute("#/config").name, "config", "配置页路由");
assertEqual(routeHref({ name: "arena" }), "#/", "首页链接");
assertEqual(
  routeHref({ name: "leaderboard", period: "season" }),
  "#/leaderboard?period=season",
  "排行榜链接",
);
assertEqual(
  routeHref({ name: "agent", agentId: "agent_01" }),
  "#/agent/agent_01",
  "选手详情链接",
);
assertEqual(routeHref({ name: "config" }), "#/config", "配置页链接");

console.log("router.test.ts 通过");
