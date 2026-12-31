/** 复盘 API：数据集、交易队列、单笔指标与人工标注。 */

import { postJson, requestJson } from "./api";
import type {
  ReviewAnnotation,
  ReviewAnnotationPatch,
  ReviewDatasetListResponse,
  ReviewMetrics,
  ReviewTradesResponse,
} from "./types";

export function fetchReviewDatasets(): Promise<ReviewDatasetListResponse> {
  return requestJson<ReviewDatasetListResponse>("/api/review/datasets");
}

export function fetchReviewTrades(
  datasetId: string,
): Promise<ReviewTradesResponse> {
  return requestJson<ReviewTradesResponse>(
    `/api/review/datasets/${encodeURIComponent(datasetId)}/trades`,
  );
}

export function fetchReviewMetrics(
  datasetId: string,
  tradeId: string,
  interval?: string,
): Promise<ReviewMetrics> {
  const params = new URLSearchParams();
  if (interval !== undefined) {
    params.set("interval", interval);
  }
  const suffix = params.size === 0 ? "" : `?${params.toString()}`;
  return requestJson<ReviewMetrics>(
    `/api/review/datasets/${encodeURIComponent(datasetId)}/trades/${encodeURIComponent(tradeId)}/metrics${suffix}`,
  );
}

export function saveReviewAnnotation(
  datasetId: string,
  patch: ReviewAnnotationPatch,
): Promise<ReviewAnnotation> {
  return postJson<ReviewAnnotation>(
    `/api/review/datasets/${encodeURIComponent(datasetId)}/annotations`,
    patch,
  );
}
