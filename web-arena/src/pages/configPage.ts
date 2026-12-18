/** 系统配置页：LLM 提供商/模型、选手模型分配与引擎/赛季参数。 */

import {
  deleteModel,
  deleteProvider,
  saveAgentConfig,
  saveEngineConfig,
  saveModel,
  saveProvider,
} from "../api.ts";
import { avatar } from "../components/ui.ts";
import {
  cleanNumber,
  engineFormFromConfig,
  engineInputFromForm,
  formatOptionalNumber,
  isValidApiKeyEnv,
  isValidBaseUrl,
  isValidModelId,
  isValidProviderId,
  modelsForProvider,
  parseIntegerInRange,
  parseNumberInRange,
  parseOptionalTemperature,
  type EngineFormValues,
} from "../configModel.ts";
import { clear, h } from "../dom.ts";
import { formatDateTime } from "../format.ts";
import type {
  AgentLLMConfig,
  ArenaConfig,
  LLMModel,
  LLMProvider,
} from "../types.ts";

export interface ConfigPageOptions {
  onReload: () => void;
}

type FeedbackTone = "success" | "error" | "info";
type ShowFeedback = (text: string, tone: FeedbackTone) => void;

interface Flash {
  text: string;
  tone: FeedbackTone;
}

interface SelectOption {
  value: string;
  label: string;
}

type ModelEditing = { mode: "new" } | { mode: "edit"; modelId: string };

let pendingFlash: Flash | null = null;
let selectedProviderId: string | null = null;

function makeButton(
  label: string,
  className: string,
  onClick: () => void,
): HTMLButtonElement {
  const button = h("button", { class: className, type: "button", text: label });
  button.addEventListener("click", onClick);
  return button;
}

async function runAction(
  button: HTMLButtonElement,
  action: () => Promise<void>,
  showFeedback: ShowFeedback,
): Promise<void> {
  button.disabled = true;
  try {
    await action();
  } catch (error) {
    const message = error instanceof Error ? error.message : "操作失败";
    showFeedback(message, "error");
  } finally {
    button.disabled = false;
  }
}

function asyncButton(
  label: string,
  className: string,
  action: () => Promise<void>,
  showFeedback: ShowFeedback,
): HTMLButtonElement {
  const button = h("button", { class: className, type: "button", text: label });
  button.addEventListener("click", () => {
    void runAction(button, action, showFeedback);
  });
  return button;
}

function makeTextInput(value: string, placeholder = ""): HTMLInputElement {
  const input = h("input", { class: "config-input" });
  input.type = "text";
  input.value = value;
  input.placeholder = placeholder;
  return input;
}

function makeNumberInput(
  value: string,
  placeholder = "",
  step = "any",
): HTMLInputElement {
  const input = h("input", { class: "config-input" });
  input.type = "number";
  input.step = step;
  input.value = value;
  input.placeholder = placeholder;
  return input;
}

function makeCheckbox(checked: boolean): HTMLInputElement {
  const input = h("input", { class: "config-checkbox" });
  input.type = "checkbox";
  input.checked = checked;
  return input;
}

function makeSelect(
  options: readonly SelectOption[],
  value: string,
): HTMLSelectElement {
  const select = h("select", { class: "config-select" });
  setSelectOptions(select, options, value);
  return select;
}

function setSelectOptions(
  select: HTMLSelectElement,
  options: readonly SelectOption[],
  preferred: string | null,
): void {
  clear(select);
  for (const option of options) {
    const element = h("option", { text: option.label });
    element.value = option.value;
    select.append(element);
  }
  if (
    preferred !== null &&
    options.some((option) => option.value === preferred)
  ) {
    select.value = preferred;
  } else if (options[0] !== undefined) {
    select.value = options[0].value;
  } else {
    select.value = "";
  }
}

function field(
  labelText: string,
  control: HTMLElement,
  hint?: string,
  extraClass?: string,
): HTMLElement {
  const className =
    extraClass === undefined
      ? "config-field"
      : `config-field ${extraClass}`;
  return h(
    "label",
    { class: className },
    h("span", { class: "config-label", text: labelText }),
    control,
    hint === undefined ? null : h("small", { class: "config-hint", text: hint }),
  );
}

function checkField(
  labelText: string,
  input: HTMLInputElement,
  hint?: string,
): HTMLElement {
  return h(
    "label",
    { class: "config-check-field" },
    input,
    h(
      "span",
      { class: "config-check-text" },
      h("strong", { text: labelText }),
      hint === undefined ? null : h("small", { text: hint }),
    ),
  );
}

function statusPill(
  enabled: boolean,
  enabledText: string,
  disabledText: string,
): HTMLElement {
  return h("span", {
    class: `config-pill ${enabled ? "pill-ok" : "pill-muted"}`,
    text: enabled ? enabledText : disabledText,
  });
}

function keyBadge(provider: LLMProvider): HTMLElement {
  return h("span", {
    class: `config-pill ${
      provider.api_key_available ? "pill-ok" : "pill-warn"
    }`,
    text: provider.api_key_available
      ? `Key 已配置（${provider.api_key_env}）`
      : `缺少环境变量 ${provider.api_key_env}`,
  });
}

function agentStatusBadge(agent: AgentLLMConfig): HTMLElement {
  if (!agent.enabled) {
    return h("span", { class: "config-pill pill-muted", text: "已停用" });
  }
  if (agent.ready) {
    return h("span", { class: "config-pill pill-ok", text: "就绪" });
  }
  return h("span", { class: "config-pill pill-warn", text: "需处理" });
}

function renderProvidersSection(
  data: ArenaConfig,
  options: ConfigPageOptions,
  showFeedback: ShowFeedback,
  isDisposed: () => boolean,
): HTMLElement {
  let creatingProvider = false;
  let modelEditing: ModelEditing | null = null;
  let selected: LLMProvider | null =
    data.providers.find((item) => item.id === selectedProviderId) ??
    data.providers[0] ??
    null;
  if (selected !== null) {
    selectedProviderId = selected.id;
  }

  const listEl = h("div", { class: "provider-list" });
  const editorEl = h("div", { class: "provider-editor" });

  function renderList(): void {
    clear(listEl);
    for (const provider of data.providers) {
      const active =
        !creatingProvider && selected !== null && provider.id === selected.id;
      const item = h(
        "button",
        {
          class: `provider-item${active ? " active" : ""}`,
          type: "button",
        },
        h(
          "div",
          { class: "provider-item-top" },
          h("strong", { text: provider.name }),
          h("span", { class: "provider-id", text: provider.id }),
        ),
        h(
          "div",
          { class: "provider-item-meta" },
          h("span", {
            class: `config-pill ${
              provider.api_key_available ? "pill-ok" : "pill-warn"
            }`,
            text: provider.api_key_available ? "Key 已配置" : "缺少 Key",
          }),
          statusPill(provider.enabled, "启用", "停用"),
          h("span", {
            class: "provider-count",
            text: `${provider.models.length} 个模型`,
          }),
        ),
        h("small", { class: "provider-url", text: provider.base_url }),
      );
      item.addEventListener("click", () => {
        creatingProvider = false;
        modelEditing = null;
        selected = provider;
        selectedProviderId = provider.id;
        renderList();
        renderEditor();
      });
      listEl.append(item);
    }
    listEl.append(
      makeButton("+ 新增提供商", "ghost-btn provider-add-btn", () => {
        creatingProvider = true;
        modelEditing = null;
        renderList();
        renderEditor();
      }),
    );
  }

  function renderModelsTable(
    provider: LLMProvider,
    onEdit: (modelId: string) => void,
  ): HTMLElement {
    if (provider.models.length === 0) {
      return h("p", {
        class: "empty-state",
        text: "该提供商暂无模型，点击「新增模型」添加。",
      });
    }
    const rows = provider.models.map((model) => {
      const editBtn = makeButton("编辑", "ghost-btn tiny-btn", () => {
        onEdit(model.id);
      });
      const deleteBtn = asyncButton(
        "删除",
        "danger-btn tiny-btn",
        async () => {
          const confirmed = window.confirm(
            `确定删除模型「${model.display_name}」(${model.id})？`,
          );
          if (!confirmed) {
            return;
          }
          await deleteModel(provider.id, model.id);
          if (isDisposed()) {
            return;
          }
          pendingFlash = {
            text: `已删除模型 ${model.id}`,
            tone: "success",
          };
          options.onReload();
        },
        showFeedback,
      );
      return h(
        "tr",
        {},
        h("td", {}, h("code", { class: "config-code", text: model.id })),
        h("td", { class: "config-mono", text: model.model_name }),
        h("td", { text: model.display_name }),
        h(
          "td",
          {},
          statusPill(model.enabled, "启用", "停用"),
        ),
        h("td", {
          class: "config-mono",
          text:
            model.temperature === null
              ? "继承"
              : cleanNumber(model.temperature),
        }),
        h("td", { class: "config-mono", text: String(model.sort_order) }),
        h("td", { class: "config-cell-actions" }, editBtn, deleteBtn),
      );
    });
    return h(
      "div",
      { class: "table-wrap" },
      h(
        "table",
        { class: "data-table config-models-table" },
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            h("th", { text: "模型 ID" }),
            h("th", { text: "调用名" }),
            h("th", { text: "展示名" }),
            h("th", { text: "状态" }),
            h("th", { text: "温度覆盖" }),
            h("th", { text: "排序" }),
            h("th", { text: "操作" }),
          ),
        ),
        h("tbody", {}, ...rows),
      ),
    );
  }

  function buildModelForm(
    provider: LLMProvider,
    editing: ModelEditing,
    onCancel: () => void,
  ): HTMLElement {
    const existing: LLMModel | null =
      editing.mode === "edit"
        ? provider.models.find((item) => item.id === editing.modelId) ?? null
        : null;
    const idInput = makeTextInput(existing?.id ?? "", "如 gpt-4o-mini");
    if (existing !== null) {
      idInput.disabled = true;
    }
    const modelNameInput = makeTextInput(
      existing?.model_name ?? "",
      "调用名，如 gpt-4o-mini",
    );
    const displayNameInput = makeTextInput(
      existing?.display_name ?? "",
      "留空则使用调用名",
    );
    const temperatureInput = makeNumberInput(
      formatOptionalNumber(existing?.temperature ?? null),
      "留空继承提供商",
      "0.05",
    );
    const sortOrderInput = makeNumberInput(
      existing === null ? "0" : String(existing.sort_order),
      "0–1000",
      "1",
    );
    const enabledInput = makeCheckbox(existing?.enabled ?? true);
    const saveBtn = asyncButton(
      "保存模型",
      "primary-btn small-btn",
      async () => {
        const modelId =
          existing === null ? idInput.value.trim() : existing.id;
        if (!isValidModelId(modelId)) {
          throw new Error(
            "模型 ID 只能包含小写字母、数字、点、下划线和短横线，且以字母或数字开头（最长 64 字符）",
          );
        }
        const modelName = modelNameInput.value.trim();
        if (modelName.length === 0) {
          throw new Error("模型调用名不能为空");
        }
        const displayRaw = displayNameInput.value.trim();
        const temperature = parseOptionalTemperature(temperatureInput.value);
        const sortOrder = parseIntegerInRange(
          sortOrderInput.value,
          "排序",
          0,
          1000,
        );
        await saveModel(provider.id, modelId, {
          model_name: modelName,
          display_name: displayRaw.length === 0 ? null : displayRaw,
          enabled: enabledInput.checked,
          temperature,
          sort_order: sortOrder,
        });
        if (isDisposed()) {
          return;
        }
        pendingFlash = { text: `已保存模型 ${modelId}`, tone: "success" };
        options.onReload();
      },
      showFeedback,
    );
    return h(
      "div",
      { class: "model-form" },
      h("h4", {
        class: "config-form-title",
        text:
          existing === null
            ? "新增模型"
            : `编辑模型 · ${existing.id}`,
      }),
      h(
        "div",
        { class: "config-form-grid" },
        field(
          "模型 ID",
          idInput,
          "小写字母/数字/._-，创建后不可修改",
        ),
        field("模型调用名", modelNameInput, "发送给 API 的 model 字段"),
        field("展示名", displayNameInput, "竞技场页面展示名称，留空用调用名"),
        field("温度覆盖", temperatureInput, "0–2；留空继承提供商默认温度"),
        field("排序", sortOrderInput, "数字越小越靠前"),
        checkField("启用该模型", enabledInput),
      ),
      h(
        "div",
        { class: "config-actions" },
        saveBtn,
        makeButton("取消", "ghost-btn small-btn", onCancel),
      ),
    );
  }

  function renderEditor(): void {
    clear(editorEl);
    if (creatingProvider) {
      editorEl.append(buildProviderForm(null));
      return;
    }
    if (selected === null) {
      editorEl.append(
        h("p", {
          class: "empty-state",
          text: "暂无提供商，点击左侧「新增提供商」开始配置。",
        }),
      );
      return;
    }
    const current = selected;
    editorEl.append(buildProviderForm(current));
    const modelsBody = h("div", { class: "models-body" });
    const modelsEl = h(
      "div",
      { class: "models-section" },
      h(
        "header",
        { class: "models-head" },
        h(
          "div",
          {},
          h("h3", { class: "config-subtitle", text: "模型列表" }),
          h("p", {
            class: "config-hint",
            text: "一个提供商下可配置多个模型；模型温度留空时继承提供商默认温度。",
          }),
        ),
        makeButton("+ 新增模型", "ghost-btn small-btn", () => {
          modelEditing = { mode: "new" };
          renderModels();
        }),
      ),
      modelsBody,
    );
    editorEl.append(modelsEl);

    function renderModels(): void {
      clear(modelsBody);
      if (modelEditing !== null) {
        const editing = modelEditing;
        modelsBody.append(
          buildModelForm(current, editing, () => {
            modelEditing = null;
            renderModels();
          }),
        );
      }
      modelsBody.append(
        renderModelsTable(current, (modelId) => {
          modelEditing = { mode: "edit", modelId };
          renderModels();
        }),
      );
    }
    renderModels();
  }

  function buildProviderForm(provider: LLMProvider | null): HTMLElement {
    const existing = provider;
    const idInput = makeTextInput(existing?.id ?? "", "如 moonshot");
    if (existing !== null) {
      idInput.disabled = true;
    }
    const nameInput = makeTextInput(existing?.name ?? "", "显示名称");
    const baseUrlInput = makeTextInput(
      existing?.base_url ?? "",
      "https://api.example.com/v1",
    );
    const apiKeyEnvInput = makeTextInput(
      existing?.api_key_env ?? "",
      "如 MOONSHOT_API_KEY",
    );
    const temperatureInput = makeNumberInput(
      existing === null ? "0.2" : cleanNumber(existing.temperature),
      "",
      "0.05",
    );
    const timeoutInput = makeNumberInput(
      existing === null ? "60" : cleanNumber(existing.timeout_seconds),
      "",
      "1",
    );
    const enabledInput = makeCheckbox(existing?.enabled ?? true);
    const saveBtn = asyncButton(
      "保存提供商",
      "primary-btn small-btn",
      async () => {
        const id = existing === null ? idInput.value.trim() : existing.id;
        if (!isValidProviderId(id)) {
          throw new Error(
            "提供商 ID 只能包含小写字母、数字、下划线和短横线，且以字母或数字开头（最长 32 字符）",
          );
        }
        const name = nameInput.value.trim();
        if (name.length === 0) {
          throw new Error("提供商名称不能为空");
        }
        const baseUrl = baseUrlInput.value.trim();
        if (!isValidBaseUrl(baseUrl)) {
          throw new Error("Base URL 必须是合法的 http(s) 地址");
        }
        const apiKeyEnv = apiKeyEnvInput.value.trim();
        if (!isValidApiKeyEnv(apiKeyEnv)) {
          throw new Error(
            "API Key 环境变量名只能包含大写字母、数字和下划线，且不能以数字开头",
          );
        }
        const temperature = parseNumberInRange(
          temperatureInput.value,
          "默认温度",
          0,
          2,
        );
        const timeout = parseNumberInRange(
          timeoutInput.value,
          "超时时间",
          1,
          600,
        );
        await saveProvider(id, {
          name,
          base_url: baseUrl,
          api_key_env: apiKeyEnv,
          enabled: enabledInput.checked,
          temperature,
          timeout_seconds: timeout,
        });
        selectedProviderId = id;
        if (isDisposed()) {
          return;
        }
        pendingFlash = {
          text: existing === null ? `已创建提供商 ${id}` : `已保存提供商 ${id}`,
          tone: "success",
        };
        options.onReload();
      },
      showFeedback,
    );
    const actions = h("div", { class: "config-actions" }, saveBtn);
    if (existing !== null) {
      actions.append(
        asyncButton(
          "删除提供商",
          "danger-btn small-btn",
          async () => {
            const confirmed = window.confirm(
              `确定删除提供商「${existing.name}」及其全部模型？`,
            );
            if (!confirmed) {
              return;
            }
            await deleteProvider(existing.id);
            selectedProviderId = null;
            if (isDisposed()) {
              return;
            }
            pendingFlash = {
              text: `已删除提供商 ${existing.id}`,
              tone: "success",
            };
            options.onReload();
          },
          showFeedback,
        ),
      );
    } else {
      actions.append(
        makeButton("取消", "ghost-btn small-btn", () => {
          creatingProvider = false;
          renderList();
          renderEditor();
        }),
      );
    }
    return h(
      "div",
      { class: "provider-form" },
      h(
        "header",
        { class: "provider-form-head" },
        h(
          "div",
          {},
          h("h3", {
            class: "config-subtitle",
            text:
              existing === null
                ? "新增提供商"
                : `编辑提供商 · ${existing.name}`,
          }),
          h("p", {
            class: "config-hint",
            text:
              existing === null
                ? "提供商 ID 创建后不可修改；API Key 只从环境变量读取。"
                : `ID：${existing.id} · API Key 只从环境变量读取，不落库`,
          }),
        ),
        existing === null ? null : keyBadge(existing),
      ),
      h(
        "div",
        { class: "config-form-grid" },
        field(
          "提供商 ID",
          idInput,
          "小写字母/数字/-/_，最长 32 字符",
        ),
        field("显示名称", nameInput, "例如 OpenAI / DeepSeek"),
        field(
          "Base URL",
          baseUrlInput,
          "OpenAI 兼容 /chat/completions 地址",
          "config-field-wide",
        ),
        field(
          "API Key 环境变量",
          apiKeyEnvInput,
          "只保存环境变量名，不落库；如 OPENAI_API_KEY",
        ),
        field("默认温度", temperatureInput, "0–2，默认 0.2"),
        field("超时时间 (秒)", timeoutInput, "1–600，默认 60"),
        checkField(
          "启用该提供商",
          enabledInput,
          "停用后使用它的选手会显示告警",
        ),
      ),
      actions,
    );
  }

  renderList();
  renderEditor();
  return h(
    "section",
    { class: "panel config-section" },
    h(
      "header",
      { class: "panel-head" },
      h(
        "div",
        {},
        h("h2", { class: "panel-title", text: "LLM 提供商与模型" }),
        h("p", {
          class: "panel-note",
          text: "管理 OpenAI 兼容提供商与旗下模型；一个提供商可配置多个模型，API Key 只从环境变量读取。",
        }),
      ),
      h("span", {
        class: "count-chip",
        text: `${data.providers.length} 提供商`,
      }),
    ),
    h("div", { class: "config-provider-layout" }, listEl, editorEl),
  );
}

function renderAgentCard(
  agent: AgentLLMConfig,
  data: ArenaConfig,
  options: ConfigPageOptions,
  showFeedback: ShowFeedback,
  isDisposed: () => boolean,
): HTMLElement {
  const providerOptions: SelectOption[] = data.providers.map((provider) => ({
    value: provider.id,
    label: `${provider.name} (${provider.id})${
      provider.enabled ? "" : " · 已停用"
    }`,
  }));
  if (!data.providers.some((provider) => provider.id === agent.provider)) {
    providerOptions.unshift({
      value: agent.provider,
      label: `${agent.provider}（不存在）`,
    });
  }
  const providerSelect = makeSelect(providerOptions, agent.provider);
  const modelSelect = h("select", { class: "config-select" });
  const modelHint = h("small", { class: "config-hint" });

  function refreshModels(preferred: string | null): void {
    const models = modelsForProvider(data.providers, providerSelect.value);
    const options: SelectOption[] = models.map((model) => ({
      value: model.id,
      label: `${model.display_name} (${model.model_name})${
        model.enabled ? "" : " · 已停用"
      }`,
    }));
    if (
      preferred !== null &&
      !options.some((option) => option.value === preferred)
    ) {
      options.unshift({
        value: preferred,
        label: `${preferred}（当前配置）`,
      });
    }
    setSelectOptions(modelSelect, options, preferred);
    if (models.length === 0) {
      modelHint.textContent = "该提供商暂无模型，请先在上方添加模型";
      modelHint.className = "config-hint config-hint-warn";
    } else if (models.every((model) => !model.enabled)) {
      modelHint.textContent = "该提供商下的模型均已停用";
      modelHint.className = "config-hint config-hint-warn";
    } else {
      modelHint.textContent = "模型温度留空时继承提供商默认值";
      modelHint.className = "config-hint";
    }
  }

  refreshModels(agent.model);
  providerSelect.addEventListener("change", () => {
    const models = modelsForProvider(data.providers, providerSelect.value);
    const first = models.find((model) => model.enabled) ?? models[0];
    refreshModels(first?.id ?? null);
  });

  const enabledInput = makeCheckbox(agent.enabled);
  const cadenceInput = makeNumberInput(
    String(agent.cadence_ticks),
    "",
    "1",
  );
  const maxStepsInput = makeNumberInput(String(agent.max_steps), "", "1");
  const temperatureInput = makeNumberInput(
    formatOptionalNumber(agent.temperature),
    `留空继承（当前 ${cleanNumber(agent.effective_temperature)}）`,
    "0.05",
  );
  const promptInput = h("textarea", { class: "config-textarea" });
  promptInput.rows = 4;
  promptInput.placeholder = "留空使用默认系统提示词";
  promptInput.value = agent.system_prompt ?? "";

  const warningsEl =
    agent.warnings.length === 0
      ? h("p", {
          class: "config-agent-ready",
          text: `配置就绪 · 当前有效温度 ${cleanNumber(
            agent.effective_temperature,
          )}`,
        })
      : h(
          "ul",
          { class: "config-warnings" },
          ...agent.warnings.map((warning) => h("li", { text: warning })),
        );

  const saveBtn = asyncButton(
    "保存选手配置",
    "primary-btn small-btn",
    async () => {
      const provider = providerSelect.value;
      const model = modelSelect.value;
      if (provider.length === 0) {
        throw new Error("请选择提供商");
      }
      if (model.length === 0) {
        throw new Error("请选择模型（可先在提供商配置中添加模型）");
      }
      const cadence = parseIntegerInRange(
        cadenceInput.value,
        "决策间隔",
        1,
        1440,
      );
      const maxSteps = parseIntegerInRange(
        maxStepsInput.value,
        "单 tick 最大步数",
        1,
        20,
      );
      const temperature = parseOptionalTemperature(temperatureInput.value);
      const promptText = promptInput.value.trim();
      await saveAgentConfig(agent.agent_id, {
        provider,
        model,
        system_prompt: promptText.length === 0 ? null : promptText,
        enabled: enabledInput.checked,
        cadence_ticks: cadence,
        max_steps: maxSteps,
        temperature,
      });
      if (isDisposed()) {
        return;
      }
      pendingFlash = {
        text: `已保存 ${agent.name} 的模型配置`,
        tone: "success",
      };
      options.onReload();
    },
    showFeedback,
  );

  return h(
    "article",
    {
      class: "config-agent-card",
      style: { "--agent-color": agent.color },
    },
    h(
      "header",
      { class: "config-agent-head" },
      avatar(agent.initials, agent.color, "sm"),
      h(
        "div",
        { class: "config-agent-title" },
        h("strong", { text: agent.name }),
        h("small", {
          text: `${agent.persona} · ${agent.model_display_name}`,
        }),
      ),
      agentStatusBadge(agent),
    ),
    h(
      "div",
      { class: "config-form-grid config-agent-grid-form" },
      field("提供商", providerSelect),
      h(
        "label",
        { class: "config-field" },
        h("span", { class: "config-label", text: "模型" }),
        modelSelect,
        modelHint,
      ),
      field("决策间隔 (tick)", cadenceInput, "每 N 个 tick 运行一次，默认 1"),
      field("单 tick 最大步数", maxStepsInput, "1–20，默认 6"),
      field(
        "温度覆盖",
        temperatureInput,
        `留空继承；当前有效温度 ${cleanNumber(agent.effective_temperature)}`,
      ),
    ),
    h(
      "label",
      { class: "config-field" },
      h("span", { class: "config-label", text: "系统提示词" }),
      promptInput,
      h("small", {
        class: "config-hint",
        text: "留空使用内置默认提示词；自定义后完全覆盖默认提示词。",
      }),
    ),
    h(
      "details",
      { class: "config-details" },
      h("summary", { text: "查看默认系统提示词" }),
      h("pre", {
        class: "config-prompt-preview",
        text: agent.default_system_prompt,
      }),
    ),
    h(
      "div",
      { class: "config-agent-foot" },
      checkField("启用该选手", enabledInput),
      warningsEl,
    ),
    h("div", { class: "config-actions" }, saveBtn),
  );
}

function renderAgentsSection(
  data: ArenaConfig,
  options: ConfigPageOptions,
  showFeedback: ShowFeedback,
  isDisposed: () => boolean,
): HTMLElement {
  const readyCount = data.agents.filter((agent) => agent.ready).length;
  return h(
    "section",
    { class: "panel config-section" },
    h(
      "header",
      { class: "panel-head" },
      h(
        "div",
        {},
        h("h2", { class: "panel-title", text: "选手模型配置" }),
        h("p", {
          class: "panel-note",
          text: "为每位选手选择提供商与旗下模型，并配置启用状态、决策间隔、最大步数、温度覆盖与系统提示词。",
        }),
      ),
      h("span", {
        class: "count-chip",
        text: `${readyCount}/${data.agents.length} 就绪`,
      }),
    ),
    h(
      "div",
      { class: "config-agent-grid" },
      ...data.agents.map((agent) =>
        renderAgentCard(agent, data, options, showFeedback, isDisposed),
      ),
    ),
  );
}

function renderEngineSection(
  data: ArenaConfig,
  options: ConfigPageOptions,
  showFeedback: ShowFeedback,
  isDisposed: () => boolean,
): HTMLElement {
  const form = engineFormFromConfig(data.engine);
  const inputs: Record<keyof EngineFormValues, HTMLInputElement> = {
    symbols: makeTextInput(form.symbols, "BTCUSDT, ETHUSDT"),
    initial_balance: makeNumberInput(form.initial_balance),
    taker_fee_pct: makeNumberInput(form.taker_fee_pct),
    maker_fee_pct: makeNumberInput(form.maker_fee_pct),
    slippage_pct: makeNumberInput(form.slippage_pct),
    max_leverage: makeNumberInput(form.max_leverage),
    maintenance_margin_rate_pct: makeNumberInput(
      form.maintenance_margin_rate_pct,
    ),
    funding_interval_hours: makeNumberInput(form.funding_interval_hours),
    default_funding_rate_pct: makeNumberInput(form.default_funding_rate_pct),
    wage_per_hour: makeNumberInput(form.wage_per_hour),
    history_bars: makeNumberInput(form.history_bars, "", "1"),
    max_equity_points: makeNumberInput(form.max_equity_points, "", "1"),
    min_work_seconds_min: makeNumberInput(form.min_work_seconds_min),
    max_work_seconds_hours: makeNumberInput(form.max_work_seconds_hours),
  };
  const saveBtn = asyncButton(
    "保存引擎配置",
    "primary-btn small-btn",
    async () => {
      const values: EngineFormValues = {
        symbols: inputs.symbols.value,
        initial_balance: inputs.initial_balance.value,
        taker_fee_pct: inputs.taker_fee_pct.value,
        maker_fee_pct: inputs.maker_fee_pct.value,
        slippage_pct: inputs.slippage_pct.value,
        max_leverage: inputs.max_leverage.value,
        maintenance_margin_rate_pct: inputs.maintenance_margin_rate_pct.value,
        funding_interval_hours: inputs.funding_interval_hours.value,
        default_funding_rate_pct: inputs.default_funding_rate_pct.value,
        wage_per_hour: inputs.wage_per_hour.value,
        history_bars: inputs.history_bars.value,
        max_equity_points: inputs.max_equity_points.value,
        min_work_seconds_min: inputs.min_work_seconds_min.value,
        max_work_seconds_hours: inputs.max_work_seconds_hours.value,
      };
      const payload = engineInputFromForm(values);
      await saveEngineConfig(payload);
      if (isDisposed()) {
        return;
      }
      pendingFlash = {
        text: "引擎配置已保存；重启 tick 引擎后生效，修改初始资金/标的池/历史根数需重置赛季",
        tone: "success",
      };
      options.onReload();
    },
    showFeedback,
  );
  const defaultsBtn = makeButton(
    "填入默认值",
    "ghost-btn small-btn",
    () => {
      const defaults = engineFormFromConfig(data.engine_defaults);
      const keys = Object.keys(inputs) as Array<keyof EngineFormValues>;
      for (const key of keys) {
        inputs[key].value = defaults[key];
      }
      showFeedback("已填入默认值，点击「保存引擎配置」后生效", "info");
    },
  );
  const updatedText =
    data.engine_updated_at === null
      ? "尚未保存过自定义引擎配置（当前为默认值）"
      : `上次保存：${formatDateTime(data.engine_updated_at)}`;
  return h(
    "section",
    { class: "panel config-section" },
    h(
      "header",
      { class: "panel-head" },
      h(
        "div",
        {},
        h("h2", { class: "panel-title", text: "引擎 / 赛季参数" }),
        h("p", {
          class: "panel-note",
          text: `费率与滑点按百分比填写，资金费间隔按小时填写；${updatedText}。保存后需重启 tick 引擎；初始资金、标的池、历史根数需重置赛季后生效。`,
        }),
      ),
      h("span", { class: "count-chip", text: "tick 60s" }),
    ),
    h(
      "div",
      { class: "config-form-grid config-engine-grid" },
      field(
        "交易标的（逗号分隔）",
        inputs.symbols,
        "Binance USDT-M 永续 symbol，如 BTCUSDT；修改后需重置赛季",
        "config-field-wide",
      ),
      field("初始资金 (USDT)", inputs.initial_balance, "仅重置赛季后生效"),
      field("Taker 费率 (%)", inputs.taker_fee_pct, "市价单与止损单，默认 0.05"),
      field("Maker 费率 (%)", inputs.maker_fee_pct, "限价单与止盈单，默认 0.02"),
      field("滑点 (%)", inputs.slippage_pct, "市价单成交滑点，默认 0.02"),
      field("最大杠杆 (x)", inputs.max_leverage, "1–125，默认 5"),
      field(
        "维持保证金率 (%)",
        inputs.maintenance_margin_rate_pct,
        "强平计算使用，默认 0.5",
      ),
      field(
        "资金费结算间隔 (小时)",
        inputs.funding_interval_hours,
        "默认 8 小时",
      ),
      field(
        "默认资金费率 (%)",
        inputs.default_funding_rate_pct,
        "行情缺失时回退，可为负，默认 0.01",
      ),
      field("打工时薪 (USDT/小时)", inputs.wage_per_hour, "破产打工收入，默认 200"),
      field("历史 K 线根数", inputs.history_bars, "live 初始化/重置时拉取，默认 1440"),
      field(
        "净值曲线保留点数",
        inputs.max_equity_points,
        "默认 2880（48 小时）",
      ),
      field(
        "最短打工时长 (分钟)",
        inputs.min_work_seconds_min,
        "默认 1 分钟",
      ),
      field(
        "最长打工时长 (小时)",
        inputs.max_work_seconds_hours,
        "默认 24 小时，最大 24",
      ),
      field(
        "Tick 周期",
        h("div", {
          class: "config-static",
          text: "60 秒（1m 收盘 K 线，固定）",
        }),
        "tick_seconds 固定为 60",
      ),
    ),
    h("div", { class: "config-actions" }, saveBtn, defaultsBtn),
  );
}

export function renderConfigPage(
  root: HTMLElement,
  data: ArenaConfig,
  options: ConfigPageOptions,
): () => void {
  let disposed = false;
  const isDisposed = (): boolean => disposed;
  const feedback = h("div", { class: "config-feedback", id: "config-feedback" });
  feedback.hidden = true;
  const showFeedback: ShowFeedback = (text, tone) => {
    if (disposed) {
      return;
    }
    feedback.hidden = false;
    feedback.className = `config-feedback config-feedback-${tone}`;
    feedback.textContent = text;
    feedback.scrollIntoView({ block: "nearest" });
  };
  if (pendingFlash !== null) {
    const flash = pendingFlash;
    pendingFlash = null;
    showFeedback(flash.text, flash.tone);
  }
  const modelCount = data.providers.reduce(
    (sum, provider) => sum + provider.models.length,
    0,
  );
  const readyCount = data.agents.filter((agent) => agent.ready).length;
  const allReady = data.agents.length > 0 && readyCount === data.agents.length;
  root.append(
    h(
      "div",
      { class: "page-inner config-page" },
      h(
        "header",
        { class: "page-head" },
        h(
          "div",
          {},
          h("span", { class: "eyebrow", text: "CONFIGURATION" }),
          h("h1", { class: "page-title", text: "系统配置" }),
          h("p", {
            class: "page-sub",
            text: "配置 LLM 提供商与模型、选手模型分配，以及 tick 引擎与赛季参数。API Key 只从环境变量读取，不落库。",
          }),
        ),
        h(
          "div",
          { class: "config-summary" },
          h(
            "span",
            { class: "config-summary-chip" },
            h("strong", { text: String(data.providers.length) }),
            " 提供商",
          ),
          h(
            "span",
            { class: "config-summary-chip" },
            h("strong", { text: String(modelCount) }),
            " 模型",
          ),
          h(
            "span",
            {
              class: `config-summary-chip${allReady ? " summary-ok" : ""}`,
            },
            h("strong", { text: `${readyCount}/${data.agents.length}` }),
            " 选手就绪",
          ),
        ),
      ),
      feedback,
      renderProvidersSection(data, options, showFeedback, isDisposed),
      renderAgentsSection(data, options, showFeedback, isDisposed),
      renderEngineSection(data, options, showFeedback, isDisposed),
    ),
  );
  return () => {
    disposed = true;
  };
}
