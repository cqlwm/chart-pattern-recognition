/** 页面共用 UI 片段：头像、状态徽章、关注按钮、空状态。 */

import { h } from "../dom.ts";
import { statusLabel } from "../format.ts";
import type { AgentStatus } from "../types.ts";

export interface PageOptions {
  followed: ReadonlySet<string>;
  onToggleFollow: (agentId: string) => void;
}

export function avatar(
  initials: string,
  color: string,
  size: "sm" | "md" | "lg" | "xl" = "md",
): HTMLSpanElement {
  return h(
    "span",
    {
      class: `avatar avatar-${size}`,
      style: { "--agent-color": color, "background-color": color },
      ariaLabel: initials,
    },
    initials,
  );
}

export function statusBadge(status: AgentStatus): HTMLSpanElement {
  return h(
    "span",
    { class: `badge status-${status}` },
    h("i", { class: "badge-dot" }),
    statusLabel(status),
  );
}

export function followButton(
  agentId: string,
  followed: ReadonlySet<string>,
  onToggleFollow: (agentId: string) => void,
): HTMLButtonElement {
  const active = followed.has(agentId);
  const button = h(
    "button",
    {
      class: `follow-btn${active ? " active" : ""}`,
      type: "button",
      ariaLabel: active ? `取消关注 ${agentId}` : `关注 ${agentId}`,
    },
    active ? "已关注" : "+ 关注",
  );
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    onToggleFollow(agentId);
  });
  return button;
}

export function emptyState(text: string): HTMLParagraphElement {
  return h("p", { class: "empty-state", text });
}

export function panelHeader(
  title: string,
  extra?: Node | string | null,
): HTMLElement {
  return h(
    "header",
    { class: "panel-head" },
    h("h2", { class: "panel-title", text: title }),
    extra ?? null,
  );
}
