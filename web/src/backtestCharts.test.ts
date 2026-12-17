/**
 * backtestCharts 的零依赖断言脚本：表现/回撤主图、周期盈亏、基准对比、
 * 保证金利用率与增长衰退图的纯 SVG 输出与空数据边界。
 */

import {
  renderBenchmarkChart,
  renderDistributionChart,
  renderExcursionChart,
  renderGrowthChart,
  renderMainChart,
  renderMarginChart,
  renderPeriodChart,
  renderStreakChart,
  renderTimePatternChart,
} from "./backtestCharts.ts";
import type { BacktestAnalytics } from "./types.ts";

const analytics: BacktestAnalytics = {
  account: {
    initial_capital: 100_000,
    sizing: "fixed_notional",
    order_notional: 100_000,
    leverage_long: 1,
    leverage_short: 1,
    final_equity: 100_200,
    total_pnl: 200,
    total_return: 0.002,
    max_drawdown: -300,
    max_drawdown_pct: -0.003,
    avg_margin_used: 1000,
    margin_efficiency: 0.2,
    margin_calls: 1,
    margin_call_bars: 1,
    total_liquidations: 0,
    equity_curve: [
      { time: 0, value: 100_000 },
      { time: 300, value: 100_500 },
      { time: 600, value: 100_200 },
    ],
    drawdown_curve: [
      { time: 0, value: 0 },
      { time: 300, value: 0 },
      { time: 600, value: -300 },
    ],
    margin_curve: [
      { time: 0, value: 0 },
      { time: 300, value: 150_000 },
      { time: 600, value: 0 },
    ],
    margin_utilization_curve: [
      { time: 0, value: 0 },
      { time: 300, value: 1.5 },
      { time: 600, value: 0 },
    ],
  },
  benchmark: {
    strategy_return: 0.002,
    buy_hold_return: -0.004,
    excess_return: 0.006,
    correlation: { daily: 0.5, weekly: null, quarterly: null, yearly: null },
    curves: [
      { time: 0, strategy_pnl_u: 0, benchmark_pnl_u: 0 },
      { time: 300, strategy_pnl_u: 500, benchmark_pnl_u: -200 },
      { time: 600, strategy_pnl_u: 200, benchmark_pnl_u: -400 },
    ],
    periods: {
      daily: [
        {
          period: "2026-01-01",
          strategy_return: 0.005,
          benchmark_return: -0.002,
          strategy_pnl_u: 500,
          benchmark_pnl_u: -200,
        },
        {
          period: "2026-01-02",
          strategy_return: -0.003,
          benchmark_return: -0.002,
          strategy_pnl_u: -300,
          benchmark_pnl_u: -200,
        },
      ],
      weekly: [],
      quarterly: [],
      yearly: [],
    },
  },
  periodical: {
    cagr: 0.05,
    total_return: 0.002,
    sharpe: 1.2,
    sortino: 1.6,
    periods: {
      daily: [
        {
          period: "2026-01-01",
          pnl_u: 500,
          return: 0.005,
          realized_profit_u: 600,
          realized_loss_u: -100,
          favorable_excursion_u: 700,
          adverse_excursion_u: -250,
        },
        {
          period: "2026-01-02",
          pnl_u: -300,
          return: -0.003,
          realized_profit_u: 50,
          realized_loss_u: -350,
          favorable_excursion_u: 120,
          adverse_excursion_u: -400,
        },
      ],
      weekly: [],
      quarterly: [],
      yearly: [],
    },
  },
  growth_decline: {
    avg_growth_duration_seconds: 300,
    avg_decline_duration_seconds: 300,
    max_drawdown: -300,
    max_drawdown_pct: -0.003,
    current_kind: "decline",
    current_amplitude_pct: 0.003,
    growth_max_pct: 0.005,
    growth_avg_pct: 0.005,
    growth_current_pct: null,
    decline_max_pct: 0.003,
    decline_avg_pct: 0.003,
    segments: [
      {
        kind: "growth",
        start_time: 0,
        end_time: 300,
        duration_seconds: 300,
        amplitude_u: 500,
        amplitude_pct: 0.005,
      },
      {
        kind: "decline",
        start_time: 300,
        end_time: 600,
        duration_seconds: 300,
        amplitude_u: 300,
        amplitude_pct: 0.003,
      },
    ],
  },
  trade_analysis: {
    distribution: {
      bin_width: 0.01,
      bins: [
        { lower: -0.02, upper: -0.01, all: 2, long: 1, short: 1 },
        { lower: -0.01, upper: 0, all: 1, long: 1, short: 0 },
        { lower: 0, upper: 0.02, all: 3, long: 2, short: 1 },
      ],
      expectancy_pct: 0.0012,
      expectancy_u: 120,
      outlier_pnl_pct: 0.01,
      outlier_pnl_u: 1_000,
      break_even: 0,
      break_even_share: 0,
    },
    streaks: {
      longest_win: 2,
      longest_loss: 1,
      avg_win: 2,
      avg_loss: 1,
      runs: [
        { kind: "win", length: 2, start_trade: 1, end_trade: 2 },
        { kind: "loss", length: 1, start_trade: 3, end_trade: 3 },
      ],
      best_trades: [],
      worst_trades: [],
    },
    time_patterns: {
      best_entry_hour: 1,
      best_entry_weekday: null,
      best_entry_month: null,
      avg_duration_seconds: 3_600,
      by_hour: [
        { key: 0, n: 0, net: 0, wins: 0, losses: 0, win_rate: 0 },
        { key: 1, n: 2, net: 0.05, wins: 2, losses: 0, win_rate: 1 },
      ],
      by_weekday: [],
      by_month: [],
    },
    excursions: {
      unit: "pct",
      max_mfe: 0.1,
      max_mae: 0.06,
      mean_mfe: 0.065,
      mean_mae: 0.05,
      ratio: 1.3,
      points: [
        { number: 1, net: 0.05, mfe: 0.1, mae: -0.04 },
        { number: 2, net: -0.02, mfe: 0.03, mae: -0.06 },
      ],
    },
  },
};

const run = { analytics };

function countOf(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1;
}

function assertIncludes(actual: string, needle: string, label: string): void {
  if (!actual.includes(needle)) {
    throw new Error(`${label}: 期望包含 ${needle}`);
  }
}

function assertCount(actual: number, expected: number, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${actual}`);
  }
}

// 1. 表现视图（$）：策略 + 基准 + 追加保证金标记 + 末值标签
{
  const svg = renderMainChart(run, {
    view: "performance",
    unit: "$",
    showStrategy: true,
    showBenchmark: true,
    showMargin: true,
  });
  if (svg === null || !svg.startsWith("<svg")) {
    throw new Error("表现视图应返回 SVG");
  }
  assertIncludes(svg, 'class="chart-line-strategy"', "策略曲线");
  assertIncludes(svg, 'class="chart-line-benchmark"', "基准曲线");
  assertIncludes(svg, 'class="chart-margin-call"', "追加保证金标记");
  assertIncludes(svg, "+200.00 U", "末值标签");
}

// 2. 表现视图（%）：只显示策略，不显示基准与保证金标记
{
  const svg = renderMainChart(run, {
    view: "performance",
    unit: "%",
    showStrategy: true,
    showBenchmark: false,
    showMargin: false,
  });
  if (svg === null) {
    throw new Error("百分比表现视图应返回 SVG");
  }
  assertIncludes(svg, "+0.20%", "百分比末值");
  if (svg.includes('class="chart-line-benchmark"')) {
    throw new Error("隐藏基准时不应出现基准曲线");
  }
  if (svg.includes('class="chart-margin-call"')) {
    throw new Error("隐藏追加保证金时不应出现标记");
  }
}

// 3. 表现视图：全部曲线隐藏时返回 null
{
  const svg = renderMainChart(run, {
    view: "performance",
    unit: "$",
    showStrategy: false,
    showBenchmark: false,
    showMargin: true,
  });
  if (svg !== null) {
    throw new Error("没有可见曲线时应返回 null");
  }
}

// 4. 回撤视图：面积与回撤末值
{
  const svg = renderMainChart(run, {
    view: "drawdown",
    unit: "$",
    showStrategy: true,
    showBenchmark: false,
    showMargin: false,
  });
  if (svg === null) {
    throw new Error("回撤视图应返回 SVG");
  }
  assertIncludes(svg, 'class="chart-area-drawdown"', "回撤面积");
  assertIncludes(svg, "-300.00 U", "回撤末值");
}

// 5. 空曲线返回 null
{
  const empty = {
    analytics: {
      ...analytics,
      account: {
        ...analytics.account,
        equity_curve: [],
        drawdown_curve: [],
      },
    },
  };
  if (
    renderMainChart(empty, {
      view: "performance",
      unit: "$",
      showStrategy: true,
      showBenchmark: false,
      showMargin: false,
    }) !== null
  ) {
    throw new Error("空权益曲线应返回 null");
  }
}

// 6. 周期盈亏图：每周期 4 根柱（profit / loss / favorable / adverse）
{
  const svg = renderPeriodChart(run, "daily");
  if (svg === null) {
    throw new Error("日周期图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-series="profit"'), 2, "已实现利润柱");
  assertCount(countOf(svg, 'data-series="loss"'), 2, "已实现亏损柱");
  assertCount(countOf(svg, 'data-series="favorable"'), 2, "有利波动柱");
  assertCount(countOf(svg, 'data-series="adverse"'), 2, "不利波动柱");
  if (renderPeriodChart(run, "weekly") !== null) {
    throw new Error("空周期应返回 null");
  }
}

// 7. 基准对比图：每周期策略/基准两根柱
{
  const svg = renderBenchmarkChart(run, "daily");
  if (svg === null) {
    throw new Error("基准图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-series="strategy"'), 2, "策略柱");
  assertCount(countOf(svg, 'data-series="benchmark"'), 2, "基准柱");
  if (renderBenchmarkChart(run, "weekly") !== null) {
    throw new Error("空基准周期应返回 null");
  }
}

// 8. 保证金利用率图：曲线与 100% 阈值线
{
  const svg = renderMarginChart(run);
  if (svg === null) {
    throw new Error("保证金图应返回 SVG");
  }
  assertIncludes(svg, 'class="chart-line-utilization"', "利用率曲线");
  assertIncludes(svg, 'class="chart-threshold"', "100% 阈值线");

  const empty = {
    analytics: {
      ...analytics,
      account: {
        ...analytics.account,
        margin_utilization_curve: [{ time: 0, value: null }],
      },
    },
  };
  if (renderMarginChart(empty) !== null) {
    throw new Error("全部无定义的利用率应返回 null");
  }
}

// 9. 增长衰退图：按分段着色
{
  const svg = renderGrowthChart(run);
  if (svg === null) {
    throw new Error("增长衰退图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-kind="growth"'), 1, "涨势段");
  assertCount(countOf(svg, 'data-kind="decline"'), 1, "回撤段");

  const empty = {
    analytics: {
      ...analytics,
      growth_decline: { ...analytics.growth_decline, segments: [] },
    },
  };
  if (renderGrowthChart(empty) !== null) {
    throw new Error("无分段应返回 null");
  }
}

// 10. 收益分配直方图：全部 / 做多 / 做空
{
  const svg = renderDistributionChart(run, "all");
  if (svg === null) {
    throw new Error("分布图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-series="bin"'), 3, "全部箱");
  const longSvg = renderDistributionChart(run, "long");
  if (longSvg === null) {
    throw new Error("做多分布图应返回 SVG");
  }
  assertCount(countOf(longSvg, 'data-series="bin"'), 3, "做多箱");
  const empty = {
    analytics: {
      ...analytics,
      trade_analysis: {
        ...analytics.trade_analysis,
        distribution: {
          ...analytics.trade_analysis.distribution,
          bins: [],
        },
      },
    },
  };
  if (renderDistributionChart(empty, "all") !== null) {
    throw new Error("空分布应返回 null");
  }
}

// 11. 连胜连败图
{
  const svg = renderStreakChart(run);
  if (svg === null) {
    throw new Error("连续图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-series="win"'), 1, "连胜段");
  assertCount(countOf(svg, 'data-series="loss"'), 1, "连败段");
  const empty = {
    analytics: {
      ...analytics,
      trade_analysis: {
        ...analytics.trade_analysis,
        streaks: { ...analytics.trade_analysis.streaks, runs: [] },
      },
    },
  };
  if (renderStreakChart(empty) !== null) {
    throw new Error("空连续段应返回 null");
  }
}

// 12. 时间形态柱状图：小时 / 星期 / 月份
{
  const svg = renderTimePatternChart(run, "hour");
  if (svg === null) {
    throw new Error("时间形态图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-series="bucket"'), 2, "小时桶");
  if (renderTimePatternChart(run, "weekday") !== null) {
    throw new Error("空星期桶应返回 null");
  }
}

// 13. 交易波动图：每笔 net / mfe / mae 三根柱
{
  const svg = renderExcursionChart(run);
  if (svg === null) {
    throw new Error("波动幅度图应返回 SVG");
  }
  assertCount(countOf(svg, 'data-series="net"'), 2, "净收益柱");
  assertCount(countOf(svg, 'data-series="mfe"'), 2, "有利波动柱");
  assertCount(countOf(svg, 'data-series="mae"'), 2, "不利波动柱");
  const empty = {
    analytics: {
      ...analytics,
      trade_analysis: {
        ...analytics.trade_analysis,
        excursions: { ...analytics.trade_analysis.excursions, points: [] },
      },
    },
  };
  if (renderExcursionChart(empty) !== null) {
    throw new Error("空波动点应返回 null");
  }
}

console.log("backtestCharts: 13 checks passed");
