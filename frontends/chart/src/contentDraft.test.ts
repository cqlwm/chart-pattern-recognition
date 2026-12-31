/** 内容草稿：结构、收敛、复盘三种模板的纯文本生成。 */

import {
  buildContentDraft,
  parseContentDraftTemplate,
  type ContentDraftContext,
} from "./contentDraft.ts";

function assert(condition: boolean, message: string): asserts condition {
  if (!condition) {
    throw new Error(message);
  }
}

const BASE_CONTEXT: ContentDraftContext = {
  symbol: "SOLUSDT",
  market: "U 本位合约",
  interval: "5m",
  lastPrice: 55.42,
  pricePrecision: 2,
  pivots: [
    { value: 54.2, kind: "low", label: "LL", confirmed: true },
    { value: 55.8, kind: "high", label: "LH", confirmed: true },
    { value: 54.6, kind: "low", label: "HL", confirmed: true },
    { value: 56.4, kind: "high", label: "HH", confirmed: true },
    // 未确认折点不得进入草稿
    { value: 57.0, kind: "high", label: "NA", confirmed: false },
  ],
  patterns: [
    { name: "对称三角形", direction: "neutral", status: "forming", score: 0.72 },
    { name: "双底", direction: "bullish", status: "confirmed", score: 0.55 },
  ],
  trendShape: "converging",
  convergence: null,
};

// 1. 结构模板：使用确认折点、优先确认形态、包含互动问题与免责声明
{
  const draft = buildContentDraft("structure", BASE_CONTEXT);
  assert(draft.title.includes("$SOL"), `标题应包含 $SOL，实际 ${draft.title}`);
  assert(draft.title.includes("5m"), `标题应包含周期，实际 ${draft.title}`);
  assert(draft.note.includes("56.40"), "应使用最近确认高点 56.40");
  assert(draft.note.includes("54.60"), "应使用最近确认低点 54.60");
  assert(draft.note.includes("双底"), "应优先使用已确认形态");
  assert(!draft.note.includes("对称三角形"), "不应优先使用形成中的形态");
  assert(draft.note.includes("?") || draft.note.includes("？"), "应包含互动问题");
  assert(draft.note.includes("不构成投资建议"), "应包含免责声明");
  assert(!draft.note.includes("57.00"), "未确认折点不得进入草稿");
}

// 2. 结构模板：折点不足时给出可发布的兜底文案
{
  const draft = buildContentDraft("structure", { ...BASE_CONTEXT, pivots: [] });
  assert(draft.note.includes("确认折点不足"), "折点不足时应明确说明");
  assert(draft.note.includes("55.42"), "兜底文案仍应包含现价");
  assert(draft.note.includes("不构成投资建议"), "兜底文案应包含免责声明");
}

// 3. 收敛模板：使用候选边界、距顶点、突破等级与方向
{
  const draft = buildContentDraft("convergence", {
    ...BASE_CONTEXT,
    convergence: {
      upper: 56.4,
      lower: 54.6,
      barsToApex: 8,
      level: "warning_4pt",
      breakoutStage: 2,
      direction: "up",
    },
  });
  assert(draft.title.includes("收敛雷达"), `标题应为收敛雷达，实际 ${draft.title}`);
  assert(draft.note.includes("上沿 56.40"), "应包含上沿");
  assert(draft.note.includes("下沿 54.60"), "应包含下沿");
  assert(draft.note.includes("距顶点约 8 根"), "应包含距顶点根数");
  assert(draft.note.includes("突破等级 2/4"), "应包含突破等级");
  assert(draft.note.includes("向上"), "应包含最近突破方向");
  assert(draft.note.includes("不构成投资建议"), "应包含免责声明");
}

// 4. 收敛模板：价格已在上沿之上时，提示等待确认而不是追突破
{
  const draft = buildContentDraft("convergence", {
    ...BASE_CONTEXT,
    lastPrice: 57.0,
    convergence: {
      upper: 56.4,
      lower: 54.6,
      barsToApex: 8,
      level: "warning_4pt",
      breakoutStage: 2,
      direction: "up",
    },
  });
  assert(draft.note.includes("已在上沿 56.40 之上"), "价格在上沿之上时应提示等待确认");
  assert(!draft.note.includes("收盘站上 56.40"), "价格已在上沿之上时不应再提示站上");
}

// 5. 收敛模板：未命中候选时回退到结构观察
{
  const draft = buildContentDraft("convergence", BASE_CONTEXT);
  assert(draft.note.includes("未命中收敛候选"), "未命中候选时应明确提示");
  assert(draft.title.includes("结构观察"), `回退标题应改为结构观察，实际 ${draft.title}`);
  assert(draft.note.includes("56.40"), "回退文案仍应使用确认折点");
}

// 6. 复盘模板：包含复盘框架与关键位
{
  const draft = buildContentDraft("review", BASE_CONTEXT);
  assert(draft.title.includes("复盘"), `标题应为复盘，实际 ${draft.title}`);
  assert(draft.note.includes("做对的地方"), "应包含做对的地方");
  assert(draft.note.includes("做错/可改进的地方"), "应包含改进项");
  assert(draft.note.includes("下一次触发条件"), "应包含下一次触发条件");
  assert(draft.note.includes("56.40") && draft.note.includes("54.60"), "应包含关键位");
  assert(draft.note.includes("不构成投资建议"), "应包含免责声明");
}

// 7. 小价格精度：按传入精度格式化，不丢小数位
{
  const draft = buildContentDraft("structure", {
    ...BASE_CONTEXT,
    symbol: "1000PEPEUSDT",
    lastPrice: 0.01234,
    pricePrecision: 5,
    pivots: [
      { value: 0.0121, kind: "low", label: "HL", confirmed: true },
      { value: 0.0129, kind: "high", label: "HH", confirmed: true },
    ],
  });
  assert(draft.note.includes("0.01234"), "现价应保留 5 位小数");
  assert(draft.note.includes("0.01290"), "关键位应按精度补齐小数位");
}

// 8. 非法模板名回退到结构模板
assert(parseContentDraftTemplate("unknown") === "structure", "未知模板应回退 struct");
assert(parseContentDraftTemplate("convergence") === "convergence", "收敛模板应正确解析");

console.log("contentDraft.test.ts 通过");
