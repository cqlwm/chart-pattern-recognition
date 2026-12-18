/** Hash 路由：首页、排行榜（周期）、选手详情与配置页。 */

import type { LeaderboardPeriod } from "./types.ts";

export type Route =
  | { name: "arena" }
  | { name: "leaderboard"; period: LeaderboardPeriod }
  | { name: "agent"; agentId: string }
  | { name: "config" };

const _PERIODS: readonly LeaderboardPeriod[] = ["day", "week", "season"];

function isPeriod(value: string): value is LeaderboardPeriod {
  return ( _PERIODS as readonly string[]).includes(value);
}

export function parseRoute(hash: string): Route {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  const [pathPart, queryPart = ""] = raw.split("?");
  const path = pathPart ?? "";
  const segments = path.split("/").filter((segment) => segment.length > 0);

  if (segments.length === 0) {
    return { name: "arena" };
  }
  if (segments[0] === "leaderboard") {
    const params = new URLSearchParams(queryPart);
    const requested = params.get("period") ?? "";
    const period = isPeriod(requested) ? requested : "season";
    return { name: "leaderboard", period };
  }
  if (segments[0] === "agent" && segments.length >= 2) {
    const agentId = decodeURIComponent(segments[1] ?? "");
    if (agentId.length > 0) {
      return { name: "agent", agentId };
    }
    return { name: "arena" };
  }
  if (segments[0] === "config") {
    return { name: "config" };
  }
  return { name: "arena" };
}

export function routeHref(route: Route): string {
  if (route.name === "leaderboard") {
    return `#/leaderboard?period=${route.period}`;
  }
  if (route.name === "agent") {
    return `#/agent/${encodeURIComponent(route.agentId)}`;
  }
  if (route.name === "config") {
    return "#/config";
  }
  return "#/";
}
