/** 弹窗装配：集中查询设置类对话框元素并构造实例。 */

import { requireElement } from "./dom.ts";
import { ConvergenceSettingsDialog } from "./convergenceSettingsDialog.ts";
import { SettingsDialog } from "./settingsDialog.ts";

export function createSettingsDialog(): SettingsDialog {
  return new SettingsDialog({
    root: requireElement<HTMLElement>("#settings-modal"),
    kind: requireElement<HTMLElement>("#settings-kind"),
    title: requireElement<HTMLElement>("#settings-title"),
    desc: requireElement<HTMLElement>("#settings-desc"),
    body: requireElement<HTMLElement>("#settings-body"),
    reset: requireElement<HTMLButtonElement>("#settings-reset"),
    cancel: requireElement<HTMLButtonElement>("#settings-cancel"),
    close: requireElement<HTMLButtonElement>("#settings-close"),
    apply: requireElement<HTMLButtonElement>("#settings-apply"),
  });
}

export function createConvergenceSettingsDialog(
  onSaved: () => void,
): ConvergenceSettingsDialog {
  return new ConvergenceSettingsDialog({
    root: requireElement<HTMLElement>("#convergence-settings-modal"),
    universe: requireElement<HTMLInputElement>("#convergence-settings-universe"),
    intervals: requireElement<HTMLElement>("#convergence-settings-intervals"),
    error: requireElement<HTMLElement>("#convergence-settings-error"),
    save: requireElement<HTMLButtonElement>("#convergence-settings-save"),
    cancel: requireElement<HTMLButtonElement>("#convergence-settings-cancel"),
    close: requireElement<HTMLButtonElement>("#convergence-settings-close"),
    reset: requireElement<HTMLButtonElement>("#convergence-settings-reset"),
    onSaved,
  });
}
