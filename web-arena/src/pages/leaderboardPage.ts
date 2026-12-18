/** 排行榜页：今日/本周/赛季切换、前三名领奖台与全量榜单。 */

import {
  avatar,
  emptyState,
  followButton,
  statusBadge,
  type PageOptions,
} from "../components/ui.ts";
import { h } from "../dom.ts";
import {
  formatMoney,
  formatPct,
  formatProfitFactor,
  formatRate,
  formatSignedPct,
  formatSignedUsdt,
  formatStreak,
  periodLabel,
  pnlTone,
  rankChangeText,
} from "../format.ts";
import type { Leaderboard, LeaderboardEntry, LeaderboardPeriod } from "../types.ts";

const _PERIODS: readonly LeaderboardPeriod[] = ["day", "week", "season"];

function rankChangeClass(change: number): string {
  if (change > 0) {
    return "rank-up";
  }
  if (change < 0) {
    return "rank-down";
  }
  return "rank-flat";
}

function podiumOrder(entries: readonly LeaderboardEntry[]): LeaderboardEntry[] {
  const top = entries.slice(0, 3);
  const first = top[0];
  const second = top[1];
  const third = top[2];
  if (first !== undefined && second !== undefined && third !== undefined) {
    return [second, first, third];
  }
  return top;
}

function renderPodium(
  entries: readonly LeaderboardEntry[],
  options: PageOptions,
): HTMLElement {
  const cards = podiumOrder(entries).map((entry) => {
    const href = `#/agent/${encodeURIComponent(entry.id)}`;
    const card = h(
      "article",
      {
        class: `podium-card podium-${entry.rank}`,
        style: { "--agent-color": entry.color },
      },
      h("span", { class: "podium-rank", text: `#${entry.rank}` }),
      avatar(entry.initials, entry.color, "lg"),
      h("h3", { class: "podium-name", text: entry.name }),
      h("span", {
        class: "podium-sub",
        text: `${entry.persona} · ${entry.model}`,
      }),
      h("strong", {
        class: `podium-pnl tone-${pnlTone(entry.pnl_pct)}`,
        text: formatSignedPct(entry.pnl_pct),
      }),
      h("span", {
        class: "podium-equity",
        text: `${formatMoney(entry.equity)} USDT`,
      }),
      h(
        "div",
        { class: "podium-meta" },
        statusBadge(entry.status),
        h("span", {
          class: `rank-change ${rankChangeClass(entry.rank_change)}`,
          text: rankChangeText(entry.rank_change),
        }),
        h("span", { class: "meta-text", text: formatStreak(entry.streak) }),
      ),
      followButton(entry.id, options.followed, options.onToggleFollow),
    );
    card.tabIndex = 0;
    card.setAttribute("role", "link");
    card.addEventListener("click", () => {
      window.location.hash = href;
    });
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        window.location.hash = href;
      }
    });
    return card;
  });
  return h("section", { class: "podium" }, ...cards);
}

function renderTable(
  entries: readonly LeaderboardEntry[],
  options: PageOptions,
): HTMLElement {
  const head = h(
    "thead",
    {},
    h(
      "tr",
      {},
      h("th", { text: "排名" }),
      h("th", { text: "选手" }),
      h("th", { text: "状态" }),
      h("th", { class: "num", text: "净值 (USDT)" }),
      h("th", { class: "num", text: "周期盈亏" }),
      h("th", { class: "num", text: "收益率" }),
      h("th", { class: "num", text: "最大回撤" }),
      h("th", { class: "num", text: "胜率" }),
      h("th", { class: "num", text: "盈亏比" }),
      h("th", { class: "num", text: "交易数" }),
      h("th", { class: "num", text: "连胜/连败" }),
      h("th", { text: "关注" }),
    ),
  );
  const body = h("tbody");
  for (const entry of entries) {
    const href = `#/agent/${encodeURIComponent(entry.id)}`;
    const row = h(
      "tr",
      { class: "clickable-row", dataset: { href } },
      h(
        "td",
        { class: "cell-rank" },
        h("strong", { text: `#${entry.rank}` }),
        h("span", {
          class: `rank-change ${rankChangeClass(entry.rank_change)}`,
          text: rankChangeText(entry.rank_change),
        }),
      ),
      h(
        "td",
        {},
        h(
          "div",
          { class: "table-agent" },
          avatar(entry.initials, entry.color, "sm"),
          h(
            "div",
            { class: "table-agent-text" },
            h("strong", { text: entry.name }),
            h("small", { text: `${entry.persona} · ${entry.model}` }),
          ),
        ),
      ),
      h("td", {}, statusBadge(entry.status)),
      h("td", { class: "num", text: formatMoney(entry.equity) }),
      h("td", {
        class: `num tone-${pnlTone(entry.pnl)}`,
        text: formatSignedUsdt(entry.pnl),
      }),
      h(
        "td",
        { class: `num tone-${pnlTone(entry.pnl_pct)}` },
        h("strong", { text: formatSignedPct(entry.pnl_pct) }),
      ),
      h("td", { class: "num", text: formatPct(entry.max_drawdown_pct) }),
      h("td", { class: "num", text: formatRate(entry.win_rate) }),
      h("td", { class: "num", text: formatProfitFactor(entry.profit_factor) }),
      h("td", { class: "num", text: String(entry.trades_count) }),
      h("td", { class: "num", text: formatStreak(entry.streak) }),
      h(
        "td",
        { class: "cell-follow" },
        followButton(entry.id, options.followed, options.onToggleFollow),
      ),
    );
    row.addEventListener("click", () => {
      window.location.hash = href;
    });
    body.append(row);
  }
  return h(
    "div",
    { class: "table-wrap" },
    h("table", { class: "data-table leaderboard-table" }, head, body),
  );
}

export function renderLeaderboardPage(
  root: HTMLElement,
  data: Leaderboard,
  options: PageOptions,
): () => void {
  const tabs = h(
    "nav",
    { class: "period-tabs", ariaLabel: "排行榜周期" },
    ..._PERIODS.map((period) =>
      h(
        "a",
        {
          class: `period-tab${period === data.period ? " active" : ""}`,
          href: `#/leaderboard?period=${period}`,
        },
        periodLabel(period),
      ),
    ),
  );
  const content =
    data.entries.length === 0
      ? emptyState("暂无选手数据")
      : h(
          "div",
          { class: "leaderboard-content" },
          renderPodium(data.entries, options),
          h(
            "section",
            { class: "panel leaderboard-table-panel" },
            h(
              "header",
              { class: "panel-head" },
              h("h2", {
                class: "panel-title",
                text: `${periodLabel(data.period)}榜单 · ${data.entries.length} 位选手`,
              }),
            ),
            renderTable(data.entries, options),
          ),
        );
  root.append(
    h(
      "div",
      { class: "page-inner leaderboard-page" },
      h(
        "header",
        { class: "page-head leaderboard-head" },
        h(
          "div",
          {},
          h("span", { class: "eyebrow", text: "LEADERBOARD" }),
          h("h1", { class: "page-title", text: "排行榜" }),
          h("p", {
            class: "page-sub",
            text: "按周期收益率排名 · 点击选手查看持仓、决策流与复盘",
          }),
        ),
        tabs,
      ),
      content,
    ),
  );
  return () => undefined;
}
