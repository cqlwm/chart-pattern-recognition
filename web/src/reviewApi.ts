/** 复盘 API：数据集、交易队列、单笔指标与人工标注。 */

import { readError } from "./api";
import type {
  ReviewAnnotation,
  ReviewAnnotationPatch,
  ReviewDatasetListResponse,
  ReviewMetrics,
  ReviewTradesResponse,
} from "./types";

export async function fetchReviewDatasets(): Promise<ReviewDatasetListResponse> {
  const response = await fetch("/api/review/datasets");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as ReviewDatasetListResponse;
}

export async function fetchReviewTrades(
  datasetId: string,
): Promise<ReviewTradesResponse> {
  const response = await fetch(
    `/api/review/datasets/${encodeURIComponent(datasetId)}/trades`,
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as ReviewTradesResponse;
}

export async function fetchReviewMetrics(
  datasetId: string,
  tradeId: string,
  interval?: string,
): Promise<ReviewMetrics> {
  const params = new URLSearchParams();
  if (interval !== undefined) {
    params.set("interval", interval);
  }
  const suffix = params.size === 0 ? "" : `?${params.toString()}`;
  const response = await fetch(
    `/api/review/datasets/${encodeURIComponent(datasetId)}/trades/${encodeURIComponent(tradeId)}/metrics${suffix}`,
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as ReviewMetrics;
}

export async function saveReviewAnnotation(
  datasetId: string,
  patch: ReviewAnnotationPatch,
): Promise<ReviewAnnotation> {
  const response = await fetch(
    `/api/review/datasets/${encodeURIComponent(datasetId)}/annotations`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as ReviewAnnotation;
}
