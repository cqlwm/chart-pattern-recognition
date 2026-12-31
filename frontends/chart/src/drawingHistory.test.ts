/**
 * 绘图历史栈：撤销 / 重做往返、重做栈失效、快照隔离与容量上限。
 *
 * 回归背景：拖动会原地改锚点，历史快照必须深拷贝，否则撤销时会被
 * 后续拖动污染；切换标的整体替换数据时两侧栈都要清空。
 */

import {
  cloneDrawings,
  createDrawingHistory,
} from "./drawingHistory.ts";
import type { Drawing, DrawingPoint } from "./drawings.ts";
import type { Interval } from "./timeframes.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(
      `drawingHistory: ${label} 期望 ${String(expected)}，实际 ${String(actual)}`,
    );
  }
}

function nonNull<T>(value: T | null, label: string): T {
  if (value === null) {
    throw new Error(`drawingHistory: ${label}`);
  }
  return value;
}

function point(time: number, price: number): DrawingPoint {
  return { time, price };
}

function makeDrawing(id: string, price: number): Drawing {
  return {
    id,
    tool: "trend-line",
    points: [point(100, price), point(200, price + 10)],
    visibleIntervals: null,
  };
}

function priceOf(drawing: Drawing, index: number): number {
  const anchor = drawing.points[index];
  if (anchor === undefined) {
    throw new Error(`drawingHistory: 锚点缺失 ${index}`);
  }
  return anchor.price;
}

// 1. 空栈：undo / redo 均返回 null，标志位为 false
{
  const history = createDrawingHistory();
  assertEqual(history.canUndo, false, "空栈不可撤销");
  assertEqual(history.canRedo, false, "空栈不可重做");
  assertEqual(history.undo([]), null, "空栈撤销返回 null");
  assertEqual(history.redo([]), null, "空栈重做返回 null");
}

// 2. 新增一条线：撤销回到空列表，重做回到带线列表
{
  const history = createDrawingHistory();
  const before: Drawing[] = [];
  const after = [makeDrawing("line-1", 50)];
  history.push(before);

  assertEqual(history.canUndo, true, "变更后可撤销");
  assertEqual(history.canRedo, false, "新变更清空重做栈");

  const restored = nonNull(history.undo(after), "撤销应返回快照");
  assertEqual(restored.length, 0, "撤销回到变更前的空列表");
  assertEqual(history.canUndo, false, "撤销后不可再撤销");
  assertEqual(history.canRedo, true, "撤销后可重做");

  const redone = nonNull(history.redo(before), "重做应返回快照");
  assertEqual(redone.length, 1, "重做回到变更后的列表");
  assertEqual(redone[0]?.id, "line-1", "重做恢复的是同一条线");
}

// 3. 连续两步：撤销按逆序回退，重做按顺序前进
{
  const history = createDrawingHistory();
  const first = [makeDrawing("line-1", 50)];
  const second = [makeDrawing("line-1", 50), makeDrawing("line-2", 80)];
  history.push([]); // 第一步前：空
  history.push(first); // 第二步前：只有 line-1

  const backToFirst = nonNull(history.undo(second), "第一次撤销应返回快照");
  assertEqual(backToFirst.length, 1, "第一次撤销回到 line-1");

  const backToEmpty = nonNull(history.undo(first), "第二次撤销应返回快照");
  assertEqual(backToEmpty.length, 0, "第二次撤销回到空列表");

  const forward = nonNull(history.redo([]), "第一次重做应返回快照");
  assertEqual(forward.length, 1, "第一次重做回到 line-1");
}

// 4. 撤销后再做新变更：重做栈被清空，旧的重做步骤不可达
{
  const history = createDrawingHistory();
  const first = [makeDrawing("line-1", 50)];
  history.push([]);
  history.undo(first); // 当前空，line-1 进入重做栈
  assertEqual(history.canRedo, true, "撤销后存在重做步骤");

  history.push([]); // 基于空列表的新变更
  assertEqual(history.canRedo, false, "新变更清空重做栈");
  assertEqual(history.redo([]), null, "旧重做步骤不可达");
}

// 5. 快照隔离：入栈后原地改锚点 / 列表，历史内容不受影响
{
  const history = createDrawingHistory();
  const source = [makeDrawing("line-1", 50)];
  history.push(source);

  // 污染入参列表与锚点
  source[0]?.points.forEach((anchor) => {
    anchor.price = 1;
  });
  source.push(makeDrawing("line-2", 2));

  const restored = nonNull(
    history.undo([makeDrawing("line-9", 99)]),
    "撤销应返回未被污染的快照",
  );
  assertEqual(restored.length, 1, "快照列表长度不变");
  assertEqual(priceOf(restored[0] as Drawing, 0), 50, "锚点价格未被污染");
}

// 6. cloneDrawings 深拷贝：改副本不影响原列表
{
  const original: Drawing[] = [
    makeDrawing("line-1", 50),
    { ...makeDrawing("line-2", 60), visibleIntervals: ["1h"] as Interval[] },
  ];
  const copy = cloneDrawings(original);
  const firstCopy = copy[0] as Drawing;
  firstCopy.points[0]!.price = 0;
  copy.pop();
  assertEqual(original.length, 2, "副本出栈不影响原列表");
  assertEqual(priceOf(original[0] as Drawing, 0), 50, "副本改价不影响原锚点");
  const secondOriginal = original[1] as Drawing;
  assertEqual(secondOriginal.visibleIntervals?.length, 1, "可见周期被克隆");
}

// 7. reset：两侧栈一并清空
{
  const history = createDrawingHistory();
  history.push([makeDrawing("line-1", 50)]);
  history.undo([]);
  history.reset();
  assertEqual(history.canUndo, false, "reset 后不可撤销");
  assertEqual(history.canRedo, false, "reset 后不可重做");
}

// 8. 容量上限：连续入栈超过上限，最早的步骤被丢弃，栈深不无限增长
{
  const history = createDrawingHistory();
  let current: Drawing[] = [];
  for (let index = 0; index < 60; index += 1) {
    history.push(current);
    current = [makeDrawing(`line-${index}`, index)];
  }
  // 60 次变更只保留最近 50 步可撤销
  let undoCount = 0;
  while (history.undo(current) !== null) {
    undoCount += 1;
  }
  assertEqual(undoCount, 50, "撤销栈保留最近 50 步");
}
