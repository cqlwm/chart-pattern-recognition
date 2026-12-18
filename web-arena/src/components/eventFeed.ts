/** 实时战报列表：按事件类型着色，显示时间、选手与消息。 */

import { h } from "../dom.ts";
import { eventKindLabel, formatTime } from "../format.ts";
import type { ArenaEvent } from "../types.ts";

export function renderEventList(
  events: readonly ArenaEvent[],
  emptyText = "暂无战报",
): HTMLElement {
  const list = h("ul", { class: "event-list" });
  if (events.length === 0) {
    list.append(h("li", { class: "empty-state", text: emptyText }));
    return list;
  }
  for (const event of events) {
    list.append(
      h(
        "li",
        { class: `event-item event-${event.kind}` },
        h("span", { class: "event-time", text: formatTime(event.ts) }),
        h("i", {
          class: "event-dot",
          style: { "background-color": event.agent_color || "#64748b" },
        }),
        h(
          "div",
          { class: "event-body" },
          h(
            "div",
            { class: "event-head" },
            h("span", {
              class: `event-kind kind-${event.kind}`,
              text: eventKindLabel(event.kind),
            }),
            event.agent_name.length > 0
              ? h("span", { class: "event-agent", text: event.agent_name })
              : null,
            event.symbol !== null
              ? h("code", { class: "event-symbol", text: event.symbol })
              : null,
          ),
          h("p", { class: "event-message", text: event.message }),
        ),
      ),
    );
  }
  return list;
}
