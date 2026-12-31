/** 竞技场独立前端入口：外壳、hash 路由、关注状态、观赛页面与配置页。 */

import "./style.css";

import {
  fetchAgent,
  fetchArenaConfig,
  fetchLeaderboard,
  fetchOverview,
} from "./api.ts";
import type { PageOptions } from "./components/ui.ts";
import { clear, h } from "./dom.ts";
import { loadFollowed, saveFollowed, toggleFollow } from "./followStore.ts";
import { formatCountdown, secondsUntil } from "./format.ts";
import { renderAgentPage } from "./pages/agentPage.ts";
import { renderArenaPage } from "./pages/arenaPage.ts";
import { renderConfigPage } from "./pages/configPage.ts";
import { renderLeaderboardPage } from "./pages/leaderboardPage.ts";
import { parseRoute, type Route } from "./router.ts";
import type {
  AgentDetail,
  ArenaConfig,
  ArenaOverview,
  Leaderboard,
} from "./types.ts";

type PagePayload = ArenaOverview | AgentDetail | Leaderboard | ArenaConfig;

interface CachedPage {
  route: Route;
  payload: PagePayload;
}

const app = document.querySelector<HTMLDivElement>("#app");
if (app === null) {
  throw new Error("页面缺少 #app 容器");
}
app.replaceChildren();

const navLinks = new Map<string, HTMLAnchorElement>();

function navLink(
  routeName: "arena" | "leaderboard" | "config",
  label: string,
  href: string,
): HTMLAnchorElement {
  const link = h("a", { class: "topnav-link", href }, label);
  link.dataset.route = routeName;
  navLinks.set(routeName, link);
  return link;
}

const tickEl = h("strong", { class: "tick-countdown", text: "00:00" });
const topbar = h(
  "header",
  { class: "topbar" },
  h(
    "a",
    { class: "brand", href: "#/" },
    h("span", { class: "brand-mark", text: "ARENA" }),
    h(
      "span",
      { class: "brand-text" },
      h("strong", { class: "brand-title", text: "AI 股神竞技场" }),
      h("small", { class: "brand-sub", text: "赛博斗蛐蛐" }),
    ),
  ),
  h(
    "nav",
    { class: "topnav", ariaLabel: "主导航" },
    navLink("arena", "竞技场", "#/"),
    navLink("leaderboard", "排行榜", "#/leaderboard?period=season"),
    navLink("config", "配置", "#/config"),
  ),
  h(
    "div",
    { class: "topbar-right" },
    h("span", { class: "live-pill" }, h("i", { class: "live-dot" }), "LIVE"),
    h("span", { class: "tick-box" }, "下一 tick ", tickEl),
    h("span", { class: "readonly-pill", text: "只读观赛" }),
  ),
);
const pageRoot = h("main", { class: "page", id: "page" });
app.append(topbar, pageRoot);

function updateTick(): void {
  const nowMs = Date.now();
  const nextTickTs = (Math.floor(nowMs / 60_000) + 1) * 60;
  tickEl.textContent = formatCountdown(secondsUntil(nextTickTs, nowMs));
}
updateTick();
window.setInterval(updateTick, 500);

let followedList = loadFollowed();
let followedSet = new Set(followedList);

let cached: CachedPage | null = null;
let currentRoute: Route = parseRoute(window.location.hash);
let currentCleanup: (() => void) | null = null;
let currentAbort: AbortController | null = null;
let renderVersion = 0;

function currentOptions(): PageOptions {
  return {
    followed: followedSet,
    onToggleFollow: (agentId: string) => {
      followedList = toggleFollow(followedList, agentId);
      followedSet = new Set(followedList);
      saveFollowed(followedList);
      rerenderCurrentPage();
    },
  };
}

function isOverview(payload: PagePayload): payload is ArenaOverview {
  return "summary" in payload && "race" in payload;
}

function isLeaderboard(payload: PagePayload): payload is Leaderboard {
  return "entries" in payload && "period" in payload;
}

function isAgentDetail(payload: PagePayload): payload is AgentDetail {
  return "profile" in payload;
}

function isArenaConfig(payload: PagePayload): payload is ArenaConfig {
  return "providers" in payload && "engine" in payload;
}

function sameRoute(left: Route, right: Route): boolean {
  if (left.name !== right.name) {
    return false;
  }
  if (left.name === "leaderboard" && right.name === "leaderboard") {
    return left.period === right.period;
  }
  if (left.name === "agent" && right.name === "agent") {
    return left.agentId === right.agentId;
  }
  return true;
}

function updateNav(route: Route): void {
  for (const [name, link] of navLinks) {
    link.classList.toggle("active", name === route.name);
  }
}

function cleanupCurrent(): void {
  if (currentCleanup !== null) {
    currentCleanup();
    currentCleanup = null;
  }
}

function showLoading(route: Route): void {
  cleanupCurrent();
  clear(pageRoot);
  updateNav(route);
  pageRoot.append(
    h(
      "div",
      { class: "page-inner" },
      h(
        "div",
        { class: "loading-panel" },
        h("span", { class: "spinner", ariaLabel: "加载中" }),
        h("p", { class: "loading-text", text: "正在接入竞技场…" }),
      ),
    ),
  );
}

function renderError(route: Route, message: string): void {
  cleanupCurrent();
  clear(pageRoot);
  updateNav(route);
  const retry = h("button", {
    class: "primary-btn",
    type: "button",
    text: "重试",
  });
  retry.addEventListener("click", () => {
    void loadRoute(route, true);
  });
  pageRoot.append(
    h(
      "div",
      { class: "page-inner" },
      h(
        "div",
        { class: "error-panel" },
        h("h2", { class: "error-title", text: "加载失败" }),
        h("p", { class: "error-message", text: message }),
        retry,
      ),
    ),
  );
}

function renderCurrent(
  route: Route,
  payload: PagePayload,
  version: number,
): void {
  if (version !== renderVersion) {
    return;
  }
  cleanupCurrent();
  clear(pageRoot);
  updateNav(route);
  currentRoute = route;
  const options = currentOptions();
  try {
    if (route.name === "arena" && isOverview(payload)) {
      currentCleanup = renderArenaPage(pageRoot, payload, options);
    } else if (route.name === "leaderboard" && isLeaderboard(payload)) {
      currentCleanup = renderLeaderboardPage(pageRoot, payload, options);
    } else if (route.name === "agent" && isAgentDetail(payload)) {
      currentCleanup = renderAgentPage(pageRoot, payload, options);
    } else if (route.name === "config" && isArenaConfig(payload)) {
      currentCleanup = renderConfigPage(pageRoot, payload, {
        onReload: () => {
          if (parseRoute(window.location.hash).name === "config") {
            void loadRoute({ name: "config" }, true);
          }
        },
      });
    } else {
      renderError(route, "响应数据与页面类型不匹配");
    }
  } catch (error) {
    const message = error instanceof Error ? error.message : "页面渲染失败";
    renderError(route, message);
  }
}

async function loadRoute(route: Route, force = true): Promise<void> {
  if (currentAbort !== null) {
    currentAbort.abort();
  }
  const controller = new AbortController();
  currentAbort = controller;
  const version = ++renderVersion;
  if (!force && cached !== null && sameRoute(cached.route, route)) {
    renderCurrent(route, cached.payload, version);
    return;
  }
  showLoading(route);
  try {
    let payload: PagePayload;
    if (route.name === "arena") {
      payload = await fetchOverview(controller.signal);
    } else if (route.name === "leaderboard") {
      payload = await fetchLeaderboard(route.period, controller.signal);
    } else if (route.name === "config") {
      payload = await fetchArenaConfig(controller.signal);
    } else {
      payload = await fetchAgent(route.agentId, controller.signal);
    }
    if (controller.signal.aborted || version !== renderVersion) {
      return;
    }
    cached = { route, payload };
    renderCurrent(route, payload, version);
  } catch (error) {
    if (controller.signal.aborted || version !== renderVersion) {
      return;
    }
    const message = error instanceof Error ? error.message : "未知错误";
    renderError(route, message);
  }
}

function rerenderCurrentPage(): void {
  const route = parseRoute(window.location.hash);
  if (cached === null || !sameRoute(cached.route, route)) {
    return;
  }
  renderCurrent(route, cached.payload, renderVersion);
}

window.addEventListener("hashchange", () => {
  const route = parseRoute(window.location.hash);
  if (!sameRoute(route, currentRoute)) {
    void loadRoute(route);
  }
});

void loadRoute(currentRoute);
