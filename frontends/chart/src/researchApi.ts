/** 研究台账只读接口：策略结果面板的「研究记录」页签使用。 */

import { requestJson } from "./api";
import type { TrialsResponse } from "./types";

export function fetchTrials(): Promise<TrialsResponse> {
  return requestJson<TrialsResponse>("/api/research/trials");
}
