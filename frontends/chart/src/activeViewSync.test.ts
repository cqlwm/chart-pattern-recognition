/** 活动面板视图同步：数据更新与空面板两条路径的统一调用顺序。 */

import { ActiveViewSync } from "./activeViewSync.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`activeViewSync: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const calls: string[] = [];
let review = false;
let lastPatterns: unknown[] = [];
let lastPreserve: boolean | null = null;
let lastSpeed: unknown = null;
let lastData: unknown = null;

const sync = new ActiveViewSync({
  isReviewActive: () => review,
  syncHeader: (data) => {
    lastData = data;
    calls.push("header");
  },
  renderPatterns: (patterns, preserveSelection) => {
    lastPatterns = patterns;
    lastPreserve = preserveSelection;
    calls.push(`patterns:${String(preserveSelection)}`);
  },
  renderTrendSpeed: (speed) => {
    lastSpeed = speed;
    calls.push("speed");
  },
  renderLegend: () => calls.push("legend"),
  hideResults: () => calls.push("hide-results"),
  updateWorkspace: () => calls.push("workspace"),
  rerunStrategies: () => calls.push("rerun"),
  showLoadingStatus: () => calls.push("loading"),
});

const sampleData = {
  patterns: [{ id: "p1" }],
  trend_speed: { shape: "uptrend" },
};

sync.renderData(sampleData as never, true, false);
assertEqual(
  calls.join(","),
  "header,patterns:true,speed,workspace",
  "非复盘数据路径不显示结果抽屉，不重跑策略",
);
assertEqual(lastPreserve, true, "透传保留选中的标记");
assert((lastPatterns[0] as { id: string }).id === "p1", "渲染形态清单");
assert((lastSpeed as { shape: string }).shape === "uptrend", "渲染趋势速度");
assert(lastData === (sampleData as unknown), "同步 header 数据");

calls.length = 0;
review = true;
sync.renderData(sampleData as never, false, true);
assertEqual(
  calls.join(","),
  "header,patterns:false,speed,hide-results,legend,rerun",
  "复盘模式隐藏结果抽屉并刷新图例，随后按需重跑策略",
);

calls.length = 0;
review = false;
sync.renderData(sampleData as never, false, true);
assertEqual(
  calls.join(","),
  "header,patterns:false,speed,workspace,rerun",
  "非复盘模式刷新工作区并重跑策略",
);

calls.length = 0;
sync.renderEmpty();
assertEqual(
  calls.join(","),
  "loading,patterns:false,speed,legend,hide-results",
  "空面板状态按顺序清理各视图",
);
assertEqual(lastPatterns.length, 0, "空面板清空形态清单");
assertEqual(lastSpeed, null, "空面板清空趋势速度");
