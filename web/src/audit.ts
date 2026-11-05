import "./research.css";

import {
  type AuditCaseDetail,
  type AuditCaseSummary,
  type AuditFinding,
  type AuditManifest,
  type AuditReview,
  type CaseDeclaration,
  type ManifestStatus,
  type ReviewInput,
  type VerifyReport,
  createAuditReview,
  fetchAuditCase,
  fetchAuditCases,
  freezeAuditCase,
  verifyAuditCase,
} from "./auditApi";

const STATUS_LABEL: Record<ManifestStatus, string> = {
  blocked: "阻塞",
  no_manifest: "未冻结",
  no_review: "待审计",
  valid: "有效",
  expired: "已失效",
};

const CHECK_ITEMS: ReadonlyArray<readonly [string, string]> = [
  ["git_clean", "工作区干净"],
  ["spec_match", "规则文件匹配"],
  ["data_match", "数据窗口匹配"],
  ["outputs_match", "产物哈希匹配"],
];

const statusEl = requireElement<HTMLDivElement>("#status");
const summaryEl = requireElement<HTMLDivElement>("#audit-summary");
const tableEl = requireElement<HTMLDivElement>("#cases");
const detailEl = requireElement<HTMLDivElement>("#detail");
const detailTitleEl = requireElement<HTMLHeadingElement>("#detail-title");
const detailBodyEl = requireElement<HTMLDivElement>("#detail-body");

let cases: AuditCaseSummary[] = [];
let activeId: string | null = null;
let detail: AuditCaseDetail | null = null;
let verify: VerifyReport | null = null;

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className !== undefined) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function shortTime(value: string | null): string {
  return value === null ? "—" : value.replace("T", " ").slice(0, 19);
}

function setStatus(text: string, error = false): void {
  statusEl.textContent = text;
  statusEl.classList.toggle("error", error);
}

function manifestBadge(status: ManifestStatus): HTMLElement {
  return el("span", `status-badge audit-status-${status}`, STATUS_LABEL[status]);
}

async function load(): Promise<void> {
  setStatus("加载中…");
  try {
    const payload = await fetchAuditCases();
    cases = payload.cases;
    renderSummary(payload.as_of);
    renderTable();
    setStatus(payload.as_of === "" ? "尚无冻结指纹" : `as_of ${shortTime(payload.as_of)}`);
  } catch (error) {
    setStatus(errorText(error), true);
    tableEl.replaceChildren(el("p", "empty", "案件加载失败"));
  }
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "请求失败";
}

function renderSummary(asOf: string): void {
  const blocked = cases.filter((item) => item.manifest_status === "blocked").length;
  const attention = cases.filter(
    (item) => item.manifest_status !== "valid" && item.manifest_status !== "blocked",
  ).length;
  summaryEl.textContent = [
    `${cases.length} 个案件`,
    blocked > 0 ? `${blocked} 个阻塞` : "",
    attention > 0 ? `${attention} 个待处理` : "",
    asOf === "" ? "" : `as_of ${shortTime(asOf)}`,
  ]
    .filter((item) => item !== "")
    .join(" · ");
}

function renderTable(): void {
  if (cases.length === 0) {
    tableEl.replaceChildren(el("p", "empty", "evidence/cases.json 为空"));
    return;
  }
  const table = el("table", "grid");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of ["案件", "状态", "指纹", "最近审计", "次数"]) {
    headRow.append(el("th", undefined, label));
  }
  head.append(headRow);

  const body = el("tbody");
  for (const item of cases) {
    const row = el("tr", item.case_id === activeId ? "row selected" : "row");
    row.tabIndex = 0;
    const hash = el(
      "td",
      "mono",
      item.manifest_hash === null ? "—" : item.manifest_hash.slice(0, 8),
    );
    hash.title = item.manifest_hash ?? "";
    const last = el(
      "td",
      "",
      item.last_review === null
        ? "—"
        : `${item.last_review.verdict} · ${item.last_review.status}`,
    );
    row.append(
      el("td", "", item.case_id),
      el("td"),
      hash,
      last,
      el("td", "num", String(item.review_count)),
    );
    row.children[1]?.append(manifestBadge(item.manifest_status));
    row.addEventListener("click", () => {
      void selectCase(item.case_id);
    });
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        void selectCase(item.case_id);
      }
    });
    body.append(row);
  }
  table.append(head, body);
  tableEl.replaceChildren(table);
}

async function selectCase(caseId: string): Promise<void> {
  activeId = caseId;
  verify = null;
  renderTable();
  setStatus("加载案件…");
  try {
    detail = await fetchAuditCase(caseId);
    renderDetail();
    setStatus(`${caseId} · ${STATUS_LABEL[detail.case.manifest_status]}`);
  } catch (error) {
    detailEl.replaceChildren(el("p", "empty", errorText(error)));
    setStatus(errorText(error), true);
  }
}

async function refresh(caseId: string): Promise<void> {
  detail = await fetchAuditCase(caseId);
  renderDetail();
  const payload = await fetchAuditCases();
  cases = payload.cases;
  renderSummary(payload.as_of);
  renderTable();
}

function renderDetail(): void {
  if (detail === null) {
    detailTitleEl.textContent = "选择一个案件";
    detailBodyEl.replaceChildren(
      el("p", "empty", "左侧选择一个案件查看指纹、校验状态与审计记录"),
    );
    return;
  }

  const item = detail;
  detailTitleEl.textContent = item.case.case_id;
  detailBodyEl.replaceChildren();

  const meta = el("p", "desk-note");
  meta.append(
    el("span", undefined, `${item.case.hypothesis_id} · ${item.case.version} · `),
    manifestBadge(item.case.manifest_status),
  );
  detailBodyEl.append(meta);

  if (item.case.blocked_reason !== null) {
    detailBodyEl.append(el("p", "reason", item.case.blocked_reason));
  }

  const actions = el("div", "audit-actions");
  const freezeButton = el("button", "primary", "冻结当前产物");
  freezeButton.type = "button";
  freezeButton.disabled = item.case.blocked_reason !== null;
  freezeButton.addEventListener("click", () => {
    void freeze(item.case.case_id, freezeButton);
  });
  const verifyButton = el("button", "primary", "校验当前产物");
  verifyButton.type = "button";
  verifyButton.disabled = item.manifest === null;
  verifyButton.addEventListener("click", () => {
    void runVerify(item.case.case_id, verifyButton);
  });
  actions.append(freezeButton, verifyButton);
  detailBodyEl.append(actions);

  detailBodyEl.append(declarationBlock(item.declaration));
  if (item.manifest === null) {
    detailBodyEl.append(
      el("p", "empty", item.case.blocked_reason === null
        ? "尚未冻结；先冻结当前产物，审计记录才能绑定指纹"
        : "该案件被阻塞，不能生成指纹"),
    );
  } else {
    detailBodyEl.append(manifestBlock(item.manifest));
    detailBodyEl.append(verifyBlock(verify));
  }
  detailBodyEl.append(reviewBlock(item));
}

function declarationBlock(declaration: CaseDeclaration): HTMLElement {
  const block = el("div", "audit-block");
  block.append(el("h3", undefined, "注册声明"));
  const kv = el("dl", "audit-kv");
  addKv(kv, "规则文件", declaration.spec_path);
  addKv(kv, "spec_hash", declaration.spec_hashes.join(", ") || "—");
  addKv(kv, "复现命令", declaration.command.join(" "));
  if (declaration.data === null) {
    addKv(kv, "数据源", "无");
  } else {
    const series = declaration.data.series
      .map((entry) => `${entry.interval} × ${entry.symbols.length}`)
      .join(" · ");
    addKv(
      kv,
      "数据源",
      `${declaration.data.market} · ${series} · ${declaration.data.window.start} → ${declaration.data.window.end}`,
    );
    addKv(kv, "路径模板", declaration.data.path_template);
  }
  addKv(
    kv,
    "产物",
    declaration.outputs.map((item) => item.path).join(" · ") || "—",
  );
  block.append(kv);
  return block;
}

function manifestBlock(manifest: AuditManifest): HTMLElement {
  const block = el("div", "audit-block");
  block.append(el("h3", undefined, "产物指纹"));

  const kv = el("dl", "audit-kv");
  addKv(kv, "manifest_hash", manifest.manifest_hash);
  addKv(kv, "冻结时间", shortTime(manifest.created_at));
  addKv(
    kv,
    "git",
    `${manifest.git.commit.slice(0, 8)}${manifest.git.dirty ? " · dirty" : " · clean"}`,
  );
  addKv(
    kv,
    "环境",
    `Python ${manifest.environment.python_version} · uv.lock ${fingerprint(manifest.environment.uv_lock_sha256)}`,
  );
  addKv(
    kv,
    "规则文件",
    `${manifest.spec.path} · ${manifest.spec.sha256.slice(0, 12)}… · ${manifest.spec.spec_hashes.join(", ") || "未声明 spec_hash"}`,
  );
  block.append(kv);

  if (manifest.git.dirty_files.length > 0) {
    block.append(
      el("p", "reason", `工作区有未提交改动：${manifest.git.dirty_files.join(" · ")}`),
    );
  }

  if (manifest.data === null) {
    block.append(el("p", "empty", "没有数据指纹"));
  } else {
    const summary = el("p", "sub");
    summary.textContent = `${manifest.data.market} · ${manifest.data.window_start} → ${manifest.data.window_end} · 聚合 ${manifest.data.digest}`;
    block.append(summary);
    block.append(
      smallTable(
        ["数据文件", "根数", "缺根", "缺口率", "指纹"],
        manifest.data.files.map((file) => [
          file.path,
          String(file.rows),
          String(file.missing_bars),
          `${(file.gap_ratio * 100).toFixed(2)}%`,
          file.digest,
        ]),
      ),
    );
  }

  block.append(el("h3", undefined, "产物清单"));
  block.append(
    smallTable(
      ["产物", "类型", "行数", "指纹"],
      manifest.outputs.map((output) => [
        output.path,
        output.kind + (output.append_only ? " · append-only" : ""),
        output.rows === null ? "—" : String(output.rows),
        output.semantic_hash,
      ]),
    ),
  );
  return block;
}

function verifyBlock(report: VerifyReport | null): HTMLElement {
  const block = el("div", "audit-block");
  block.append(el("h3", undefined, "hash-only 校验"));
  if (report === null) {
    block.append(el("p", "sub", "尚未校验；点击上方「校验当前产物」重算哈希"));
    return block;
  }
  const head = el("div", "audit-verify-head");
  head.append(
    el(
      "span",
      report.status === "OK" ? "status-badge audit-status-valid" : "status-badge audit-status-blocked",
      report.status,
    ),
    el("span", "sub", `· ${shortTime(report.verified_at)}`),
  );
  block.append(head);
  block.append(
    smallTable(
      ["检查项", "结果", "详情"],
      report.checks.map((check) => [check.name, check.ok ? "PASS" : "FAIL", check.detail]),
      (check) => (check[1] === "PASS" ? "positive" : "negative"),
    ),
  );
  return block;
}

function reviewBlock(item: AuditCaseDetail): HTMLElement {
  const block = el("div", "audit-block");
  block.append(el("h3", undefined, "人工审计记录"));

  if (item.reviews.length === 0) {
    block.append(el("p", "sub", "还没有审计记录"));
  }
  for (const review of item.reviews) {
    block.append(reviewCard(review));
  }

  if (item.manifest === null) {
    return block;
  }
  block.append(reviewForm(item.case.case_id, item.manifest.manifest_hash));
  return block;
}

function reviewCard(review: AuditReview): HTMLElement {
  const card = el("div", "audit-review");
  const head = el("div", "audit-review-head");
  head.append(
    el(
      "span",
      review.status === "valid" ? "status-badge audit-status-valid" : "status-badge audit-status-expired",
      `${review.verdict} · ${review.status}`,
    ),
    el(
      "span",
      "sub",
      `${review.scope} · ${review.reviewer} · ${shortTime(review.created_at)}`,
    ),
  );
  card.append(head);

  const checks = Object.entries(review.checklist)
    .map(([key, value]) => `${value ? "✓" : "✗"} ${key}`)
    .join(" · ");
  if (checks !== "") {
    card.append(el("p", "sub", checks));
  }
  if (review.sample_ids.length > 0) {
    card.append(el("p", "sub", `样本 ${review.sample_ids.length} 笔`));
  }
  for (const finding of review.findings) {
    card.append(
      el(
        "p",
        finding.severity === "blocker" ? "audit-finding blocker" : "audit-finding",
        `[${finding.severity}] ${finding.where} — ${finding.note}`,
      ),
    );
  }
  return card;
}

function reviewForm(caseId: string, manifestHash: string): HTMLElement {
  const form = el("div", "audit-form");
  form.append(el("h3", undefined, "追加审计"));

  const controls = el("div", "desk-controls");
  const reviewer = el("input");
  reviewer.value = "human";
  reviewer.autocomplete = "off";
  const scope = el("select");
  for (const [value, label] of [
    ["manifest", "指纹"],
    ["samples", "逐笔样本"],
    ["claim", "结论主张"],
  ] as const) {
    const option = el("option", undefined, label);
    option.value = value;
    scope.append(option);
  }
  const verdict = el("select");
  for (const [value, label] of [
    ["pass", "通过"],
    ["concern", "存疑"],
    ["fail", "否决"],
  ] as const) {
    const option = el("option", undefined, label);
    option.value = value;
    verdict.append(option);
  }
  controls.append(
    labelled("审计人", reviewer),
    labelled("范围", scope),
    labelled("结论", verdict),
  );
  form.append(controls);

  const checklist = el("div", "audit-checklist");
  const checklistValues: Record<string, boolean> = {};
  for (const [key, label] of CHECK_ITEMS) {
    const input = el("input");
    input.type = "checkbox";
    input.checked = true;
    checklistValues[key] = true;
    input.addEventListener("change", () => {
      checklistValues[key] = input.checked;
    });
    const wrapper = el("label", "audit-check-item");
    wrapper.append(input, el("span", undefined, label));
    checklist.append(wrapper);
  }
  form.append(checklist);

  const samplesLabel = el(
    "label",
    "audit-field",
    "样本 ID（逗号或换行分隔，scope=samples 时必填）",
  );
  const samples = el("input");
  samples.placeholder = "DOGEUSDT:1793577600";
  samplesLabel.append(samples);

  const findingsLabel = el("label", "audit-field", "发现（每行：严重程度|位置|说明）");
  const findings = el("textarea");
  findings.rows = 3;
  findings.placeholder = "blocker|sample-1|止损落在区间内";
  findingsLabel.append(findings);

  const submit = el("button", "primary", "追加审计记录");
  submit.type = "button";
  const hint = el("p", "sub");

  submit.addEventListener("click", () => {
    submit.disabled = true;
    hint.textContent = "写入中…";
    const payload: ReviewInput = {
      reviewer: reviewer.value.trim() === "" ? "human" : reviewer.value.trim(),
      scope: scope.value,
      verdict: verdict.value,
      checklist: checklistValues,
      sample_ids: samples.value
        .split(/[\s,]+/)
        .map((item) => item.trim())
        .filter((item) => item.length > 0),
      findings: parseFindings(findings.value),
      manifest_hash: manifestHash,
    };
    void createAuditReview(caseId, payload)
      .then(() => refresh(caseId))
      .then(() => setStatus("已追加审计记录"))
      .catch((error: unknown) => {
        hint.textContent = errorText(error);
        setStatus(errorText(error), true);
      })
      .finally(() => {
        submit.disabled = false;
      });
  });

  form.append(samplesLabel, findingsLabel, submit, hint);
  return form;
}

function parseFindings(text: string): AuditFinding[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
    .map((line) => {
      const parts = line.split("|");
      const where = parts[1]?.trim() ?? "未指定";
      const note = parts.slice(2).join("|").trim() || line;
      return { severity: parseSeverity(parts[0]), where, note };
    });
}

function parseSeverity(value: string | undefined): "blocker" | "major" | "minor" {
  if (value === "blocker" || value === "major") {
    return value;
  }
  return "minor";
}

async function freeze(caseId: string, button: HTMLButtonElement): Promise<void> {
  button.disabled = true;
  setStatus("冻结中…");
  try {
    const result = await freezeAuditCase(caseId);
    await refresh(caseId);
    setStatus(result.written ? "已冻结当前产物" : "指纹未变，未追加");
  } catch (error) {
    setStatus(errorText(error), true);
  } finally {
    button.disabled = false;
  }
}

async function runVerify(caseId: string, button: HTMLButtonElement): Promise<void> {
  button.disabled = true;
  setStatus("校验中…");
  try {
    verify = await verifyAuditCase(caseId);
    renderDetail();
    setStatus(verify.status === "OK" ? "校验通过" : `校验失败：${verify.status}`, verify.status !== "OK");
  } catch (error) {
    setStatus(errorText(error), true);
  } finally {
    button.disabled = false;
  }
}

function labelled(text: string, control: HTMLElement): HTMLLabelElement {
  const label = el("label");
  label.append(el("span", undefined, text), control);
  return label;
}

function addKv(list: HTMLDListElement, label: string, value: string): void {
  list.append(el("dt", undefined, label), el("dd", undefined, value));
}

function fingerprint(value: string | null): string {
  if (value === null) {
    return "—";
  }
  return `${value.slice(0, 12)}…`;
}

function smallTable(
  headers: string[],
  rows: string[][],
  tone: (row: string[]) => string = () => "",
): HTMLTableElement {
  const table = el("table", "audit-table");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of headers) {
    headRow.append(el("th", undefined, label));
  }
  head.append(headRow);
  const body = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    const className = tone(row);
    for (const cell of row) {
      tr.append(el("td", className, cell));
    }
    body.append(tr);
  }
  table.append(head, body);
  return table;
}

void load();
