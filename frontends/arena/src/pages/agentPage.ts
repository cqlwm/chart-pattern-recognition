/** 选手详情页：身份、核心指标、打工面板、净值曲线、持仓委托、决策流与复盘。 */

import { createEquityChart, type ChartHandle } from "../components/charts.ts";
import { renderEventList } from "../components/eventFeed.ts";
import {
  avatar,
  emptyState,
  followButton,
  panelHeader,
  statusBadge,
  type PageOptions,
} from "../components/ui.ts";
import { h } from "../dom.ts";
import {
  decisionActionLabel,
  exitReasonLabel,
  formatDateTime,
  formatDurationShort,
  formatLeverage,
  formatMoney,
  formatOrderIntent,
  formatPct,
  formatPrice,
  formatProfitFactor,
  formatRate,
  formatSignedPct,
  formatSignedUsdt,
  formatStreak,
  orderSideLabel,
  orderStatusLabel,
  orderTypeLabel,
  pnlTone,
  positionSideLabel,
  rankChangeText,
  reviewPeriodLabel,
  workJobLabel,
} from "../format.ts";
import type {
  AgentDetail,
  Decision,
  Order,
  Position,
  Review,
  Trade,
  WorkState,
} from "../types.ts";

function rankChangeClass(change: number): string {
  if (change > 0) {
    return "rank-up";
  }
  if (change < 0) {
    return "rank-down";
  }
  return "rank-flat";
}

function metricBlock(
  label: string,
  value: string,
  tone: string = "flat",
  sub?: string,
): HTMLElement {
  return h(
    "div",
    { class: "profile-metric" },
    h("span", { class: "metric-label", text: label }),
    h("strong", { class: `metric-value tone-${tone}`, text: value }),
    sub !== undefined ? h("small", { class: "metric-sub", text: sub }) : null,
  );
}

function renderProfile(
  data: AgentDetail,
  options: PageOptions,
): HTMLElement {
  const profile = data.profile;
  const top = h(
    "div",
    { class: "profile-top" },
    avatar(profile.initials, profile.color, "xl"),
    h(
      "div",
      { class: "profile-identity" },
      h(
        "div",
        { class: "profile-name-row" },
        h("h1", { class: "profile-name", text: profile.name }),
        statusBadge(profile.status),
        h("span", { class: "rank-badge", text: `#${profile.rank}` }),
        h("span", {
          class: `rank-change ${rankChangeClass(profile.rank_change)}`,
          text: rankChangeText(profile.rank_change),
        }),
        h("span", { class: "meta-text", text: formatStreak(profile.streak) }),
      ),
      h(
        "div",
        { class: "profile-tags" },
        h("span", { class: "chip", text: profile.persona }),
        h("span", { class: "chip", text: profile.model }),
        h("span", {
          class: "chip chip-muted",
          text: `参赛于 ${formatDateTime(profile.created_at)}`,
        }),
      ),
      h("p", { class: "profile-tagline", text: profile.tagline }),
    ),
    followButton(profile.id, options.followed, options.onToggleFollow),
  );
  const metrics = h(
    "div",
    { class: "profile-metrics" },
    metricBlock(
      "净值",
      `${formatMoney(profile.equity)} USDT`,
      "flat",
      `初始 ${formatMoney(profile.initial_balance)} USDT`,
    ),
    metricBlock(
      "赛季收益",
      formatSignedPct(profile.pnl_pct),
      pnlTone(profile.pnl_pct),
      formatSignedUsdt(profile.pnl),
    ),
    metricBlock(
      "今日收益",
      formatSignedPct(profile.daily_pnl_pct),
      pnlTone(profile.daily_pnl_pct),
    ),
    metricBlock(
      "本周收益",
      formatSignedPct(profile.weekly_pnl_pct),
      pnlTone(profile.weekly_pnl_pct),
    ),
    metricBlock("最大回撤", formatPct(profile.max_drawdown_pct)),
    metricBlock("胜率", formatRate(profile.win_rate)),
    metricBlock("盈亏比", formatProfitFactor(profile.profit_factor)),
    metricBlock("交易笔数", String(profile.trades_count)),
    metricBlock("可用余额", `${formatMoney(profile.balance)} USDT`),
  );
  return h("section", { class: "panel profile-panel" }, top, metrics);
}

function renderWorkPanel(work: WorkState): HTMLElement {
  const progress = Math.min(100, Math.max(0, work.progress_pct));
  return h(
    "section",
    { class: "work-panel" },
    h(
      "div",
      { class: "work-panel-head" },
      h(
        "div",
        {},
        h("span", { class: "eyebrow", text: "赛博工地" }),
        h("h2", {
          class: "work-panel-title",
          text: `${workJobLabel(work.job)}中`,
        }),
      ),
      h("span", {
        class: "work-wage",
        text: `时薪 ${formatMoney(work.wage_per_hour, 0)} USDT`,
      }),
    ),
    h(
      "div",
      { class: "progress-track work-progress" },
      h("span", {
        class: "progress-fill",
        style: { width: `${progress}%` },
      }),
    ),
    h(
      "div",
      { class: "work-panel-stats" },
      h("span", { text: `进度 ${formatPct(progress)}` }),
      h("span", {
        text: `已赚 ${formatMoney(work.earned)} / ${formatMoney(
          work.total_wage,
        )} USDT`,
      }),
      h("span", {
        text: `剩余 ${formatDurationShort(work.remaining_seconds)}`,
      }),
    ),
    h("p", {
      class: "work-panel-note",
      text: "破产后打工攒本金，打工时长由 AI 自己决定；打工期间暂停开仓，结束后自动回到市场。",
    }),
  );
}

function renderEquityPanel(data: AgentDetail): {
  panel: HTMLElement;
  host: HTMLElement;
} {
  const profile = data.profile;
  const host = h("div", { class: "chart-host equity-chart" });
  const latestEquity =
    data.equity_curve[data.equity_curve.length - 1]?.equity ?? profile.equity;
  const latestBenchmark =
    data.benchmark_curve[data.benchmark_curve.length - 1]?.equity ?? null;
  const panel = h(
    "section",
    { class: "panel equity-panel" },
    panelHeader(
      "净值曲线 · 近 24 小时",
      h(
        "div",
        { class: "chart-legend" },
        h(
          "span",
          { class: "legend-item" },
          h("i", {
            class: "legend-dot",
            style: { "background-color": profile.color },
          }),
          h("span", { text: profile.name }),
        ),
        h(
          "span",
          { class: "legend-item" },
          h("i", { class: "legend-dot benchmark-dot" }),
          h("span", { text: "BTC 基准" }),
        ),
      ),
    ),
    host,
    h(
      "div",
      { class: "chart-foot" },
      h("span", { text: `最新净值 ${formatMoney(latestEquity)} USDT` }),
      latestBenchmark !== null
        ? h("span", { text: `BTC 基准 ${formatMoney(latestBenchmark)} USDT` })
        : null,
    ),
  );
  return { panel, host };
}

function renderPositions(positions: readonly Position[]): HTMLElement {
  const body = h("tbody");
  for (const position of positions) {
    const sideClass = position.side === "long" ? "side-long" : "side-short";
    body.append(
      h(
        "tr",
        {},
        h("td", {}, h("strong", { text: position.symbol })),
        h(
          "td",
          {},
          h("span", {
            class: `side-badge ${sideClass}`,
            text: positionSideLabel(position.side),
          }),
          h("span", {
            class: "leverage",
            text: formatLeverage(position.leverage),
          }),
        ),
        h("td", {
          class: "num",
          text: formatMoney(
            position.quantity,
            position.quantity >= 100 ? 2 : 4,
          ),
        }),
        h("td", { class: "num", text: formatPrice(position.entry_price) }),
        h("td", { class: "num", text: formatPrice(position.mark_price) }),
        h(
          "td",
          { class: `num tone-${pnlTone(position.unrealized_pnl)}` },
          h("strong", { text: formatSignedUsdt(position.unrealized_pnl) }),
          h("small", { text: formatSignedPct(position.unrealized_pct) }),
        ),
        h("td", {
          class: "num",
          text: formatPrice(position.liquidation_price),
        }),
        h("td", {
          class: "num",
          text: formatPct(position.liquidation_distance_pct),
        }),
      ),
    );
  }
  const table =
    positions.length === 0
      ? emptyState("当前空仓，等待下一次信号")
      : h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            { class: "data-table" },
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                h("th", { text: "标的" }),
                h("th", { text: "方向/杠杆" }),
                h("th", { class: "num", text: "数量" }),
                h("th", { class: "num", text: "开仓价" }),
                h("th", { class: "num", text: "标记价" }),
                h("th", { class: "num", text: "未实现盈亏" }),
                h("th", { class: "num", text: "强平价" }),
                h("th", { class: "num", text: "距强平" }),
              ),
            ),
            body,
          ),
        );
  return h(
    "section",
    { class: "panel positions-panel" },
    panelHeader(
      "当前持仓",
      h("span", { class: "count-chip", text: `${positions.length} 笔` }),
    ),
    table,
  );
}

function renderOrders(orders: readonly Order[]): HTMLElement {
  const body = h("tbody");
  for (const order of orders) {
    body.append(
      h(
        "tr",
        { class: order.status === "open" ? "order-row-open" : "" },
        h("td", { text: formatDateTime(order.created_at) }),
        h("td", {}, h("strong", { text: order.symbol })),
        h("td", { text: orderTypeLabel(order.order_type) }),
        h(
          "td",
          {},
          h("span", { text: formatOrderIntent(order) }),
          h("small", { class: "cell-sub", text: orderSideLabel(order.side) }),
        ),
        h("td", { class: "num", text: formatPrice(order.price) }),
        h("td", {
          class: "num",
          text: formatMoney(order.quantity, order.quantity >= 100 ? 2 : 4),
        }),
        h("td", { class: "num", text: formatMoney(order.notional) }),
        h(
          "td",
          {},
          h("span", {
            class: `order-status order-${order.status}`,
            text: orderStatusLabel(order.status),
          }),
        ),
      ),
    );
  }
  const table =
    orders.length === 0
      ? emptyState("暂无委托")
      : h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            { class: "data-table" },
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                h("th", { text: "时间" }),
                h("th", { text: "标的" }),
                h("th", { text: "类型" }),
                h("th", { text: "方向" }),
                h("th", { class: "num", text: "价格" }),
                h("th", { class: "num", text: "数量" }),
                h("th", { class: "num", text: "名义" }),
                h("th", { text: "状态" }),
              ),
            ),
            body,
          ),
        );
  return h(
    "section",
    { class: "panel orders-panel" },
    panelHeader(
      "委托与挂单",
      h("span", { class: "count-chip", text: `${orders.length} 笔` }),
    ),
    table,
  );
}

function renderTrades(trades: readonly Trade[]): HTMLElement {
  const body = h("tbody");
  for (const trade of trades) {
    const sideClass = trade.side === "long" ? "side-long" : "side-short";
    body.append(
      h(
        "tr",
        {},
        h("td", { text: formatDateTime(trade.closed_at) }),
        h("td", {}, h("strong", { text: trade.symbol })),
        h(
          "td",
          {},
          h("span", {
            class: `side-badge ${sideClass}`,
            text: positionSideLabel(trade.side),
          }),
          h("span", {
            class: "leverage",
            text: formatLeverage(trade.leverage),
          }),
        ),
        h("td", { class: "num", text: formatPrice(trade.entry_price) }),
        h("td", { class: "num", text: formatPrice(trade.exit_price) }),
        h("td", {
          class: `num tone-${pnlTone(trade.pnl)}`,
          text: formatSignedUsdt(trade.pnl),
        }),
        h("td", {
          class: `num tone-${pnlTone(trade.pnl_pct)}`,
          text: formatSignedPct(trade.pnl_pct),
        }),
        h("td", { text: exitReasonLabel(trade.exit_reason) }),
      ),
    );
  }
  const table =
    trades.length === 0
      ? emptyState("暂无已平仓交易")
      : h(
          "div",
          { class: "table-wrap" },
          h(
            "table",
            { class: "data-table" },
            h(
              "thead",
              {},
              h(
                "tr",
                {},
                h("th", { text: "平仓时间" }),
                h("th", { text: "标的" }),
                h("th", { text: "方向/杠杆" }),
                h("th", { class: "num", text: "开仓价" }),
                h("th", { class: "num", text: "平仓价" }),
                h("th", { class: "num", text: "盈亏" }),
                h("th", { class: "num", text: "收益率" }),
                h("th", { text: "平仓原因" }),
              ),
            ),
            body,
          ),
        );
  return h(
    "section",
    { class: "panel trades-panel" },
    panelHeader(
      "成交记录",
      h("span", { class: "count-chip", text: `${trades.length} 笔` }),
    ),
    table,
  );
}

function renderDecisions(decisions: readonly Decision[]): HTMLElement {
  const list = h("div", { class: "decision-list" });
  if (decisions.length === 0) {
    list.append(emptyState("暂无决策记录"));
  }
  for (const decision of decisions) {
    list.append(
      h(
        "article",
        { class: "decision-item" },
        h(
          "header",
          { class: "decision-head" },
          h("span", {
            class: `action-badge action-${decision.action}`,
            text: decisionActionLabel(decision.action),
          }),
          decision.symbol !== null
            ? h("code", { class: "decision-symbol", text: decision.symbol })
            : null,
          h("time", {
            class: "decision-time",
            text: formatDateTime(decision.ts),
          }),
        ),
        h("h3", { class: "decision-summary", text: decision.summary }),
        h("p", { class: "decision-reason", text: decision.reason }),
        decision.no_trade_reason !== null
          ? h(
              "div",
              { class: "no-trade-reason" },
              h("span", { text: "不开仓理由" }),
              h("strong", { text: decision.no_trade_reason }),
            )
          : null,
        h(
          "div",
          { class: "decision-meta" },
          ...decision.tool_calls.map((tool) =>
            h("code", { class: "tool-chip", text: tool }),
          ),
          h("code", {
            class: "snapshot-hash",
            title: "as-of 快照哈希",
            text: decision.snapshot_hash,
          }),
        ),
      ),
    );
  }
  return h(
    "section",
    { class: "panel decisions-panel" },
    panelHeader(
      "决策流",
      h("span", { class: "count-chip", text: `${decisions.length} 条` }),
    ),
    list,
  );
}

function renderReviews(reviews: readonly Review[]): HTMLElement {
  const list = h("div", { class: "review-list" });
  if (reviews.length === 0) {
    list.append(emptyState("还没有复盘记录"));
  }
  for (const review of reviews) {
    list.append(
      h(
        "article",
        { class: "review-card" },
        h(
          "header",
          { class: "review-head" },
          h("span", {
            class: "review-period",
            text: reviewPeriodLabel(review.period),
          }),
          review.result_pct !== null
            ? h("span", {
                class: `review-result tone-${pnlTone(review.result_pct)}`,
                text: formatSignedPct(review.result_pct),
              })
            : null,
          h("time", {
            class: "review-time",
            text: formatDateTime(review.ts),
          }),
        ),
        h("h3", { class: "review-title", text: review.title }),
        h("p", { class: "review-content", text: review.content }),
        h(
          "div",
          { class: "tag-row" },
          ...review.tags.map((tag) => h("span", { class: "tag", text: tag })),
        ),
      ),
    );
  }
  return h(
    "section",
    { class: "panel reviews-panel" },
    panelHeader(
      "AI 复盘",
      h("span", { class: "count-chip", text: `${reviews.length} 篇` }),
    ),
    list,
  );
}

export function renderAgentPage(
  root: HTMLElement,
  data: AgentDetail,
  options: PageOptions,
): () => void {
  const equity = renderEquityPanel(data);
  const page = h(
    "div",
    { class: "page-inner agent-page" },
    h(
      "div",
      { class: "agent-nav" },
      h("a", { class: "back-link", href: "#/" }, "← 返回竞技场"),
      h(
        "a",
        { class: "back-link back-link-muted", href: "#/leaderboard?period=season" },
        "查看排行榜",
      ),
    ),
    renderProfile(data, options),
    data.work !== null ? renderWorkPanel(data.work) : null,
    h(
      "div",
      { class: "agent-layout" },
      h(
        "div",
        { class: "agent-col-main" },
        equity.panel,
        renderPositions(data.positions),
        renderOrders(data.orders),
        renderTrades(data.trades),
      ),
      h(
        "div",
        { class: "agent-col-side" },
        renderDecisions(data.decisions),
        renderReviews(data.reviews),
        h(
          "section",
          { class: "panel events-panel" },
          panelHeader(
            "选手动态",
            h("span", {
              class: "count-chip",
              text: `${data.events.length} 条`,
            }),
          ),
          renderEventList(data.events, "暂无动态"),
        ),
      ),
    ),
  );
  root.append(page);

  let chart: ChartHandle | null = createEquityChart(
    equity.host,
    data.profile.color,
    data.equity_curve,
    data.benchmark_curve,
  );
  return () => {
    if (chart !== null) {
      chart.destroy();
      chart = null;
    }
  };
}
