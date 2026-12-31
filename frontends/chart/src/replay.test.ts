/** 逐根回放播放器：推进/暂停/变速/跳转/错误，全部用内存传输与手动定时器验证。 */

import { SPEED_FAST, SPEED_SLOW, ReplayPlayer, buildOpenAction } from "./replay.ts";
import type { EquityPoint, ReplayPlayerEvent } from "./replay.ts";
import type { ReplayFrameResponse, ReplayStepRequest } from "./types.ts";

function assertEqual(actual: unknown, expected: unknown, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

function frame(index: number, finished = false, equity = index * 1.5): ReplayFrameResponse {
  return {
    session_id: "s",
    index,
    time: 1000 + index * 60,
    finished,
    snapshot: {} as ReplayFrameResponse["snapshot"],
    account: {
      index,
      realized: 0,
      unrealized: 0,
      equity,
      positions: [],
      opened: [],
      closed: [],
    },
  };
}

/** 内存传输：记录请求，按 index 推进；可注入失败。 */
function fakeTransport(length: number, failAt: number | null = null) {
  const requests: ReplayStepRequest[] = [];
  let cursor = -1;
  return {
    requests,
    transport: {
      async step(request: ReplayStepRequest) {
        requests.push(request);
        cursor = request.index ?? cursor + 1;
        if (failAt === cursor) {
          throw new Error("多头止损必须在当前价下方");
        }
        return frame(cursor, cursor === length - 1);
      },
    },
  };
}

/** 手动定时器：收集回调，测试里按需触发。 */
function manualTimer() {
  let pending: (() => void) | null = null;
  const delays: number[] = [];
  return {
    delays,
    timer: {
      set(callback: () => void, ms: number) {
        delays.push(ms);
        pending = callback;
      },
      clear() {
        pending = null;
      },
    },
    fire() {
      const callback = pending;
      pending = null;
      callback?.();
    },
    get pending() {
      return pending !== null;
    },
  };
}

async function flush(): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    await Promise.resolve();
  }
}

// 1. 单步推进：index 跟随服务端返回，权益点逐帧累积，事件按帧发出
{
  const fake = fakeTransport(5);
  const timer = manualTimer();
  const player = new ReplayPlayer(fake.transport, { session_id: "s", length: 5, mode: "manual" }, timer.timer);
  const events: ReplayPlayerEvent[] = [];
  player.subscribe((event) => events.push(event));

  assertEqual(player.index, -1, "初始游标");
  await player.step();
  await player.step();

  assertEqual(player.index, 1, "两步后的游标");
  assertEqual(fake.requests.length, 2, "两次请求");
  assertEqual(fake.requests[0]?.manual, undefined, "无动作时不带 manual");
  assertEqual(events.filter((e) => e.type === "frame").length, 2, "两帧事件");
  const points: readonly EquityPoint[] = player.equityPoints();
  assertEqual(points.length, 2, "两个权益点");
  assertEqual(points.at(1)?.equity, 1.5, "权益来自账户字段");
}

// 2. 手动动作随单步请求一起发送
{
  const fake = fakeTransport(5);
  const player = new ReplayPlayer(fake.transport, { session_id: "s", length: 5, mode: "manual" }, manualTimer().timer);

  await player.step([{ type: "open_long", notional: 1000 }]);

  assertEqual(fake.requests[0]?.manual?.[0]?.type, "open_long", "动作类型");
  assertEqual(fake.requests[0]?.manual?.[0]?.notional, 1000, "动作名义");
}

// 3. 播放：立即推进一帧，之后按速度定时；到末根自动暂停
{
  const fake = fakeTransport(3);
  const timer = manualTimer();
  const player = new ReplayPlayer(fake.transport, { session_id: "s", length: 3, mode: "strategy" }, timer.timer);
  player.setSpeed(SPEED_SLOW); // 1 根/秒 → 1000ms

  player.play();
  await flush();
  assertEqual(player.index, 0, "播放后立刻推进一帧");
  assertEqual(player.playing, true, "播放中");
  assertEqual(timer.delays.at(-1), 1000, "1 根/秒的间隔");

  timer.fire();
  await flush();
  assertEqual(player.index, 1, "定时触发推进第二帧");
  assertEqual(timer.pending, true, "继续排程");

  timer.fire();
  await flush();
  assertEqual(player.index, 2, "推进到末根");
  assertEqual(player.finished, true, "末根 finished");
  assertEqual(player.playing, false, "到末根自动暂停");
  assertEqual(timer.pending, false, "不再排程");
}

// 4. 变速在播放中生效
{
  const fake = fakeTransport(100);
  const timer = manualTimer();
  const player = new ReplayPlayer(fake.transport, { session_id: "s", length: 100, mode: "strategy" }, timer.timer);
  player.play();
  await flush();
  assertEqual(timer.delays.at(-1), 250, "默认 4 根/秒");

  player.setSpeed(SPEED_FAST);
  assertEqual(timer.delays.at(-1), 100, "切到 10 根/秒后重新排程");
}

// 5. 上一帧未返回时不重复请求
{
  const holder: { resolve: ((value: ReplayFrameResponse) => void) | null } = {
    resolve: null,
  };
  const requests: ReplayStepRequest[] = [];
  const transport = {
    step(request: ReplayStepRequest) {
      requests.push(request);
      return new Promise<ReplayFrameResponse>((resolve) => {
        holder.resolve = resolve;
      });
    },
  };
  const timer = manualTimer();
  const player = new ReplayPlayer(transport, { session_id: "s", length: 10, mode: "manual" }, timer.timer);
  player.play();
  await flush();
  assertEqual(requests.length, 1, "第一帧在途");
  timer.fire();
  await flush();
  assertEqual(requests.length, 1, "在途时定时触发不重复请求");

  holder.resolve?.(frame(0));
  await flush();
  assertEqual(player.index, 0, "在途帧返回后更新游标");
  player.pause();
}

// 6. 跳转：先暂停，按 index 请求；往回跳转不发请求
{
  const fake = fakeTransport(50);
  const timer = manualTimer();
  const player = new ReplayPlayer(fake.transport, { session_id: "s", length: 50, mode: "manual" }, timer.timer);
  player.play();
  await flush();
  assertEqual(player.playing, true, "播放中");

  await player.seek(20);
  assertEqual(player.playing, false, "跳转会暂停");
  assertEqual(fake.requests.at(-1)?.index, 20, "按 index 跳转");
  assertEqual(player.index, 20, "游标落到目标");

  await player.seek(5);
  assertEqual(fake.requests.length, 2, "往回跳转不发请求");
  await player.seek(999);
  assertEqual(fake.requests.at(-1)?.index, 49, "越界夹到最后一根");
}

// 7. 出错：暂停并上报，游标不变
{
  const fake = fakeTransport(5, 1);
  const timer = manualTimer();
  const player = new ReplayPlayer(fake.transport, { session_id: "s", length: 5, mode: "manual" }, timer.timer);
  const errors: string[] = [];
  player.subscribe((event) => {
    if (event.type === "error") {
      errors.push(event.message);
    }
  });
  player.play();
  await flush();
  timer.fire();
  await flush();

  assertEqual(player.index, 0, "失败的那一帧不更新游标");
  assertEqual(player.playing, false, "出错自动暂停");
  assertEqual(errors.length, 1, "一个错误事件");
  assertEqual(errors[0], "多头止损必须在当前价下方", "错误信息透传");
}

// 8. 开仓表单校验
{
  let thrown: string | null = null;
  try {
    buildOpenAction("long", { notional: 0, stop: null, target: null });
  } catch (error) {
    thrown = error instanceof Error ? error.message : String(error);
  }
  assertEqual(thrown, "开仓名义必须是正数（U）", "非正名义被拒绝");
  assertEqual(buildOpenAction("short", { notional: 500, stop: 99, target: null }).type, "open_short", "空头动作");
}

console.log("replay.test.ts: all assertions passed");
