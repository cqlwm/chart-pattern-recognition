/** 指标 study 的唯一 I/O：POST /api/studies。 */

import { readError } from "./api.ts";
import type { StudiesRequest } from "./indicatorStudies.ts";
import type { StudiesResponse } from "./types.ts";

export async function fetchStudies(
  request: StudiesRequest,
  signal?: AbortSignal,
): Promise<StudiesResponse> {
  const response = await fetch("/api/studies", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    signal,
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as StudiesResponse;
}
