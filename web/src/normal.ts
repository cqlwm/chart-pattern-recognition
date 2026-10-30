/** 正态分布分位数：只做数值计算，不碰 DOM。
 *
 * 用 Acklam 的有理近似（相对误差 < 1.15e-9），双尾 z 值用于把 FDR 的 M 翻译成
 * “p<0.05 需要多大的 |z|”。上尾与下尾必须分别计算，不能用同一个 alpha 递归回代——
 * 那样 2*(1-p) 会精确还原 alpha，直接栈溢出。
 */

const A = [
  -3.969683028665376e1, 2.209460984245205e2, -2.759285104469687e2,
  1.38357751867269e2, -3.066479806614716e1, 2.506628277459239,
];
const B = [
  -5.447609879822406e1, 1.615858368580409e2, -1.556989798598866e2,
  6.680131188771972e1, -1.328068155288572e1,
];
const C = [
  -7.784894002430293e-3, -3.223964580411365e-1, -2.400758277161838,
  -2.549732539343734, 4.374664141464968, 2.938163982698783,
];
const D = [
  7.784695709041462e-3, 3.224671290700398e-1, 2.445134137142996,
  3.754408661907416,
];
const LOW_BREAK = 0.02425;
const HIGH_BREAK = 1 - LOW_BREAK;

/** 标准正态分位数；p 必须在 (0, 1)。 */
export function inverseNormal(p: number): number {
  if (!(p > 0 && p < 1)) {
    throw new RangeError(`p 必须在 (0,1)，实际 ${p}`);
  }
  if (p < LOW_BREAK) {
    const q = Math.sqrt(-2 * Math.log(p));
    return tailRatio(q);
  }
  if (p > HIGH_BREAK) {
    const q = Math.sqrt(-2 * Math.log(1 - p));
    return -tailRatio(q);
  }
  const q = p - 0.5;
  const r = q * q;
  return (
    ((((((A[0] ?? 0) * r + (A[1] ?? 0)) * r + (A[2] ?? 0)) * r +
      (A[3] ?? 0)) *
      r +
      (A[4] ?? 0)) *
      r +
      (A[5] ?? 0)) *
      q
  ) / (
    (((((B[0] ?? 0) * r + (B[1] ?? 0)) * r + (B[2] ?? 0)) * r +
      (B[3] ?? 0)) *
      r +
      (B[4] ?? 0)) *
      r +
    1
  );
}

/** 双尾显著性 alpha 对应的 |z|。 */
export function twoSidedZ(alpha: number): number {
  return inverseNormal(1 - alpha / 2);
}

function tailRatio(q: number): number {
  // 对正 q 返回负值（下尾），上尾取反。
  return (
    ((((((C[0] ?? 0) * q + (C[1] ?? 0)) * q + (C[2] ?? 0)) * q +
      (C[3] ?? 0)) *
      q +
      (C[4] ?? 0)) *
      q +
      (C[5] ?? 0)) /
    (((((D[0] ?? 0) * q + (D[1] ?? 0)) * q + (D[2] ?? 0)) * q + (D[3] ?? 0)) *
      q +
      1)
  );
}
