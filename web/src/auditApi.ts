import { readError } from "./api";

export type ManifestStatus =
  | "blocked"
  | "no_manifest"
  | "no_review"
  | "valid"
  | "expired";

export type VerifyStatus =
  | "OK"
  | "CODE_CHANGED"
  | "DIRTY_WORKTREE"
  | "SPEC_CHANGED"
  | "DATA_CHANGED"
  | "OUTPUT_CHANGED";

export interface AuditFinding {
  severity: "blocker" | "major" | "minor";
  where: string;
  note: string;
}

export interface AuditReview {
  review_id: string;
  case_id: string;
  manifest_hash: string;
  reviewer: string;
  scope: string;
  verdict: string;
  checklist: Record<string, boolean>;
  sample_ids: string[];
  findings: AuditFinding[];
  created_at: string;
  status: "valid" | "expired";
}

export interface AuditCaseSummary {
  case_id: string;
  hypothesis_id: string;
  version: string;
  spec_path: string;
  command: string[];
  blocked_reason: string | null;
  manifest_hash: string | null;
  manifest_created_at: string | null;
  manifest_status: ManifestStatus;
  review_count: number;
  last_review: AuditReview | null;
}

export interface AuditCasesResponse {
  as_of: string;
  cases: AuditCaseSummary[];
}

export interface DataSeries {
  symbols: string[];
  interval: string;
  step_seconds: number;
}

export interface CaseDeclaration {
  case_id: string;
  hypothesis_id: string;
  version: string;
  spec_path: string;
  spec_hashes: string[];
  command: string[];
  blocked_reason: string | null;
  data: {
    market: string;
    path_template: string;
    window: { start: string; end: string };
    series: DataSeries[];
  } | null;
  outputs: Array<{ path: string; kind: string; append_only: boolean }>;
}

export interface ManifestFile {
  path: string;
  symbol: string;
  interval: string;
  step_seconds: number;
  rows: number;
  first_time: number | null;
  last_time: number | null;
  missing_bars: number;
  gap_ratio: number;
  digest: string;
}

export interface ManifestOutput {
  path: string;
  kind: string;
  rows: number | null;
  append_only: boolean;
  semantic_hash: string;
}

export interface AuditManifest {
  case_id: string;
  hypothesis_id: string;
  version: string;
  manifest_hash: string;
  created_at: string;
  git: { commit: string; dirty: boolean; dirty_files: string[] };
  environment: { python_version: string; uv_lock_sha256: string | null };
  spec: { path: string; sha256: string; spec_hashes: string[] };
  data: {
    market: string;
    window_start: string;
    window_end: string;
    files: ManifestFile[];
    digest: string;
  } | null;
  command: string[];
  outputs: ManifestOutput[];
}

export interface AuditCaseDetail {
  case: AuditCaseSummary;
  declaration: CaseDeclaration;
  manifest: AuditManifest | null;
  reviews: AuditReview[];
}

export interface VerifyCheck {
  name: string;
  ok: boolean;
  detail: string;
}

export interface VerifyReport {
  case_id: string;
  manifest_hash: string;
  status: VerifyStatus;
  checks: VerifyCheck[];
  verified_at: string;
}

export interface FreezeResult {
  case_id: string;
  manifest_hash: string;
  written: boolean;
  manifest: AuditManifest;
}

export interface ReviewInput {
  reviewer: string;
  scope: string;
  verdict: string;
  checklist: Record<string, boolean>;
  sample_ids: string[];
  findings: AuditFinding[];
  manifest_hash: string;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as T;
}

export function fetchAuditCases(): Promise<AuditCasesResponse> {
  return request("/api/audit/cases");
}

export function fetchAuditCase(caseId: string): Promise<AuditCaseDetail> {
  return request(`/api/audit/cases/${encodeURIComponent(caseId)}`);
}

export function freezeAuditCase(caseId: string): Promise<FreezeResult> {
  return request(`/api/audit/cases/${encodeURIComponent(caseId)}/freeze`, {
    method: "POST",
  });
}

export function verifyAuditCase(caseId: string): Promise<VerifyReport> {
  return request(`/api/audit/cases/${encodeURIComponent(caseId)}/verify`, {
    method: "POST",
  });
}

export function createAuditReview(
  caseId: string,
  input: ReviewInput,
): Promise<AuditReview> {
  return request(`/api/audit/cases/${encodeURIComponent(caseId)}/reviews`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
}
