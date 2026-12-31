/** 指标 study 的唯一 I/O：POST /api/studies。 */

import { postJson } from "./api.ts";
import type { StudiesRequest } from "./indicatorStudies.ts";
import type { StudiesResponse } from "./types.ts";

export function fetchStudies(
  request: StudiesRequest,
  signal?: AbortSignal,
): Promise<StudiesResponse> {
  return postJson<StudiesResponse>("/api/studies", request, { signal });
}
