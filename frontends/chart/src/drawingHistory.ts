/**
 * 绘图撤销 / 重做历史栈。
 *
 * 采用全量快照：绘图数据结构扁平（id / tool / points / visibleIntervals），
 * 每次变更前深拷贝一份当前列表入栈；快照与活动列表互不引用，
 * 拖动原地改锚点也不会污染历史。栈容量有上限，避免长期绘图无限增长。
 */

import type { Drawing } from "./drawings.ts";

const HISTORY_LIMIT = 50;

/** 深拷贝一份绘图快照；历史栈与恢复路径统一走这一份克隆。 */
export function cloneDrawings(drawings: readonly Drawing[]): Drawing[] {
  return drawings.map((drawing) => ({
    id: drawing.id,
    tool: drawing.tool,
    points: drawing.points.map((point) => ({ ...point })),
    visibleIntervals:
      drawing.visibleIntervals === null
        ? null
        : [...drawing.visibleIntervals],
  }));
}

export interface DrawingHistory {
  /** 在一次变更发生前调用：当前状态压入撤销栈，并清空重做栈。 */
  push(drawings: readonly Drawing[]): void;
  /** 撤销：返回上一份快照；无可撤销时返回 null。当前状态转入重做栈。 */
  undo(current: readonly Drawing[]): Drawing[] | null;
  /** 重做：返回下一份快照；无可重做时返回 null。当前状态转入撤销栈。 */
  redo(current: readonly Drawing[]): Drawing[] | null;
  /** 外部整体替换数据（切换标的 / 周期 / 面板）时清空两侧栈。 */
  reset(): void;
  readonly canUndo: boolean;
  readonly canRedo: boolean;
}

export function createDrawingHistory(): DrawingHistory {
  const undoStack: Drawing[][] = [];
  const redoStack: Drawing[][] = [];

  return {
    push(drawings) {
      undoStack.push(cloneDrawings(drawings));
      if (undoStack.length > HISTORY_LIMIT) {
        undoStack.shift();
      }
      redoStack.length = 0;
    },
    undo(current) {
      const previous = undoStack.pop();
      if (previous === undefined) {
        return null;
      }
      redoStack.push(cloneDrawings(current));
      return previous;
    },
    redo(current) {
      const next = redoStack.pop();
      if (next === undefined) {
        return null;
      }
      undoStack.push(cloneDrawings(current));
      return next;
    },
    reset() {
      undoStack.length = 0;
      redoStack.length = 0;
    },
    get canUndo() {
      return undoStack.length > 0;
    },
    get canRedo() {
      return redoStack.length > 0;
    },
  };
}
