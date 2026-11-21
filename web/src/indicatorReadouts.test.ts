/** 图例实时读数：按指标实例聚合、取给定时点之前最近的线值。 */

import {
  buildIndicatorReadouts,
  type ReadoutLine,
} from "./indicatorReadouts.ts";

function assert(condition: boolean, label: string): void {
  if (!condition) {
    throw new Error(label);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function line(
  points: ReadoutLine["points"],
  overrides: Partial<ReadoutLine> = {},
): ReadoutLine {
  return {
    owner: "inst",
    readout: true,
    points,
    ...overrides,
  };
}

// 1. 连续指标：取给定时点之前最近的值
{
  const result = buildIndicatorReadouts(
    [line([{ time: 100, value: 10 }, { time: 200, value: 20 }])],
    250,
  );
  const entries = result.get("inst") ?? [];
  assertEqual(entries.length, 1, "AlphaTrend 单值");
  assertEqual(entries[0]?.value, 20, "取最近一根的值");
  assertEqual(entries[0]?.format, "price", "默认价格格式");
}

// 2. 早于第一个点：不产出该实例
{
  const result = buildIndicatorReadouts(
    [line([{ time: 100, value: 10 }])],
    99,
  );
  assertEqual(result.size, 0, "早于首点不显示");
}

// 3. Zigzag：取最近折点并带 HH/HL 标签
{
  const lines = [
    line(
      [
        { time: 100, value: 10, label: "HL" },
        { time: 300, value: 20, label: "HH" },
      ],
      { owner: "zz" },
    ),
  ];
  assertEqual(
    buildIndicatorReadouts(lines, 250).get("zz")?.[0]?.tag,
    "HL",
    "250 时取上一个折点",
  );
  const latest = buildIndicatorReadouts(lines, 300).get("zz")?.[0];
  assertEqual(latest?.value, 20, "折点根取当前折点");
  assertEqual(latest?.tag, "HH", "折点标签");
}

// 4. 同一实例多条线：按输入顺序聚合（趋势通道下沿/上沿）
{
  const result = buildIndicatorReadouts(
    [
      line([{ time: 100, value: 1519.65 }], {
        owner: "ch",
        readoutLabel: "下沿",
      }),
      line([{ time: 100, value: 1540.2 }], {
        owner: "ch",
        readoutLabel: "上沿",
      }),
    ],
    150,
  );
  const entries = result.get("ch") ?? [];
  assertEqual(entries.length, 2, "通道两条线");
  assertEqual(entries[0]?.label, "下沿", "下沿在前");
  assertEqual(entries[1]?.label, "上沿", "上沿在后");
  assertEqual(entries[1]?.value, 1540.2, "上沿值");
}

// 5. 不读数、隐藏、无归属的线全部跳过
{
  const result = buildIndicatorReadouts(
    [
      line([{ time: 100, value: 1 }], { readout: false }),
      line([{ time: 100, value: 2 }], { visible: false }),
      line([{ time: 100, value: 3 }], { owner: undefined }),
      line([{ time: 100, value: 4 }], { owner: "ok" }),
    ],
    100,
  );
  assertEqual(result.size, 1, "只保留可读数且有归属的线");
  assertEqual(result.get("ok")?.[0]?.value, 4, "保留正确实例");
}

// 6. 成交量：独立格式与标签
{
  const result = buildIndicatorReadouts(
    [
      line([{ time: 100, value: 123456 }], {
        owner: "vol",
        readoutLabel: "Vol",
        format: "volume",
      }),
    ],
    100,
  );
  const entry = result.get("vol")?.[0];
  assertEqual(entry?.format, "volume", "成交量格式");
  assertEqual(entry?.label, "Vol", "成交量标签");
}

// 7. NA 标签不进入读数；空输入返回空 Map
{
  const result = buildIndicatorReadouts(
    [line([{ time: 100, value: 10, label: "NA" }])],
    100,
  );
  assertEqual(result.get("inst")?.[0]?.tag, undefined, "NA 标签隐藏");
  assertEqual(buildIndicatorReadouts([], 100).size, 0, "空输入");
  assert(
    buildIndicatorReadouts([line([{ time: 100, value: 1 }])], 0).size === 0,
    "时点早于数据不显示",
  );
}

console.log("indicatorReadouts: 14 checks passed");
