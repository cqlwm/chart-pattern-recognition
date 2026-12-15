/** 自动刷新状态机：定时替换、条件跳过、运行中互斥与异常后重排。 */

import { AutoRefreshController } from "./autoRefresh.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`autoRefresh: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

interface PendingTimer {
  callback: () => void;
  delayMs: number;
}

class FakeTimers {
  private nextId = 1;
  readonly pending = new Map<number, PendingTimer>();
  readonly cleared: number[] = [];

  setTimer(callback: () => void, delayMs: number): number {
    const id = this.nextId++;
    this.pending.set(id, { callback, delayMs });
    return id;
  }

  clearTimer(handle: number): void {
    this.cleared.push(handle);
    this.pending.delete(handle);
  }

  fire(handle: number): void {
    const timer = this.pending.get(handle);
    if (timer === undefined) {
      throw new Error(`autoRefresh: timer ${handle} 不存在`);
    }
    this.pending.delete(handle);
    timer.callback();
  }
}

async function main(): Promise<void> {
  const timers = new FakeTimers();
  let canRefresh = true;
  let refreshCalls = 0;
  const pendingRefresh: { release?: () => void } = {};
  const controller = new AutoRefreshController(
    {
      canRefresh: () => canRefresh,
      refresh: () =>
        new Promise<void>((resolve) => {
          refreshCalls += 1;
          pendingRefresh.release = resolve;
        }),
      setTimer: (callback, delayMs) => timers.setTimer(callback, delayMs),
      clearTimer: (handle) => timers.clearTimer(handle),
    },
    30_000,
  );

  assertEqual(controller.isEnabled, false, "初始未启用");
  assertEqual(timers.pending.size, 0, "未启用时不排计时器");
  await controller.run();
  assertEqual(refreshCalls, 0, "未启用时 run 不应刷新");
  assertEqual(timers.pending.size, 0, "未启用时 run 不应排计时器");

  controller.setEnabled(true);
  assertEqual(controller.isEnabled, true, "启用后应为开");
  assertEqual(timers.pending.size, 1, "启用后应排一个计时器");
  const firstTimer = [...timers.pending.values()][0];
  assertEqual(firstTimer?.delayMs, 30_000, "间隔应使用配置值");
  const firstId = [...timers.pending.keys()][0];
  if (firstId === undefined) {
    throw new Error("autoRefresh: 缺少计时器");
  }

  // 重新排期应取消旧计时器。
  controller.schedule();
  assertEqual(timers.cleared.includes(firstId), true, "重排应清理旧计时器");
  assertEqual(timers.pending.size, 1, "重排后仍只有一个计时器");

  // canRefresh 为 false 时跳过刷新，但仍安排下一轮。
  canRefresh = false;
  await controller.run();
  assertEqual(refreshCalls, 0, "不满足条件不刷新");
  assertEqual(timers.pending.size, 1, "跳过后仍应重排下一轮");

  // 满足条件时执行刷新，执行期间标记为运行中。
  canRefresh = true;
  const run = controller.run();
  assertEqual(controller.isRunning, true, "刷新进行中应标记 running");
  assertEqual(refreshCalls, 1, "满足条件应调用刷新");
  pendingRefresh.release?.();
  await run;
  assertEqual(controller.isRunning, false, "刷新结束应清除 running");
  assertEqual(timers.pending.size, 1, "执行后应重排下一轮");

  // runTask 异常也必须复位 running。
  let failed = false;
  try {
    await controller.runTask(async () => {
      throw new Error("boom");
    });
  } catch (error) {
    failed = error instanceof Error && error.message === "boom";
  }
  assert(failed, "runTask 应透传异常");
  assertEqual(controller.isRunning, false, "runTask 异常后应复位 running");

  // 关闭后清空计时器。
  controller.setEnabled(false);
  assertEqual(timers.pending.size, 0, "关闭后不应留有计时器");

  // 计时器回调触发 run，并在结束后重新排期。
  controller.setEnabled(true);
  const timerId = [...timers.pending.keys()][0];
  if (timerId === undefined) {
    throw new Error("autoRefresh: 缺少计时器");
  }
  refreshCalls = 0;
  pendingRefresh.release = undefined;
  canRefresh = false;
  timers.fire(timerId);
  await Promise.resolve();
  assertEqual(timers.pending.size, 1, "回调执行后应重排下一轮");
}

await main();
