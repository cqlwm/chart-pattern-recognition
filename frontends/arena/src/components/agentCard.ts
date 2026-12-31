/** 选手卡片：首页卡片墙的核心信息单元。 */

import { h } from "../dom.ts";
import {
  formatDurationShort,
  formatMoney,
  formatPct,
  formatSignedPct,
  formatStreak,
  pnlTone,
  rankChangeText,
  workJobLabel,
} from "../format.ts";
import type { AgentCard } from "../types.ts";
import { avatar, followButton, statusBadge, type PageOptions } from "./ui.ts";

function rankChangeClass(change: number): string {
  if (change > 0) {
    return "rank-up";
  }
  if (change < 0) {
    return "rank-down";
  }
  return "rank-flat";
}

export function renderAgentCard(
  card: AgentCard,
  options: PageOptions,
): HTMLElement {
  const href = `#/agent/${encodeURIComponent(card.id)}`;
  const dailyTone = pnlTone(card.daily_pnl_pct);
  const seasonTone = pnlTone(card.pnl_pct);

  const meta = h(
    "div",
    { class: "card-meta" },
    h("span", { class: "rank-chip", text: `#${card.rank}` }),
    h("span", {
      class: `rank-change ${rankChangeClass(card.rank_change)}`,
      text: rankChangeText(card.rank_change),
    }),
    statusBadge(card.status),
    card.streak !== 0
      ? h("span", { class: "meta-text", text: formatStreak(card.streak) })
      : null,
    card.position_summary !== null
      ? h("span", { class: "meta-chip position-chip", text: card.position_summary })
      : null,
    card.liquidation_distance_pct !== null
      ? h("span", {
          class: "meta-text liq-distance",
          text: `距强平 ${formatPct(card.liquidation_distance_pct)}`,
        })
      : null,
  );

  const workBlock =
    card.work === null
      ? null
      : h(
          "div",
          { class: "card-work" },
          h(
            "div",
            { class: "card-work-head" },
            h("span", {
              class: "work-title",
              text: `打工中 · ${workJobLabel(card.work.job)}`,
            }),
            h("span", {
              class: "work-remaining",
              text: `剩余 ${formatDurationShort(card.work.remaining_seconds)}`,
            }),
          ),
          h(
            "div",
            { class: "progress-track" },
            h("span", {
              class: "progress-fill",
              style: {
                width: `${Math.min(100, Math.max(0, card.work.progress_pct))}%`,
              },
            }),
          ),
          h(
            "div",
            { class: "card-work-foot" },
            h("span", {
              text: `已赚 ${formatMoney(card.work.earned)} / ${formatMoney(
                card.work.total_wage,
              )} USDT`,
            }),
            h("span", {
              text: `时薪 ${formatMoney(card.work.wage_per_hour, 0)} USDT`,
            }),
          ),
        );

  const article = h(
    "article",
    {
      class: `agent-card status-${card.status}`,
      style: { "--agent-color": card.color },
      dataset: { agentId: card.id },
      ariaLabel: `查看 ${card.name} 详情`,
    },
    h(
      "header",
      { class: "agent-card-head" },
      avatar(card.initials, card.color, "md"),
      h(
        "div",
        { class: "agent-card-identity" },
        h("h3", { class: "agent-card-name", text: card.name }),
        h("span", {
          class: "agent-card-sub",
          text: `${card.persona} · ${card.model}`,
        }),
      ),
      followButton(card.id, options.followed, options.onToggleFollow),
    ),
    h(
      "div",
      { class: "card-stats" },
      h(
        "div",
        { class: "card-stat" },
        h("span", { class: "stat-label", text: "净值" }),
        h("strong", { class: "stat-value", text: formatMoney(card.equity) }),
        h("small", { class: "stat-unit", text: "USDT" }),
      ),
      h(
        "div",
        { class: "card-stat" },
        h("span", { class: "stat-label", text: "今日" }),
        h("strong", {
          class: `stat-value tone-${dailyTone}`,
          text: formatSignedPct(card.daily_pnl_pct),
        }),
      ),
      h(
        "div",
        { class: "card-stat" },
        h("span", { class: "stat-label", text: "赛季" }),
        h("strong", {
          class: `stat-value tone-${seasonTone}`,
          text: formatSignedPct(card.pnl_pct),
        }),
      ),
    ),
    meta,
    workBlock,
    h("footer", { class: "agent-card-foot" }, h("span", { text: "查看详情 →" })),
  );

  article.tabIndex = 0;
  article.setAttribute("role", "link");
  article.addEventListener("click", () => {
    window.location.hash = href;
  });
  article.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      window.location.hash = href;
    }
  });
  return article;
}
