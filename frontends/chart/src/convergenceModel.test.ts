/**
 * convergenceModel 的零依赖断言脚本：Node 原生擦除 TypeScript 类型后直接运行。
 */

import type { ConvergenceCandidate } from "./convergenceApi.ts";
import {
  CONVERGENCE_ACTIVE_LIMIT,
  CONVERGENCE_BROAD_LIMIT,
  DEFAULT_CONVERGENCE_FILTER,
  breakoutLabel,
  buildCandidatesQuery,
  buildDetailView,
  compareCandidates,
  convergenceIntervals,
  distanceLabel,
  distanceTone,
  filterCandidates,
  formatPriceValue,
  formatQuoteVolume,
  formatScore,
  formatUtcTime,
  formatWidthRatio,
  groupCandidates,
  hasActiveFilter,
  isActiveState,
  levelLabel,
  levelShortLabel,
  sortGroups,
  stateDisplayLabel,
  stateLabel,
  symbolGroupKey,
  toggleConvergenceSort,
  validateConvergenceSettings,
  widthRatio,
  type ConvergenceFilter,
  type ConvergenceSortKey,
  type ConvergenceSymbolGroup,
} from "./convergenceModel.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function candidate(
  overrides: Partial<ConvergenceCandidate> = {},
): ConvergenceCandidate {
  return {
    id: 1,
    market: "usdm",
    symbol: "ETHUSDT",
    interval: "1h",
    state: "forming",
    level: "confirmed_6pt",
    score: 0.8,
    volume: 1e8,
    favorite: false,
    direction: null,
    disposition: "none",
    bars_to_apex: 12,
    apex_time: 1_700_000_000,
    expires_at: 1_700_003_600,
    known_at: 1_699_500_000,
    breakout_stage: 0,
    breakout_at: null,
    upper_price: 103,
    lower_price: 96,
    width_start: 20,
    width_end: 12,
    anchors: [],
    created_at: 1_699_000_000,
    updated_at: 1_699_000_000,
    ...overrides,
  };
}

function filter(overrides: Partial<ConvergenceFilter> = {}): ConvergenceFilter {
  return { ...DEFAULT_CONVERGENCE_FILTER, ...overrides };
}

function ids(rows: readonly ConvergenceCandidate[]): string {
  return rows.map((row) => String(row.id)).join(",");
}

function groupKeys(groups: readonly ConvergenceSymbolGroup[]): string {
  return groups.map((group) => group.key).join(",");
}

function repIds(groups: readonly ConvergenceSymbolGroup[]): string {
  return groups.map((group) => String(group.representative.id)).join(",");
}

function groupOf(
  groups: readonly ConvergenceSymbolGroup[],
  key: string,
): ConvergenceSymbolGroup {
  const group = groups.find((item) => item.key === key);
  if (group === undefined) {
    throw new Error(`缺少分组 ${key}`);
  }
  return group;
}

function intervalList(group: ConvergenceSymbolGroup): string {
  return group.candidates.map((item) => item.interval).join(",");
}

{
  assertEqual(levelLabel("confirmed_6pt"), "6 点确认", "6 点标签");
  assertEqual(levelLabel("warning_4pt"), "4 点预警", "4 点标签");
  assertEqual(levelShortLabel("confirmed_6pt"), "6点", "6 点短标签");
  assertEqual(levelShortLabel("warning_4pt"), "4点", "4 点短标签");
  assertEqual(stateLabel("forming"), "形成中", "forming 标签");
  assertEqual(stateLabel("broken_out"), "已突破", "broken_out 标签");
}

{
  assertEqual(distanceLabel(12), "剩 12 根", "正距离");
  assertEqual(distanceLabel(0), "顶点当根", "顶点当根");
  assertEqual(distanceLabel(-3), "顶点已过", "越过顶点");
  assertEqual(distanceTone(3), "urgent", "紧急档");
  assertEqual(distanceTone(8), "soon", "临近档");
  assertEqual(distanceTone(40), "far", "远期档");
}

{
  assertEqual(formatScore(0.826), "83%", "评分百分比");
  assertEqual(formatPriceValue(65432.12), "65432.1", "大价格");
  assertEqual(formatPriceValue(12.3456), "12.35", "中价格");
  assertEqual(formatPriceValue(1.23456), "1.235", "单位价格");
  assertEqual(formatPriceValue(0.1234567), "0.12346", "小数价格");
  assertEqual(formatPriceValue(0.000012345), "0.0000123", "微型价格");
  assertEqual(formatPriceValue(null), "—", "空价格");
  assertEqual(formatQuoteVolume(2.5e8), "2.5亿", "亿级成交额");
  assertEqual(formatQuoteVolume(3.4e7), "3400万", "万级成交额");
  assertEqual(formatQuoteVolume(0), "—", "零成交额");
  assertEqual(formatWidthRatio(candidate()), "60%", "宽度收缩比");
  assertEqual(
    widthRatio(candidate({ width_start: 0 })),
    null,
    "首宽为零返回 null",
  );
}

{
  assertEqual(isActiveState("forming"), true, "forming 活跃");
  assertEqual(isActiveState("approaching"), true, "approaching 活跃");
  assertEqual(isActiveState("broken_out"), false, "broken_out 终结");
  assertEqual(isActiveState("expired"), false, "expired 终结");
}

{
  assertEqual(
    breakoutLabel(candidate({ breakout_stage: 0 })),
    null,
    "未突破无徽标",
  );
  assertEqual(
    breakoutLabel(
      candidate({ breakout_stage: 2, direction: "up", state: "broken_out" }),
    ),
    "收敛突破2 ↑",
    "向上突破徽标",
  );
  assertEqual(
    breakoutLabel(
      candidate({ breakout_stage: 1, direction: "down", state: "broken_out" }),
    ),
    "收敛突破1 ↓",
    "向下突破徽标",
  );
  assertEqual(
    formatUtcTime(1_700_000_000),
    "11-14 22:13",
    "时间按 UTC 显示",
  );
  assertEqual(formatUtcTime(null), "—", "空时间");
}

{
  assertEqual(stateDisplayLabel(candidate()), "形成中", "forming 状态标签");
  assertEqual(
    stateDisplayLabel(candidate({ state: "broken_out", direction: "up" })),
    "已突破 ↑",
    "已突破带方向",
  );
  assertEqual(
    stateDisplayLabel(
      candidate({ state: "broken_out", direction: "down", breakout_stage: 2 }),
    ),
    "收敛突破2 ↓",
    "突破等级优先于状态标签",
  );
}

{
  assertEqual(validateConvergenceSettings(100, ["1h"]), null, "合法设置通过");
  assertEqual(
    validateConvergenceSettings(0, ["1h"]),
    "标的池数量必须是 1–1000 的整数",
    "标的池下界",
  );
  assertEqual(
    validateConvergenceSettings(1001, ["1h"]),
    "标的池数量必须是 1–1000 的整数",
    "标的池上界",
  );
  assertEqual(
    validateConvergenceSettings(100, []),
    "至少选择一个周期",
    "周期不能为空",
  );
}

{
  const list = [
    candidate({
      id: 1,
      state: "forming",
      level: "confirmed_6pt",
      interval: "1h",
      disposition: "none",
      favorite: false,
      symbol: "BTCUSDT",
      market: "usdm",
    }),
    candidate({
      id: 2,
      state: "approaching",
      level: "warning_4pt",
      interval: "4h",
      disposition: "handled",
      favorite: true,
      symbol: "ETHUSDT",
      market: "spot",
    }),
    candidate({
      id: 3,
      state: "broken_out",
      level: "confirmed_6pt",
      interval: "1h",
      disposition: "ignored",
      favorite: false,
      symbol: "SOLUSDT",
      market: "usdm",
    }),
    candidate({
      id: 4,
      state: "invalidated",
      level: "warning_4pt",
      interval: "15m",
      disposition: "none",
      favorite: false,
      symbol: "DOGEUSDT",
      market: "usdm",
    }),
    candidate({
      id: 5,
      state: "expired",
      level: "confirmed_6pt",
      interval: "1d",
      disposition: "none",
      favorite: false,
      symbol: "XRPUSDT",
      market: "spot",
    }),
  ];

  assertEqual(ids(filterCandidates(list, filter())), "1,2", "默认只看监控中");
  assertEqual(
    ids(filterCandidates(list, filter({ status: "broken_out" }))),
    "3",
    "已突破状态",
  );
  assertEqual(
    ids(filterCandidates(list, filter({ status: "closed" }))),
    "4,5",
    "已失效/过期状态",
  );
  assertEqual(
    ids(filterCandidates(list, filter({ status: "all" }))),
    "1,2,3,4,5",
    "全部状态",
  );
  assertEqual(
    ids(
      filterCandidates(list, filter({ status: "all", level: "confirmed_6pt" })),
    ),
    "1,3,5",
    "按级别过滤",
  );
  assertEqual(
    ids(
      filterCandidates(list, filter({ status: "all", level: "warning_4pt" })),
    ),
    "2,4",
    "按 4 点预警过滤",
  );
  assertEqual(
    ids(filterCandidates(list, filter({ status: "all", interval: "1h" }))),
    "1,3",
    "按周期过滤",
  );
  assertEqual(
    ids(
      filterCandidates(list, filter({ status: "all", disposition: "none" })),
    ),
    "1,4,5",
    "按待处理过滤",
  );
  assertEqual(
    ids(
      filterCandidates(list, filter({ status: "all", disposition: "handled" })),
    ),
    "2",
    "按已处理过滤",
  );
  assertEqual(
    ids(
      filterCandidates(list, filter({ status: "all", disposition: "ignored" })),
    ),
    "3",
    "按已忽略过滤",
  );
  assertEqual(
    ids(
      filterCandidates(list, filter({ status: "all", favoritesOnly: true })),
    ),
    "2",
    "仅关注",
  );
  assertEqual(
    ids(
      filterCandidates(
        list,
        filter({ status: "all", search: " ethusdt " }),
      ),
    ),
    "2",
    "搜索忽略大小写和首尾空白",
  );
  assertEqual(
    ids(filterCandidates(list, filter({ status: "all", search: ".p" }))),
    "1,3,4",
    "搜索命中永续别名 .P",
  );
  assertEqual(
    ids(filterCandidates(list, filter({ status: "all", search: "4h" }))),
    "2",
    "搜索命中周期",
  );
  assertEqual(
    ids(
      filterCandidates(
        list,
        filter({
          status: "active",
          level: "warning_4pt",
          favoritesOnly: true,
          search: "eth",
        }),
      ),
    ),
    "2",
    "多条件组合为与关系",
  );
  assertEqual(
    ids(filterCandidates(list, filter({ status: "all", search: "nope" }))),
    "",
    "搜索无结果",
  );
  assertEqual(ids(filterCandidates([], filter())), "", "空列表返回空");
}

{
  assertEqual(hasActiveFilter(filter()), false, "默认筛选不算激活");
  assertEqual(hasActiveFilter(filter({ status: "all" })), true, "状态非默认");
  assertEqual(hasActiveFilter(filter({ level: "warning_4pt" })), true, "级别");
  assertEqual(hasActiveFilter(filter({ interval: "1h" })), true, "周期");
  assertEqual(hasActiveFilter(filter({ disposition: "handled" })), true, "处置");
  assertEqual(hasActiveFilter(filter({ favoritesOnly: true })), true, "仅关注");
  assertEqual(hasActiveFilter(filter({ search: "btc" })), true, "搜索");
  assertEqual(
    hasActiveFilter(filter({ search: "   " })),
    false,
    "纯空白搜索不算筛选",
  );
}

{
  const active = buildCandidatesQuery(filter());
  assertEqual(active.activeOnly, true, "监控中传 active_only=true");
  assertEqual(active.limit, CONVERGENCE_ACTIVE_LIMIT, "监控中 limit");
  assertEqual(active.states, undefined, "监控中不限定 state");

  const broken = buildCandidatesQuery(filter({ status: "broken_out" }));
  assertEqual(broken.activeOnly, false, "已突破不能被 active_only 过滤");
  assertEqual(
    JSON.stringify(broken.states),
    JSON.stringify(["broken_out"]),
    "已突破 state 列表",
  );
  assertEqual(broken.limit, CONVERGENCE_BROAD_LIMIT, "大范围查询 limit");

  const closed = buildCandidatesQuery(filter({ status: "closed" }));
  assertEqual(closed.activeOnly, false, "失效/过期 active_only");
  assertEqual(
    JSON.stringify(closed.states),
    JSON.stringify(["invalidated", "expired"]),
    "失效/过期 state 列表",
  );

  const all = buildCandidatesQuery(filter({ status: "all" }));
  assertEqual(all.activeOnly, false, "全部 active_only");
  assertEqual(all.states, undefined, "全部不限定 state");
  assertEqual(all.limit, CONVERGENCE_BROAD_LIMIT, "全部 limit");

  const decorated = buildCandidatesQuery(
    filter({
      status: "active",
      level: "confirmed_6pt",
      interval: "1h",
      disposition: "none",
      favoritesOnly: true,
      search: "btc",
    }),
  );
  assertEqual(
    JSON.stringify(decorated),
    JSON.stringify(active),
    "非状态筛选不改变请求参数",
  );
}

{
  const list = [
    candidate({ id: 1, interval: "4h" }),
    candidate({ id: 2, interval: "1h" }),
    candidate({ id: 3, interval: "5m" }),
    candidate({ id: 4, interval: "4h" }),
    candidate({ id: 5, interval: "15m" }),
  ];
  assertEqual(
    JSON.stringify(convergenceIntervals(list)),
    JSON.stringify(["4h", "1h", "15m", "5m"]),
    "周期按默认顺序排列并补未知周期",
  );
  assertEqual(
    JSON.stringify(convergenceIntervals([])),
    JSON.stringify([]),
    "空列表没有周期",
  );
}

{
  const eth4h = candidate({ id: 1, symbol: "ETHUSDT", interval: "4h" });
  const eth1h = candidate({ id: 2, symbol: "ETHUSDT", interval: "1h" });
  const eth15m = candidate({ id: 3, symbol: "ETHUSDT", interval: "15m" });
  const btcSpot = candidate({
    id: 4,
    symbol: "BTCUSDT",
    market: "spot",
    interval: "1h",
  });
  const btcPerp = candidate({
    id: 5,
    symbol: "BTCUSDT",
    market: "usdm",
    interval: "1h",
  });
  const groups = groupCandidates([eth15m, eth1h, btcSpot, eth4h, btcPerp]);
  assertEqual(groups.length, 3, "spot 与 usdm 同 symbol 不合并");
  assertEqual(
    groupOf(groups, "usdm:ETHUSDT").candidates.length,
    3,
    "同一 symbol 的多个周期聚合成一组",
  );
  assertEqual(
    intervalList(groupOf(groups, "usdm:ETHUSDT")),
    "4h,1h,15m",
    "组内周期按固定顺序排列",
  );
  assertEqual(
    groupOf(groups, "spot:BTCUSDT").symbol,
    "BTCUSDT",
    "spot BTC 独立分组",
  );
  assertEqual(
    groupOf(groups, "usdm:BTCUSDT").market,
    "usdm",
    "usdm BTC 独立分组",
  );
  assertEqual(symbolGroupKey(btcPerp), "usdm:BTCUSDT", "分组键是 market:symbol");
  assertEqual(groupCandidates([]).length, 0, "空列表没有分组");
}

{
  const favorite = candidate({
    id: 1,
    interval: "15m",
    favorite: true,
    volume: 1e6,
  });
  const deep = candidate({ id: 2, interval: "4h", volume: 9e8 });
  const mid = candidate({ id: 3, interval: "1h", volume: 5e7 });
  const group = groupOf(
    groupCandidates([mid, favorite, deep]),
    "usdm:ETHUSDT",
  );
  assertEqual(group.representative.id, 1, "关注候选成为代表候选");
  assertEqual(
    group.representative.favorite,
    true,
    "代表候选字段取自该候选本身",
  );
  assertEqual(
    intervalList(group),
    "4h,1h,15m",
    "候选列表顺序独立于代表候选",
  );

  const activeNear = candidate({
    id: 4,
    interval: "4h",
    volume: 1e8,
    bars_to_apex: 2,
  });
  const activeFar = candidate({
    id: 5,
    interval: "1h",
    volume: 1e8,
    bars_to_apex: 30,
  });
  assertEqual(
    groupOf(groupCandidates([activeFar, activeNear]), "usdm:ETHUSDT")
      .representative.id,
    4,
    "同成交额按距顶点升序选代表候选",
  );

  const activeSmall = candidate({ id: 6, interval: "1h", volume: 1e7 });
  const brokenBig = candidate({
    id: 7,
    interval: "4h",
    volume: 9e8,
    state: "broken_out",
  });
  assertEqual(
    groupOf(groupCandidates([brokenBig, activeSmall]), "usdm:ETHUSDT")
      .representative.id,
    6,
    "活跃候选优先于终结候选",
  );

  const single = groupOf(groupCandidates([candidate({ id: 8 })]), "usdm:ETHUSDT");
  assertEqual(single.representative.id, 8, "单周期分组的代表候选是自己");
  assertEqual(single.candidates.length, 1, "单周期分组只有一条候选");
}

{
  // 同一标的同一周期可能并存多条结构（如旧结构已过期、新结构已突破）：都要保留成独立 tab。
  const expiredOld = candidate({
    id: 31,
    interval: "1h",
    state: "expired",
    volume: 9e8,
    updated_at: 200,
  });
  const brokenNew = candidate({
    id: 32,
    interval: "1h",
    state: "broken_out",
    volume: 1e6,
    updated_at: 100,
  });
  const other = candidate({ id: 33, interval: "15m", volume: 1e7 });
  const group = groupOf(
    groupCandidates([expiredOld, other, brokenNew]),
    "usdm:ETHUSDT",
  );
  assertEqual(group.candidates.length, 3, "同周期多条候选全部保留");
  assertEqual(
    group.candidates.map((item) => item.id).join(","),
    "32,31,33",
    "同周期候选相邻排列（未终结在前），再按周期顺序",
  );
  assertEqual(
    group.representative.id,
    33,
    "同周期并存时代表候选仍是全组综合排序第一（活跃 15m）",
  );
  assertEqual(
    new Set(group.candidates.map((item) => item.id)).size,
    group.candidates.length,
    "组内候选 id 不重复",
  );
}

{
  const list = [
    candidate({ id: 1, interval: "3m" }),
    candidate({ id: 2, interval: "15m" }),
    candidate({ id: 3, interval: "2m" }),
    candidate({ id: 4, interval: "5m" }),
  ];
  assertEqual(
    intervalList(groupOf(groupCandidates(list), "usdm:ETHUSDT")),
    "15m,5m,2m,3m",
    "已知周期按 1d→4h→1h→30m→15m→5m，未知周期按字典序附后",
  );
}

{
  const ethFav = candidate({
    id: 1,
    symbol: "ETHUSDT",
    interval: "1h",
    favorite: true,
    volume: 1e7,
  });
  const ethOther = candidate({
    id: 2,
    symbol: "ETHUSDT",
    interval: "4h",
    volume: 5e8,
  });
  const btcBig = candidate({ id: 3, symbol: "BTCUSDT", volume: 9e8 });
  const solSmall = candidate({ id: 4, symbol: "SOLUSDT", volume: 1e6 });
  const sorted = sortGroups(
    groupCandidates([ethFav, ethOther, btcBig, solSmall]),
    null,
  );
  assertEqual(
    groupKeys(sorted),
    "usdm:ETHUSDT,usdm:BTCUSDT,usdm:SOLUSDT",
    "综合：关注组置顶，其余按代表候选成交额降序",
  );
}

{
  const activeGroup = candidate({
    id: 1,
    symbol: "BTCUSDT",
    state: "forming",
    updated_at: 100,
  });
  const expiredNew = candidate({
    id: 2,
    symbol: "ETHUSDT",
    state: "expired",
    updated_at: 9_000,
  });
  const expiredOld = candidate({
    id: 3,
    symbol: "SOLUSDT",
    state: "expired",
    updated_at: 1_000,
  });
  const sorted = sortGroups(
    groupCandidates([expiredOld, expiredNew, activeGroup]),
    null,
  );
  assertEqual(
    groupKeys(sorted),
    "usdm:BTCUSDT,usdm:ETHUSDT,usdm:SOLUSDT",
    "综合：活跃组优先，终结组按代表候选更新时间降序",
  );
  assertEqual(
    compareCandidates(
      candidate({ id: 5, bars_to_apex: 5 }),
      candidate({ id: 6, bars_to_apex: 9 }),
    ) < 0,
    true,
    "综合：同级活跃按距顶点升序",
  );
}

{
  const mixed = groupCandidates([
    candidate({
      id: 1,
      symbol: "SOLUSDT",
      interval: "4h",
      score: 0.99,
      state: "broken_out",
    }),
    candidate({
      id: 2,
      symbol: "SOLUSDT",
      interval: "1h",
      score: 0.5,
      state: "forming",
    }),
  ]);
  const steady = groupCandidates([
    candidate({ id: 3, symbol: "ETHUSDT", score: 0.7 }),
  ]);
  assertEqual(
    groupOf(mixed, "usdm:SOLUSDT").representative.id,
    2,
    "活跃候选代表 SOL 组",
  );
  assertEqual(
    groupKeys(
      sortGroups([...mixed, ...steady], { key: "score", direction: "desc" }),
    ),
    "usdm:ETHUSDT,usdm:SOLUSDT",
    "列排序只看每组代表候选的评分，不受组内更高分周期影响",
  );
  assertEqual(
    groupKeys(
      sortGroups([...mixed, ...steady], { key: "score", direction: "asc" }),
    ),
    "usdm:SOLUSDT,usdm:ETHUSDT",
    "评分升序",
  );
}

{
  const starredLow = groupCandidates([
    candidate({
      id: 1,
      symbol: "ETHUSDT",
      volume: 1e7,
      favorite: true,
      bars_to_apex: 1,
    }),
  ]);
  const richHigh = groupCandidates([
    candidate({
      id: 2,
      symbol: "BTCUSDT",
      volume: 9e8,
      state: "broken_out",
    }),
  ]);
  const mid = groupCandidates([
    candidate({ id: 3, symbol: "SOLUSDT", volume: 5e7, state: "approaching" }),
  ]);
  const groups = [...starredLow, ...richHigh, ...mid];
  assertEqual(
    groupKeys(sortGroups(groups, { key: "volume", direction: "desc" })),
    "usdm:BTCUSDT,usdm:SOLUSDT,usdm:ETHUSDT",
    "成交额降序是纯单键，不关注置顶也不活跃优先",
  );
  assertEqual(
    groupKeys(sortGroups(groups, { key: "volume", direction: "asc" })),
    "usdm:ETHUSDT,usdm:SOLUSDT,usdm:BTCUSDT",
    "成交额升序",
  );
}

{
  const olderKnown = groupCandidates([
    candidate({
      id: 1,
      symbol: "ETHUSDT",
      known_at: 2_000,
      created_at: 1_000,
    }),
  ]);
  const newerCreated = groupCandidates([
    candidate({
      id: 2,
      symbol: "BTCUSDT",
      known_at: 1_000,
      created_at: 2_000,
    }),
  ]);
  assertEqual(
    groupKeys(
      sortGroups([...newerCreated, ...olderKnown], {
        key: "known_at",
        direction: "desc",
      }),
    ),
    "usdm:ETHUSDT,usdm:BTCUSDT",
    "确认时间按 known_at 排序而非 created_at",
  );
}

{
  const eth = candidate({ id: 1, symbol: "ETHUSDT", market: "spot" });
  const btcPerp = candidate({ id: 2, symbol: "BTCUSDT", market: "usdm" });
  const btcSpot = candidate({ id: 3, symbol: "BTCUSDT", market: "spot" });
  assertEqual(
    groupKeys(
      sortGroups(groupCandidates([eth, btcPerp, btcSpot]), {
        key: "symbol",
        direction: "asc",
      }),
    ),
    "spot:BTCUSDT,usdm:BTCUSDT,spot:ETHUSDT",
    "标的按展示别名升序，.P 永续参与比较",
  );
}

{
  const expired = candidate({ id: 1, symbol: "AAAUSDT", state: "expired" });
  const forming = candidate({ id: 2, symbol: "BBBUSDT", state: "forming" });
  const broken = candidate({ id: 3, symbol: "CCCUSDT", state: "broken_out" });
  const approaching = candidate({
    id: 4,
    symbol: "DDDUSDT",
    state: "approaching",
  });
  const invalidated = candidate({
    id: 5,
    symbol: "EEEUSDT",
    state: "invalidated",
  });
  assertEqual(
    groupKeys(
      sortGroups(
        groupCandidates([expired, broken, forming, invalidated, approaching]),
        { key: "state", direction: "asc" },
      ),
    ),
    "usdm:BBBUSDT,usdm:DDDUSDT,usdm:CCCUSDT,usdm:EEEUSDT,usdm:AAAUSDT",
    "状态按阶段升序",
  );
}

{
  const passed = candidate({ id: 1, symbol: "AAAUSDT", bars_to_apex: -3 });
  const far = candidate({ id: 2, symbol: "BBBUSDT", bars_to_apex: 12 });
  const near = candidate({ id: 3, symbol: "CCCUSDT", bars_to_apex: 2 });
  const passedOld = candidate({ id: 4, symbol: "DDDUSDT", bars_to_apex: -8 });
  const groups = groupCandidates([passed, far, near, passedOld]);
  assertEqual(
    groupKeys(sortGroups(groups, { key: "distance", direction: "asc" })),
    "usdm:CCCUSDT,usdm:BBBUSDT,usdm:DDDUSDT,usdm:AAAUSDT",
    "距顶点升序，顶点已过排最后并按代表候选 id 降序兜底",
  );
  assertEqual(
    groupKeys(sortGroups(groups, { key: "distance", direction: "desc" })),
    "usdm:DDDUSDT,usdm:AAAUSDT,usdm:BBBUSDT,usdm:CCCUSDT",
    "距顶点降序，顶点已过最前且按代表候选 id 降序兜底",
  );
}

{
  const first = candidate({ id: 1, symbol: "AAAUSDT", score: 0.8 });
  const second = candidate({ id: 2, symbol: "BBBUSDT", score: 0.8 });
  assertEqual(
    groupKeys(
      sortGroups(groupCandidates([first, second]), {
        key: "score",
        direction: "desc",
      }),
    ),
    "usdm:BBBUSDT,usdm:AAAUSDT",
    "同值按代表候选 id 降序兜底",
  );
  const input = [
    candidate({ id: 5, symbol: "AAAUSDT" }),
    candidate({ id: 6, symbol: "BBBUSDT", bars_to_apex: 3 }),
  ];
  const before = ids(input);
  const filtered = filterCandidates(input, filter());
  const sorted = sortGroups(groupCandidates(filtered), null);
  assertEqual(repIds(sorted), "6,5", "综合排序结果");
  assertEqual(ids(input), before, "不修改入参候选数组");
  const again = sortGroups(groupCandidates(filtered), null);
  assertEqual(repIds(again), repIds(sorted), "两次排序结果一致");
}

{
  const first = toggleConvergenceSort(null, "score");
  assertEqual(first?.key, "score", "首次点击评分列");
  assertEqual(first?.direction, "desc", "评分首点降序");
  const second = toggleConvergenceSort(first, "score");
  assertEqual(second?.direction, "asc", "再点同一列反向");
  assertEqual(toggleConvergenceSort(second, "score"), null, "第三次回到综合");

  assertEqual(
    toggleConvergenceSort(null, "distance")?.direction,
    "asc",
    "距顶点首点升序",
  );
  assertEqual(
    toggleConvergenceSort(null, "symbol")?.direction,
    "asc",
    "标的首点升序",
  );
  assertEqual(
    toggleConvergenceSort(null, "state")?.direction,
    "asc",
    "状态首点升序",
  );
  assertEqual(
    toggleConvergenceSort(null, "known_at")?.direction,
    "desc",
    "确认时间首点降序",
  );
  assertEqual(
    toggleConvergenceSort(null, "volume")?.direction,
    "desc",
    "成交额首点降序",
  );

  const switched = toggleConvergenceSort(first, "volume");
  assertEqual(switched?.key, "volume", "换列生效");
  assertEqual(switched?.direction, "desc", "换列采用新列默认方向");
  const switchedBack = toggleConvergenceSort(
    { key: "volume" as ConvergenceSortKey, direction: "asc" },
    "score",
  );
  assertEqual(switchedBack?.direction, "desc", "换列重置为新列默认方向");
}

{
  const row = candidate({
    id: 7,
    level: "confirmed_6pt",
    state: "broken_out",
    direction: "up",
    breakout_stage: 2,
    breakout_at: 1_700_000_000,
    bars_to_apex: 2,
    apex_time: 1_700_003_600,
    known_at: 1_699_500_000,
    expires_at: 1_700_010_000,
    lower_price: 96,
    upper_price: 103,
    width_start: 20,
    width_end: 12,
    disposition: "handled",
    market: "usdm",
    symbol: "BTCUSDT",
    created_at: 1_699_000_000,
    updated_at: 1_699_900_000,
    anchors: [
      { time: 1_699_000_000, price: 103, kind: "high" },
      { time: 1_699_400_000, price: 96, kind: "low" },
    ],
  });
  const view = buildDetailView(row);
  assertEqual(view.items.length, 12, "详情固定 12 项");
  const byLabel = new Map(view.items.map((item) => [item.label, item.value]));
  assertEqual(byLabel.get("级别"), "6 点确认", "详情级别");
  assertEqual(byLabel.get("状态"), "收敛突破2 ↑", "详情状态");
  assertEqual(byLabel.get("突破等级"), "收敛突破2 ↑", "详情突破等级");
  assertEqual(byLabel.get("收缩比"), "60%（20.00 → 12.00）", "详情收缩比");
  assertEqual(byLabel.get("边界区间"), "96.00 – 103.00", "详情边界区间");
  assertEqual(byLabel.get("距顶点"), "剩 2 根", "详情距顶点");
  assertEqual(byLabel.get("顶点时间"), "11-14 23:13 UTC", "详情顶点时间");
  assertEqual(byLabel.get("确认时间"), "11-09 03:20 UTC", "详情确认时间");
  assertEqual(byLabel.get("过期时间"), "11-15 01:00 UTC", "详情过期时间");
  assertEqual(byLabel.get("突破时间"), "11-14 22:13 UTC", "详情突破时间");
  assertEqual(byLabel.get("当前处置"), "已处理", "详情当前处置");
  assertEqual(byLabel.get("市场"), "U 本位永续", "详情市场");

  assertEqual(view.anchors.length, 2, "锚点数量");
  assertEqual(view.anchors[0]?.kindLabel, "高", "高点锚点标签");
  assertEqual(view.anchors[0]?.price, "103.00", "高点锚点价格");
  assertEqual(view.anchors[0]?.time, "11-03 08:26", "高点锚点时间");
  assertEqual(view.anchors[1]?.kindLabel, "低", "低点锚点标签");
  assertEqual(view.anchors[1]?.price, "96.00", "低点锚点价格");
  assertEqual(
    view.meta,
    "#7 · 首次发现 11-03 08:26 UTC · 更新 11-13 18:26 UTC",
    "详情元信息",
  );

  const sparse = buildDetailView(
    candidate({
      id: 8,
      breakout_stage: 0,
      breakout_at: null,
      lower_price: null,
      upper_price: null,
      anchors: [],
    }),
  );
  const sparseByLabel = new Map(
    sparse.items.map((item) => [item.label, item.value]),
  );
  assertEqual(sparseByLabel.get("突破等级"), "—", "未突破详情显示占位");
  assertEqual(sparseByLabel.get("突破时间"), "—", "无突破时间显示占位");
  assertEqual(sparseByLabel.get("边界区间"), "— – —", "空边界显示占位");
  assertEqual(sparse.anchors.length, 0, "空锚点列表");
}

console.log("convergenceModel: checks passed");