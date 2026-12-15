/** 发帖队列侧栏：查看待发送、已发送与失败记录，并预览卡片。 */

import { copyText } from "./clipboard.ts";
import { requireElementIn } from "./dom.ts";
import { fetchSocialPosts, type SocialPostResult } from "./socialApi.ts";
import {
  contentPreview,
  countByStatus,
  filterSocialPosts,
  formatSocialTime,
  sortSocialPosts,
  statusClass,
  statusLabel,
  type SocialPostFilter,
} from "./socialQueue.ts";

const AUTO_REFRESH_MS = 15_000;
const COPY_RESET_MS = 1_200;
const PREVIEW_LENGTH = 140;

export class SocialPanel {
  private readonly statusEl: HTMLElement;
  private readonly summaryEl: HTMLElement;
  private readonly listEl: HTMLUListElement;
  private readonly emptyEl: HTMLElement;
  private readonly filtersEl: HTMLElement;
  private readonly refreshButton: HTMLButtonElement;

  private mounted = false;
  private open = false;
  private filter: SocialPostFilter = "all";
  private posts: SocialPostResult[] = [];
  private controller: AbortController | null = null;
  private timer: number | null = null;
  private seq = 0;

  constructor(root: HTMLElement) {
    this.statusEl = requireElementIn<HTMLElement>(root, "#social-status");
    this.summaryEl = requireElementIn<HTMLElement>(root, "#social-summary");
    this.listEl = requireElementIn<HTMLUListElement>(root, "#social-list");
    this.emptyEl = requireElementIn<HTMLElement>(root, "#social-empty");
    this.filtersEl = requireElementIn<HTMLElement>(root, "#social-filters");
    this.refreshButton = requireElementIn<HTMLButtonElement>(
      root,
      "#social-refresh",
    );
  }

  mount(): void {
    if (this.mounted) {
      return;
    }
    this.mounted = true;
    this.refreshButton.addEventListener("click", () => {
      void this.refresh();
    });
    this.filtersEl.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const value = target.dataset["status"];
      if (
        value !== "all" &&
        value !== "pending" &&
        value !== "sent" &&
        value !== "failed"
      ) {
        return;
      }
      this.filter = value;
      this.syncFilters();
      this.renderList();
    });
  }

  start(): void {
    if (this.open) {
      return;
    }
    this.open = true;
    void this.refresh();
    this.timer = window.setInterval(() => {
      void this.refresh();
    }, AUTO_REFRESH_MS);
  }

  stop(): void {
    this.open = false;
    this.controller?.abort();
    this.controller = null;
    if (this.timer !== null) {
      window.clearInterval(this.timer);
      this.timer = null;
    }
  }

  async refresh(): Promise<void> {
    if (!this.open) {
      return;
    }
    const seq = ++this.seq;
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    this.setStatus("正在读取发帖队列…");
    try {
      const posts = await fetchSocialPosts(undefined, controller.signal);
      if (seq !== this.seq) {
        return;
      }
      this.posts = posts;
      this.render();
    } catch (error) {
      if (seq !== this.seq || controller.signal.aborted) {
        return;
      }
      this.setStatus(error instanceof Error ? error.message : "读取发帖队列失败");
    } finally {
      if (this.controller === controller) {
        this.controller = null;
      }
    }
  }

  private render(): void {
    const counts = countByStatus(this.posts);
    this.summaryEl.textContent =
      `待发送 ${counts.pending} · 已发送 ${counts.sent} · 失败 ${counts.failed}`;
    this.setStatus(this.posts.length === 0 ? "暂无队列记录" : "已刷新");
    this.syncFilters();
    this.renderList();
  }

  private renderList(): void {
    const visible = sortSocialPosts(
      filterSocialPosts(this.posts, this.filter),
    );
    this.listEl.replaceChildren(...visible.map((post) => this.renderCard(post)));
    this.emptyEl.hidden = visible.length > 0;
    this.emptyEl.textContent =
      this.posts.length === 0 ? "发帖队列为空" : "该状态下没有记录";
  }

  private renderCard(post: SocialPostResult): HTMLElement {
    const item = document.createElement("li");
    item.className = "social-post-card";

    const head = document.createElement("div");
    head.className = "social-post-head";
    const title = document.createElement("strong");
    title.className = "social-post-title";
    title.textContent = post.title;
    const badge = document.createElement("span");
    badge.className = `social-post-badge ${statusClass(post.status)}`;
    badge.textContent = statusLabel(post.status);
    head.append(title, badge);

    const meta = document.createElement("p");
    meta.className = "social-post-meta";
    meta.textContent = `${post.symbol} · ${post.interval} · ${post.template} · ${formatSocialTime(post.created_at)}`;

    const content = document.createElement("p");
    content.className = "social-post-content";
    content.textContent = contentPreview(post.content, PREVIEW_LENGTH);

    item.append(head, meta, content);

    if (post.image_url !== null) {
      const link = document.createElement("a");
      link.className = "social-post-image-link";
      link.href = post.image_url;
      link.target = "_blank";
      link.rel = "noreferrer";
      const image = document.createElement("img");
      image.className = "social-post-image";
      image.src = post.image_url;
      image.alt = `${post.symbol} 分享卡片`;
      image.loading = "lazy";
      link.append(image);
      item.append(link);
    }

    const foot = document.createElement("div");
    foot.className = "social-post-foot";
    if (post.post_url !== null) {
      const link = document.createElement("a");
      link.className = "social-post-link";
      link.href = post.post_url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = "打开帖子";
      foot.append(link);
    } else if (post.status === "pending") {
      const waiting = document.createElement("span");
      waiting.className = "social-post-waiting";
      waiting.textContent = "等待 Agent 发送";
      foot.append(waiting);
    }

    if (post.error !== null) {
      const error = document.createElement("span");
      error.className = "social-post-error";
      error.textContent = `失败：${post.error}`;
      foot.append(error);
    }

    const copy = document.createElement("button");
    copy.className = "ghost-btn";
    copy.type = "button";
    copy.textContent = "复制文案";
    copy.addEventListener("click", () => {
      void this.copyPost(post, copy);
    });
    foot.append(copy);
    item.append(foot);

    return item;
  }

  private async copyPost(post: SocialPostResult, button: HTMLButtonElement): Promise<void> {
    try {
      await copyText(`${post.title}\n\n${post.content}`);
      button.textContent = "已复制";
      window.setTimeout(() => {
        button.textContent = "复制文案";
      }, COPY_RESET_MS);
    } catch {
      button.textContent = "复制失败";
    }
  }

  private syncFilters(): void {
    for (const button of this.filtersEl.querySelectorAll<HTMLButtonElement>(
      "button[data-status]",
    )) {
      const value = button.dataset["status"];
      button.classList.toggle("active", value === this.filter);
    }
  }

  private setStatus(message: string): void {
    this.statusEl.textContent = message;
  }
}
