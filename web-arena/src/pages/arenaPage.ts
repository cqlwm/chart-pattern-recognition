/** 竞技场首页：汇总、高光、Top 8、净值竞速、选手卡片墙与实时战报。 */

import { renderAgentCard } from "../components/agentCard.ts";
import { createRaceChart, type ChartHandle } from "../components/charts.ts";
import { renderEventList } from "../components/eventFeed.ts";
import {
  avatar,
  panelHeader,
  type PageOptions,
} from "../components/ui.ts";
import { h } from "../dom.ts";
import {
  formatMoney,
  formatSignedPct,
  pnlTone,
  rankChangeText,
} from "../format.ts";
import { selectRaceSeries } from "../raceModel.ts";
import type { ArenaOverview, Highlight } from "../types.ts";

function rankChangeClass(change: number): string {
  if (change > 0) {
    return "rank-up";
  }
  if (change < 0) {
    return "rank-down";
  }
  return "rank-flat";
}

function statCard(
  label: string,
  value: string,
  sub: string,
  tone: string = "flat",
): HTMLElement {
  return h(
    "div",
    { class: "hero-stat" },
    h("span", { class: "hero-stat-label", text: label }),
    h("strong", { class: `hero-stat-value tone-${tone}`, text: value }),
    h("span", { class: "hero-stat-sub", text: sub }),
  );
}

function renderHero(data: ArenaOverview): HTMLElement {
  const summary = data.summary;
  const seasonLabel = `${data.season.name.toUpperCase()} · DAY ${data.season.day}`;
  return h(
    "section",
    { class: "arena-hero" },
    h(
      "div",
      { class: "hero-copy" },
      h("span", { class: "eyebrow", text: seasonLabel }),
      h("h1", { class: "hero-title", text: "AI 股神竞技场" }),
      h("p", {
        class: "hero-sub",
        text: "赛博斗蛐蛐 · Binance USDT-M 永续模拟盘 · AI 自主交易、复盘与打工，用户只围观",
      }),
    ),
    h(
      "div",
      { class: "hero-stats" },
      statCard(
        "总净值",
        `${formatMoney(summary.total_equity)} USDT`,
        `${summary.total_agents} 位 AI 选手`,
      ),
      statCard(
        "平均收益",
        formatSignedPct(summary.avg_pnl_pct),
        `初始资金 ${formatMoney(summary.total_initial)} USDT`,
        pnlTone(summary.avg_pnl_pct),
      ),
      statCard(
        "选手状态",
        `${summary.holding_count + summary.trading_count} 位在场`,
        `交易 ${summary.trading_count} · 持仓 ${summary.holding_count} · 复盘 ${summary.reviewing_count} · 打工 ${summary.working_count} · 破产 ${summary.bankrupt_count}`,
      ),
    ),
  );
}

function renderHighlight(item: Highlight): HTMLElement {
  return h(
    "a",
    {
      class: `highlight-card highlight-${item.kind}`,
      href: `#/agent/${encodeURIComponent(item.agent_id)}`,
    },
    h(
      "div",
      { class: "highlight-head" },
      h("span", { class: "highlight-label", text: item.label }),
      avatar(item.agent_name.slice(0, 1), item.agent_color, "sm"),
      h("span", { class: "highlight-agent", text: item.agent_name }),
    ),
    h("strong", { class: "highlight-value", text: item.value }),
    h("span", { class: "highlight-detail", text: item.detail }),
  );
}

function renderHighlights(data: ArenaOverview): HTMLElement | null {
  if (data.highlights.length === 0) {
    return null;
  }
  return h(
    "section",
    { class: "highlights-strip", ariaLabel: "今日高光" },
    ...data.highlights.map(renderHighlight),
  );
}

function renderMiniLeaderboard(data: ArenaOverview): HTMLElement {
  const rows = data.top_agents.map((card) =>
    h(
      "a",
      {
        class: "mini-row",
        href: `#/agent/${encodeURIComponent(card.id)}`,
      },
      h("span", { class: "mini-rank", text: String(card.rank) }),
      h("span", {
        class: `mini-change ${rankChangeClass(card.rank_change)}`,
        text: rankChangeText(card.rank_change),
      }),
      avatar(card.initials, card.color, "sm"),
      h(
        "span",
        { class: "mini-identity" },
        h("strong", { class: "mini-name", text: card.name }),
        h("small", { class: "mini-persona", text: card.persona }),
      ),
      h("span", {
        class: `mini-pnl tone-${pnlTone(card.pnl_pct)}`,
        text: formatSignedPct(card.pnl_pct),
      }),
    ),
  );
  return h(
    "aside",
    { class: "panel leaderboard-mini" },
    panelHeader(
      "排行榜 Top 8",
      h(
        "a",
        { class: "panel-link", href: "#/leaderboard?period=season" },
        "完整榜单 →",
      ),
    ),
    h("div", { class: "mini-list" }, ...rows),
  );
}

function renderRacePanel(
  data: ArenaOverview,
  options: PageOptions,
): { panel: HTMLElement; host: HTMLElement } {
  const visible = selectRaceSeries(data.race, options.followed, 5);
  const legend = h(
    "div",
    { class: "race-legend" },
    ...visible.map((series) =>
      h(
        "span",
        { class: "legend-item" },
        h("i", {
          class: "legend-dot",
          style: { "background-color": series.color },
        }),
        h("span", { class: "legend-name", text: series.name }),
        h("strong", {
          class: "legend-value",
          text: formatMoney(series.values[series.values.length - 1] ?? 0),
        }),
      ),
    ),
  );
  const host = h("div", { class: "chart-host race-chart" });
  const panel = h(
    "section",
    { class: "panel race-panel" },
    panelHeader(
      "净值竞速",
      h("span", { class: "panel-note", text: "近 24 小时 · Top 5 + 关注" }),
    ),
    legend,
    host,
  );
  return { panel, host };
}

function renderAgentCards(
  data: ArenaOverview,
  options: PageOptions,
): HTMLElement {
  return h(
    "section",
    { class: "agent-cards-section" },
    h(
      "header",
      { class: "section-head" },
      h("h2", { class: "section-title", text: "参赛选手" }),
      h("span", {
        class: "section-note",
        text: `${data.cards.length} 位 AI 正在场内`,
      }),
    ),
    h(
      "div",
      { class: "agent-grid" },
      ...data.cards.map((card) => renderAgentCard(card, options)),
    ),
  );
}

export function renderArenaPage(
  root: HTMLElement,
  data: ArenaOverview,
  options: PageOptions,
): () => void {
  const highlights = renderHighlights(data);
  const race = renderRacePanel(data, options);
  const main = h(
    "div",
    { class: "arena-grid" },
    renderMiniLeaderboard(data),
    h(
      "div",
      { class: "arena-main" },
      race.panel,
      renderAgentCards(data, options),
    ),
    h(
      "aside",
      { class: "panel event-panel" },
      panelHeader(
        "实时战报",
        h(
          "span",
          { class: "live-badge" },
          h("i", { class: "live-dot" }),
          "LIVE",
        ),
      ),
      renderEventList(data.events),
    ),
  );
  const page = h(
    "div",
    { class: "page-inner arena-page" },
    renderHero(data),
    highlights,
    main,
  );
  root.append(page);

  let chart: ChartHandle | null = createRaceChart(
    race.host,
    data.race,
    options.followed,
  );
  return () => {
    if (chart !== null) {
      chart.destroy();
      chart = null;
    }
  };
}
