/** 展示格式化纯函数测试：数字、百分比、时间、枚举标签。 */

import {
  decisionActionLabel,
  eventKindLabel,
  exitReasonLabel,
  formatCountdown,
  formatDateTime,
  formatDurationShort,
  formatLeverage,
  formatMoney,
  formatOrderIntent,
  formatPct,
  formatPrice,
  formatProfitFactor,
  formatRate,
  formatSignedPct,
  formatSignedUsdt,
  formatStreak,
  formatTime,
  orderSideLabel,
  orderStatusLabel,
  orderTypeLabel,
  periodLabel,
  pnlTone,
  positionSideLabel,
  rankChangeText,
  reviewPeriodLabel,
  secondsUntil,
  statusLabel,
  workJobLabel,
} from "./format.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`format: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

assertEqual(formatMoney(11840), "11,840.00", "千分位金额");
assertEqual(formatMoney(-1234.5), "-1,234.50", "负数金额");
assertEqual(formatMoney(0.38, 4), "0.3800", "自定义小数位");
assertEqual(formatSignedPct(5.8), "+5.80%", "正百分比带加号");
assertEqual(formatSignedPct(-98.8), "-98.80%", "负百分比");
assertEqual(formatSignedPct(0), "0.00%", "零百分比");
assertEqual(formatPct(3.1), "3.10%", "普通百分比");
assertEqual(formatPrice(94000), "94,000.00", "大价格两位小数");
assertEqual(formatPrice(210), "210.00", "百元价格两位小数");
assertEqual(formatPrice(2.4), "2.400", "个位价格三位小数");
assertEqual(formatPrice(0.38), "0.38000", "小价格五位小数");
assertEqual(formatSignedUsdt(83.3), "+83.30 USDT", "正盈亏 USDT");
assertEqual(formatSignedUsdt(-216.2), "-216.20 USDT", "负盈亏 USDT");
assertEqual(formatSignedUsdt(0), "0.00 USDT", "零盈亏 USDT");

assertEqual(formatCountdown(0), "00:00", "倒计时零");
assertEqual(formatCountdown(37), "00:37", "倒计时秒");
assertEqual(formatCountdown(60), "01:00", "倒计时整分");
assertEqual(formatCountdown(3661), "01:01:01", "倒计时小时");
assertEqual(secondsUntil(1_800_000_060, 1_800_000_000_000), 60, "整秒倒计时");
assertEqual(secondsUntil(1_800_000_060, 1_800_000_000_500), 60, "半秒向上取整");
assertEqual(secondsUntil(1_800_000_060, 1_800_000_059_000), 1, "最后一秒");
assertEqual(secondsUntil(1_800_000_060, 1_800_000_061_000), 0, "过期归零");

assertEqual(formatDurationShort(0), "0s", "时长零");
assertEqual(formatDurationShort(45), "45s", "时长秒");
assertEqual(formatDurationShort(180), "3m", "时长分钟");
assertEqual(formatDurationShort(14400), "4h 00m", "时长小时");
assertEqual(formatDurationShort(18300), "5h 05m", "时长小时分钟");

const localTs = Math.floor(new Date(2026, 11, 18, 9, 5).getTime() / 1000);
assertEqual(formatTime(localTs), "09:05", "本地时间");
assertEqual(formatDateTime(localTs), "12-18 09:05", "本地日期时间");

assertEqual(pnlTone(1.2), "up", "正收益色调");
assertEqual(pnlTone(-1.2), "down", "负收益色调");
assertEqual(pnlTone(0), "flat", "零收益色调");
assertEqual(rankChangeText(2), "↑2", "排名上升");
assertEqual(rankChangeText(-1), "↓1", "排名下降");
assertEqual(rankChangeText(0), "—", "排名不变");
assertEqual(formatLeverage(5), "5x", "整数杠杆");
assertEqual(formatLeverage(2.5), "2.5x", "小数杠杆");
assertEqual(formatRate(0.64), "64.0%", "胜率");
assertEqual(formatProfitFactor(2.3), "2.30", "盈亏比");
assertEqual(formatProfitFactor(0), "—", "零盈亏比");
assertEqual(formatStreak(3), "3 连胜", "连胜");
assertEqual(formatStreak(-2), "2 连败", "连败");
assertEqual(formatStreak(0), "—", "无连胜");

assertEqual(statusLabel("trading"), "交易中", "交易状态");
assertEqual(statusLabel("holding"), "持仓中", "持仓状态");
assertEqual(statusLabel("reviewing"), "复盘中", "复盘状态");
assertEqual(statusLabel("working"), "打工中", "打工状态");
assertEqual(statusLabel("bankrupt"), "破产", "破产状态");
assertEqual(workJobLabel("brick"), "搬砖", "搬砖职业");
assertEqual(workJobLabel("delivery"), "送外卖", "外卖职业");
assertEqual(workJobLabel("mining"), "挖矿", "挖矿职业");
assertEqual(workJobLabel("coding"), "写代码", "写代码职业");
assertEqual(eventKindLabel("trade_open"), "开仓", "开仓事件");
assertEqual(eventKindLabel("liquidation"), "爆仓", "爆仓事件");
assertEqual(eventKindLabel("work_end"), "复工", "复工事件");
assertEqual(decisionActionLabel("no_trade"), "观望", "观望决策");
assertEqual(decisionActionLabel("open_long"), "开多", "开多决策");
assertEqual(orderStatusLabel("open"), "挂单中", "挂单状态");
assertEqual(orderStatusLabel("filled"), "已成交", "成交状态");
assertEqual(exitReasonLabel("liquidation"), "强平", "强平原因");
assertEqual(periodLabel("day"), "今日", "日榜");
assertEqual(periodLabel("week"), "本周", "周榜");
assertEqual(periodLabel("season"), "赛季", "赛季榜");
assertEqual(positionSideLabel("long"), "多", "多头");
assertEqual(positionSideLabel("short"), "空", "空头");
assertEqual(orderSideLabel("buy"), "买入", "买入");
assertEqual(orderTypeLabel("limit"), "限价", "限价单");
assertEqual(reviewPeriodLabel("week"), "周度", "周度复盘");
assertEqual(
  formatOrderIntent({ side: "buy", position_side: "long", reduce_only: false }),
  "开多",
  "开多意图",
);
assertEqual(
  formatOrderIntent({ side: "sell", position_side: "short", reduce_only: false }),
  "开空",
  "开空意图",
);
assertEqual(
  formatOrderIntent({ side: "sell", position_side: "long", reduce_only: true }),
  "平多",
  "平多意图",
);
assertEqual(
  formatOrderIntent({ side: "buy", position_side: "short", reduce_only: true }),
  "平空",
  "平空意图",
);

console.log("format.test.ts 通过");
