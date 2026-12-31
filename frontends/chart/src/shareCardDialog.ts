/** 分享卡片弹窗：预览、尺寸/范围切换、下载与复制文案。 */

import { copyText } from "./clipboard.ts";
import type { ConfirmRequest } from "./confirmDialog.ts";
import {
  buildContentDraft,
  parseContentDraftTemplate,
  type ContentDraftContext,
  type ContentDraftConvergence,
} from "./contentDraft.ts";
import { buildSocialPostPayload, type SocialPostPayload } from "./socialPost.ts";
import type { SocialPostResult } from "./socialApi.ts";
import type { Market } from "./types.ts";
import {
  defaultShareCardNote,
  defaultShareCardTitle,
  shareCardFilename,
  shareCardPreset,
  shareCardText,
  type ShareCardMeta,
  type ShareCardScope,
  type ShareCardSize,
} from "./shareCard.ts";
import {
  drawShareCard,
  downloadCanvas,
  type ShareCardRenderChart,
} from "./shareCardRender.ts";

export interface ShareCardDialogMetaSource {
  readonly symbol: string;
  readonly market: string;
  readonly marketCode: Market;
  readonly interval: string;
}

export interface ShareCardDialogOptions {
  readonly root: HTMLElement;
  readonly close: HTMLButtonElement;
  readonly size: HTMLSelectElement;
  readonly scope: HTMLSelectElement;
  readonly template: HTMLSelectElement;
  readonly title: HTMLInputElement;
  readonly note: HTMLTextAreaElement;
  readonly preview: HTMLCanvasElement;
  readonly status: HTMLElement;
  readonly download: HTMLButtonElement;
  readonly copy: HTMLButtonElement;
  readonly regenerate: HTMLButtonElement;
  readonly submit: HTMLButtonElement;
  readonly confirm: (request: ConfirmRequest) => Promise<boolean>;
  readonly submitPost: (payload: SocialPostPayload) => Promise<SocialPostResult>;
  readonly getMeta: () => ShareCardDialogMetaSource;
  readonly getCharts: (scope: ShareCardScope) => readonly ShareCardRenderChart[];
  readonly getDraftContext: () => Omit<ContentDraftContext, "convergence">;
  readonly getConvergence: () => Promise<ContentDraftConvergence | null>;
  readonly isTrendMode: () => boolean;
  readonly notify: (message: string) => void;
}

export class ShareCardDialog {
  private readonly options: ShareCardDialogOptions;
  private timestampSeconds = 0;
  private chartsByScope = new Map<ShareCardScope, readonly ShareCardRenderChart[]>();
  private renderQueued = false;
  private draftSeq = 0;
  private submitted = false;

  constructor(options: ShareCardDialogOptions) {
    this.options = options;
    options.close.addEventListener("click", () => this.close());
    options.root.addEventListener("click", (event) => {
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        target.dataset["shareCardClose"] !== undefined
      ) {
        this.close();
      }
    });
    options.root.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        this.close();
      }
    });
    options.size.addEventListener("change", () => this.scheduleRender());
    options.scope.addEventListener("change", () => this.scheduleRender());
    options.template.addEventListener("change", () => {
      void this.generateDraft();
    });
    options.title.addEventListener("input", () => this.scheduleRender());
    options.note.addEventListener("input", () => this.scheduleRender());
    options.download.addEventListener("click", () => this.download());
    options.copy.addEventListener("click", () => {
      void this.copy();
    });
    options.regenerate.addEventListener("click", () => {
      void this.generateDraft();
    });
    options.submit.addEventListener("click", () => {
      void this.submitToQueue();
    });
  }

  open(): void {
    if (this.options.isTrendMode()) {
      this.options.notify("趋势 K 线模式暂不支持分享卡片，请切回时间模式");
      return;
    }
    const meta = this.options.getMeta();
    this.timestampSeconds = Math.floor(Date.now() / 1000);
    this.chartsByScope = new Map();
    this.submitted = false;
    this.options.submit.disabled = false;
    this.options.title.value = defaultShareCardTitle(meta);
    this.options.note.value = defaultShareCardNote();
    this.options.root.hidden = false;
    this.render();
    this.options.title.focus();
    this.options.title.select();
    void this.generateDraft();
  }

  close(): void {
    this.options.root.hidden = true;
    this.setStatus("");
  }

  private currentMeta(): ShareCardMeta {
    const source = this.options.getMeta();
    const title = this.options.title.value.trim();
    const note = this.options.note.value.trim();
    return {
      symbol: source.symbol,
      market: source.market,
      interval: source.interval,
      title: title.length > 0 ? title : defaultShareCardTitle(source),
      note: note.length > 0 ? note : defaultShareCardNote(),
      timestampSeconds: this.timestampSeconds,
    };
  }

  private currentSize(): ShareCardSize {
    return this.options.size.value === "4:5" ? "4:5" : "16:9";
  }

  private currentScope(): ShareCardScope {
    return this.options.scope.value === "all" ? "all" : "active";
  }

  private chartsFor(scope: ShareCardScope): readonly ShareCardRenderChart[] {
    const cached = this.chartsByScope.get(scope);
    if (cached !== undefined) {
      return cached;
    }
    const charts = this.options.getCharts(scope);
    this.chartsByScope.set(scope, charts);
    return charts;
  }

  private scheduleRender(): void {
    if (this.renderQueued) {
      return;
    }
    this.renderQueued = true;
    requestAnimationFrame(() => {
      this.renderQueued = false;
      if (!this.options.root.hidden) {
        this.render();
      }
    });
  }

  private render(): void {
    try {
      const preset = shareCardPreset(this.currentSize());
      const charts = this.chartsFor(this.currentScope());
      drawShareCard(this.options.preview, preset, this.currentMeta(), charts);
      if (charts.length === 0) {
        this.setStatus("当前没有可导出的图表");
      }
    } catch (error) {
      this.setStatus(error instanceof Error ? error.message : "生成分享卡片失败");
    }
  }

  private async generateDraft(): Promise<void> {
    const seq = ++this.draftSeq;
    const template = parseContentDraftTemplate(this.options.template.value);
    let convergence: ContentDraftConvergence | null = null;
    if (template === "convergence") {
      this.setStatus("正在读取收敛候选…");
      try {
        convergence = await this.options.getConvergence();
      } catch {
        convergence = null;
      }
      if (seq !== this.draftSeq) {
        return;
      }
    }

    const context = { ...this.options.getDraftContext(), convergence };
    const draft = buildContentDraft(template, context);
    if (seq !== this.draftSeq) {
      return;
    }
    this.options.title.value = draft.title;
    this.options.note.value = draft.note;
    this.render();

    if (context.lastPrice <= 0) {
      this.setStatus("图表尚未加载，已生成通用草稿");
    } else if (template === "convergence" && convergence === null) {
      this.setStatus("未命中收敛候选，已回退到结构草稿");
    } else {
      this.setStatus("");
    }
  }

  private async submitToQueue(): Promise<void> {
    if (this.submitted) {
      return;
    }
    const source = this.options.getMeta();
    const draft = this.currentMeta();
    let payload: SocialPostPayload;
    try {
      payload = buildSocialPostPayload({
        symbol: draft.symbol,
        market: source.marketCode,
        interval: draft.interval,
        title: draft.title,
        content: draft.note,
        template: parseContentDraftTemplate(this.options.template.value),
        imageDataUrl: this.options.preview.toDataURL("image/png"),
      });
    } catch (error) {
      this.setStatus(error instanceof Error ? error.message : "发帖内容校验失败");
      return;
    }

    const confirmed = await this.options.confirm({
      title: "提交发帖队列",
      message: `将提交「${draft.title}」到发帖队列，包含当前分享卡片图片。提交后需要 Agent 处理队列才会真正发送。`,
      confirmLabel: "提交",
    });
    if (!confirmed || this.submitted) {
      return;
    }

    this.options.submit.disabled = true;
    this.setStatus("正在提交发帖队列…");
    try {
      const result = await this.options.submitPost(payload);
      this.submitted = true;
      this.setStatus(`已提交到发帖队列 #${result.id}，等待 Agent 发送`);
    } catch (error) {
      this.options.submit.disabled = false;
      this.setStatus(error instanceof Error ? error.message : "提交发帖队列失败");
    }
  }

  private download(): void {
    this.render();
    const meta = this.currentMeta();
    const size = this.currentSize();
    downloadCanvas(this.options.preview, shareCardFilename(meta, size));
    this.setStatus("已生成 PNG");
  }

  private async copy(): Promise<void> {
    try {
      await copyText(shareCardText(this.currentMeta()));
      this.setStatus("已复制文案");
    } catch {
      this.setStatus("复制失败，请手动选择文案");
    }
  }

  private setStatus(message: string): void {
    this.options.status.textContent = message;
    this.options.status.hidden = message.length === 0;
  }
}
