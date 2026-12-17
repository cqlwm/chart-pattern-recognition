/** 自动刷新状态机：间隔切换、逐秒倒计时、条件跳过、运行中互斥与刷新动画回调。 */

import { AutoRefreshController } from "./autoRefresh.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`autoRefresh: ${message}`);
  }
}

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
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

  /** 找到指定延迟的计时器并触发，用于区分 1 秒倒计时与刷新计时器。 */
  fireDelay(delayMs: number): void {
    for (const [handle, timer] of this.pending) {
      if (timer.delayMs === delayMs) {
        this.fire(handle);
        return;
      }
    }
    throw new Error(`autoRefresh: 找不到延迟为 ${delayMs}ms 的计时器`);
  }

  hasDelay(delayMs: number): boolean {
    return [...this.pending.values()].some(
      (timer) => timer.delayMs === delayMs,
    );
  }
}

async function main(): Promise<void> {
  const timers = new FakeTimers();
  let canRefresh = true;
  let refreshCalls = 0;
  let refreshedCalls = 0;
  const countdowns: (number | null)[] = [];
  const pendingRefresh: { release?: () => void } = {};
  const controller = new AutoRefreshController({
    canRefresh: () => canRefresh,
    refresh: () =>
      new Promise<void>((resolve) => {
        refreshCalls += 1;
        pendingRefresh.release = resolve;
      }),
    setTimer: (callback, delayMs) => timers.setTimer(callback, delayMs),
    clearTimer: (handle) => timers.clearTimer(handle),
    onCountdown: (seconds) => countdowns.push(seconds),
    onRefreshed: () => {
      refreshedCalls += 1;
    },
  });

  assertEqual(controller.isEnabled, false, "初始未启用");
  assertEqual(controller.interval, 0, "初始间隔为不刷新");
  assertEqual(timers.pending.size, 0, "未启用时不排计时器");
  await controller.run();
  assertEqual(refreshCalls, 0, "未启用时 run 不应刷新");
  assertEqual(timers.pending.size, 0, "未启用时 run 不应排计时器");

  // 切到 30 秒：立即显示 30 并排刷新 + 倒计时两个计时器。
  controller.setInterval(30);
  assertEqual(controller.isEnabled, true, "启用后应为开");
  assertEqual(controller.interval, 30, "保存所选间隔");
  assertEqual(controller.remaining, 30, "初始倒计时为完整间隔");
  assertEqual(countdowns.at(-1), 30, "启用时通知完整倒计时");
  assertEqual(timers.hasDelay(30_000), true, "应排刷新计时器");
  assertEqual(timers.hasDelay(1_000), true, "应排 1 秒倒计时计时器");

  // 逐秒递减。
  timers.fireDelay(1_000);
  assertEqual(controller.remaining, 29, "过 1 秒倒计时减一");
  assertEqual(countdowns.at(-1), 29, "倒计时变化通知 UI");
  assertEqual(timers.hasDelay(1_000), true, "倒计时未结束应继续排下一拍");
  for (let i = 0; i < 28; i += 1) {
    timers.fireDelay(1_000);
  }
  assertEqual(controller.remaining, 1, "刷新前最后一秒应为 1");

  // 重排应取消旧计时器并重置倒计时。
  const pendingBefore = [...timers.pending.keys()];
  controller.schedule();
  for (const id of pendingBefore) {
    assert(timers.cleared.includes(id), `重排应清理旧计时器 ${id}`);
  }
  assertEqual(controller.remaining, 30, "重排后倒计时重置");
  assertEqual(countdowns.at(-1), 30, "重排后通知完整倒计时");

  // 切换 60 秒：取消旧计时器，按新间隔重排。
  const idsBeforeSwitch = [...timers.pending.keys()];
  controller.setInterval(60);
  for (const id of idsBeforeSwitch) {
    assert(timers.cleared.includes(id), `切换间隔应清理旧计时器 ${id}`);
  }
  assertEqual(controller.interval, 60, "间隔更新为 60");
  assertEqual(controller.remaining, 60, "倒计时按新间隔重置");
  assertEqual(timers.hasDelay(60_000), true, "刷新计时器按新间隔排期");
  assertEqual(timers.hasDelay(1_000), true, "倒计时计时器重新排期");

  // 切回 30 秒以便后续测试用较短间隔。
  controller.setInterval(30);

  // canRefresh 为 false 时跳过刷新，不播放动画，但仍安排下一轮并重置倒计时。
  canRefresh = false;
  refreshedCalls = 0;
  timers.fireDelay(30_000);
  assertEqual(
    countdowns.slice(-2).join(","),
    "0,30",
    "到达刷新点先通知 0 秒，跳过后再重置为完整间隔",
  );
  await Promise.resolve();
  assertEqual(refreshCalls, 0, "不满足条件不刷新");
  assertEqual(refreshedCalls, 0, "跳过刷新不触发刷新动画");
  assertEqual(controller.remaining, 30, "跳过后倒计时重置");
  assertEqual(timers.hasDelay(30_000), true, "跳过后仍应重排下一轮");
  assertEqual(timers.hasDelay(1_000), true, "跳过后重新开始逐秒倒计时");

  // 满足条件时执行刷新：运行中互斥，完成后播放动画并重排。
  canRefresh = true;
  refreshedCalls = 0;
  timers.fireDelay(30_000);
  assertEqual(controller.isRunning, true, "刷新进行中应标记 running");
  assertEqual(refreshCalls, 1, "满足条件应调用刷新");
  assertEqual(refreshedCalls, 0, "刷新完成前不播放动画");
  pendingRefresh.release?.();
  await flushMicrotasks();
  assertEqual(controller.isRunning, false, "刷新结束应清除 running");
  assertEqual(refreshedCalls, 1, "刷新完成后通知动画");
  assertEqual(controller.remaining, 30, "刷新完成后倒计时重置");
  assertEqual(timers.hasDelay(30_000), true, "执行后应重排下一轮");

  // 刷新失败也要复位 running 并重排，同时仍然提示刷新过。
  const failing = new AutoRefreshController({
    canRefresh: () => true,
    refresh: () => Promise.reject(new Error("boom")),
    setTimer: (callback, delayMs) => timers.setTimer(callback, delayMs),
    clearTimer: (handle) => timers.clearTimer(handle),
    onCountdown: () => undefined,
    onRefreshed: () => {
      refreshedCalls += 1;
    },
  });
  failing.setInterval(30);
  refreshedCalls = 0;
  let failed = false;
  try {
    await failing.run();
  } catch (error) {
    failed = error instanceof Error && error.message === "boom";
  }
  assert(failed, "刷新异常应透传");
  assertEqual(failing.isRunning, false, "刷新异常后应复位 running");
  assertEqual(refreshedCalls, 1, "刷新失败也通知动画");
  assertEqual(failing.remaining, 30, "刷新异常后仍重排并重置倒计时");
  failing.setInterval(0);

  // runTask 异常也必须复位 running，且不影响手动静默刷新。
  let taskFailed = false;
  try {
    await controller.runTask(async () => {
      throw new Error("boom");
    });
  } catch (error) {
    taskFailed = error instanceof Error && error.message === "boom";
  }
  assert(taskFailed, "runTask 应透传异常");
  assertEqual(controller.isRunning, false, "runTask 异常后应复位 running");

  // 切到不刷新：清空计时器、隐藏倒计时。
  controller.setInterval(0);
  assertEqual(controller.isEnabled, false, "切到不刷新后关闭");
  assertEqual(timers.pending.size, 0, "不刷新时不应留有计时器");
  assertEqual(countdowns.at(-1), null, "关闭时通知 UI 隐藏倒计时");
  assertEqual(controller.remaining, 0, "关闭后倒计时归零");
  await controller.run();
  assertEqual(refreshCalls, 1, "关闭后 run 不应再刷新");

  // 再次启用并验证计时器回调真的触发一轮刷新。
  refreshCalls = 0;
  controller.setInterval(30);
  timers.fireDelay(30_000);
  assertEqual(refreshCalls, 1, "计时器到期应触发刷新");
  pendingRefresh.release?.();
  await flushMicrotasks();
  assertEqual(timers.hasDelay(30_000), true, "回调执行后应重排下一轮");

}

await main();