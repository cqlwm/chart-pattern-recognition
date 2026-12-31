/** 净值竞速序列选择：默认 Top N + 用户关注，按排名排序并去重。 */

import type { EquityRace, RaceSeries } from "./types.ts";

export function selectRaceSeries(
  race: EquityRace,
  followed: ReadonlySet<string>,
  topN = 5,
): RaceSeries[] {
  return race.series
    .filter((series) => series.rank <= topN || followed.has(series.agent_id))
    .slice()
    .sort((left, right) => left.rank - right.rank);
}
