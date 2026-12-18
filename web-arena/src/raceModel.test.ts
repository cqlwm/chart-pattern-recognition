/** 净值竞速序列选择测试：Top 5 + 关注去重与排序。 */

import { selectRaceSeries } from "./raceModel.ts";
import type { EquityRace } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`raceModel: ${message}`);
  }
}

function series(rank: number) {
  return {
    agent_id: `agent_${String(rank).padStart(2, "0")}`,
    name: `Agent ${rank}`,
    color: "#38bdf8",
    rank,
    values: [rank * 10],
  };
}

const race: EquityRace = {
  timestamps: [1_800_000_000],
  series: [series(3), series(1), series(8), series(2), series(5), series(4), series(6)],
};

const defaultIds = selectRaceSeries(race, new Set(), 5).map((item) => item.agent_id);
assert(
  defaultIds.join(",") === "agent_01,agent_02,agent_03,agent_04,agent_05",
  `默认应只选 Top 5 且按排名排序，实际 ${defaultIds.join(",")}`,
);

const followedIds = selectRaceSeries(
  race,
  new Set(["agent_08", "agent_03"]),
  5,
).map((item) => item.agent_id);
assert(
  followedIds.join(",") === "agent_01,agent_02,agent_03,agent_04,agent_05,agent_08",
  `关注应追加且去重，实际 ${followedIds.join(",")}`,
);

const onlyFollowed = selectRaceSeries(race, new Set(["agent_06"]), 3).map(
  (item) => item.agent_id,
);
assert(
  onlyFollowed.join(",") === "agent_01,agent_02,agent_03,agent_06",
  `topN 可调且关注保留，实际 ${onlyFollowed.join(",")}`,
);

const empty = selectRaceSeries({ timestamps: [], series: [] }, new Set(), 5);
assert(empty.length === 0, "空数据返回空数组");

console.log("raceModel.test.ts 通过");
