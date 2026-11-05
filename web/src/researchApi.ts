/** 研究台账只读接口：策略结果面板的「研究记录」页签使用。 */

import { readError } from "./api";
import type { TrialsResponse } from "./types";

export async function fetchTrials(): Promise<TrialsResponse> {
  const response = await fetch("/api/research/trials");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as TrialsResponse;
}
