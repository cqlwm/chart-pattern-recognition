/** 分享卡片纯逻辑：尺寸、布局、文案与文件名。 */

import {
  SHARE_CARD_PRESETS,
  baseAssetOf,
  computeShareCardLayout,
  defaultShareCardNote,
  defaultShareCardTitle,
  formatUtcStamp,
  shareCardFilename,
  shareCardGrid,
  shareCardText,
  wrapTextByWidth,
  type ShareCardMeta,
} from "./shareCard.ts";

function assert(condition: boolean, message: string): asserts condition {
  if (!condition) {
    throw new Error(message);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

// 1. 两种尺寸的像素规格
assertEqual(SHARE_CARD_PRESETS["16:9"].width, 1200, "16:9 宽度");
assertEqual(SHARE_CARD_PRESETS["16:9"].height, 675, "16:9 高度");
assertEqual(SHARE_CARD_PRESETS["4:5"].width, 1080, "4:5 宽度");
assertEqual(SHARE_CARD_PRESETS["4:5"].height, 1350, "4:5 高度");

// 2. 交易对取基础资产，用于 $SYMBOL 标签
assertEqual(baseAssetOf("BTCUSDT"), "BTC", "USDT 基础资产");
assertEqual(baseAssetOf("ETHBTC"), "ETH", "BTC 计价基础资产");
assertEqual(baseAssetOf("1000PEPEUSDT"), "1000PEPE", "带前缀基础资产");
assertEqual(baseAssetOf("SOLUSDC"), "SOL", "USDC 基础资产");

// 3. 面板数量到网格：单图、双图横/竖、三四图四宫格
assertEqual(shareCardGrid(1, "16:9").columns, 1, "单图列数");
assertEqual(shareCardGrid(1, "16:9").rows, 1, "单图行数");
assertEqual(shareCardGrid(2, "16:9").columns, 2, "双图横版列数");
assertEqual(shareCardGrid(2, "16:9").rows, 1, "双图横版行数");
assertEqual(shareCardGrid(2, "4:5").columns, 1, "双图竖版列数");
assertEqual(shareCardGrid(2, "4:5").rows, 2, "双图竖版行数");
assertEqual(shareCardGrid(4, "16:9").columns, 2, "四图列数");
assertEqual(shareCardGrid(4, "16:9").rows, 2, "四图行数");
assertEqual(shareCardGrid(3, "4:5").columns, 2, "三图列数");
assertEqual(shareCardGrid(3, "4:5").rows, 2, "三图行数");

// 4. 单图布局：头/图/脚依次排列且都在画布内
{
  const layout = computeShareCardLayout("16:9", 1);
  const preset = SHARE_CARD_PRESETS["16:9"];
  assertEqual(layout.charts.length, 1, "单图布局应只有一个图区");
  const first = layout.charts[0];
  assert(first !== undefined, "单图布局应只有一个图区");
  assert(layout.header.y < first.y, "头部应在图区上方");
  assert(first.y + first.height <= layout.footer.y, "图区应在底部区域上方");
  for (const rect of [layout.header, first, layout.footer]) {
    assert(rect.x >= 0 && rect.y >= 0, "矩形起点不能为负");
    assert(rect.x + rect.width <= preset.width, "矩形不能超出画布宽度");
    assert(rect.y + rect.height <= preset.height, "矩形不能超出画布高度");
  }
}

// 5. 四图布局：所有图区互不重叠且都在图区内
{
  const layout = computeShareCardLayout("4:5", 4);
  assertEqual(layout.charts.length, 4, "四图布局应有四个图区");
  for (let i = 0; i < layout.charts.length; i += 1) {
    const a = layout.charts[i];
    assert(a !== undefined, `图区 ${i} 应存在`);
    for (let j = i + 1; j < layout.charts.length; j += 1) {
      const b = layout.charts[j];
      assert(b !== undefined, `图区 ${j} 应存在`);
      const overlap =
        a.x < b.x + b.width &&
        b.x < a.x + a.width &&
        a.y < b.y + b.height &&
        b.y < a.y + a.height;
      assert(!overlap, `图区 ${i} 与 ${j} 不应重叠`);
    }
  }
}

// 6. UTC 时间戳与文件名
assertEqual(formatUtcStamp(Date.UTC(2026, 11, 15, 10, 0) / 1000), "2026-12-15 10:00 UTC", "UTC 时间");
{
  const meta: ShareCardMeta = {
    symbol: "BTCUSDT",
    market: "现货",
    interval: "4h",
    title: "$BTC · 4h 结构速览",
    note: "关键位见图中标注。",
    timestampSeconds: Date.UTC(2026, 11, 15, 10, 0) / 1000,
  };
  assertEqual(shareCardFilename(meta, "16:9"), "BTCUSDT-4h-share-20261215T1000Z-16x9.png", "文件名");
  assert(shareCardFilename(meta, "4:5").endsWith("-4x5.png"), "竖版文件名后缀");
}

// 7. 默认标题、默认文案与复制文本
{
  const title = defaultShareCardTitle({ symbol: "BTC", interval: "4h" });
  assertEqual(title, "$BTC · 4h 结构速览", "默认标题");
  const note = defaultShareCardNote();
  assert(note.includes("不构成投资建议"), "默认文案应包含免责声明");
  const meta: ShareCardMeta = {
    symbol: "BTCUSDT",
    market: "现货",
    interval: "4h",
    title,
    note,
    timestampSeconds: Date.UTC(2026, 11, 15, 10, 0) / 1000,
  };
  const text = shareCardText(meta);
  assert(text.includes("$BTC"), "复制文本应包含代币标签");
  assert(text.includes("2026-12-15 10:00 UTC"), "复制文本应包含时间");
  assert(text.includes("不构成投资建议"), "复制文本应包含免责声明");
}

// 8. 文本换行：中文按字符宽度、保留显式换行
{
  const measure = (value: string): number => Array.from(value).length * 10;
  assertEqual(JSON.stringify(wrapTextByWidth("一二三四五", 20, measure)), JSON.stringify(["一二", "三四", "五"]), "中文换行");
  assertEqual(JSON.stringify(wrapTextByWidth("AB\nCD", 100, measure)), JSON.stringify(["AB", "CD"]), "保留显式换行");
  assertEqual(JSON.stringify(wrapTextByWidth("", 100, measure)), JSON.stringify([""]), "空文本保留一行");
}

console.log("shareCard.test.ts 通过");
