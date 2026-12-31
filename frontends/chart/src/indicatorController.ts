/** 指标控制器：实例增删改、图例行模型、叠加层渲染与 study 拉取/缓存/竞态守卫。 */

import type { ChartQuery } from "./api.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import { errorMessage } from "./feedback.ts";
import { buildIndicatorRenderPlan } from "./indicatorRender.ts";
import {
  canAddIndicatorInstance,
  createIndicatorInstance,
  instanceDisplayName,
  migrateLegacyIndicatorStates,
  parseStoredIndicatorInstances,
  restoreIndicatorInstances,
  sanitizeIndicatorParams,
  serializeIndicatorInstances,
  type IndicatorInstance,
} from "./indicatorInstances.ts";
import {
  buildStudiesRequest,
  collectStudySpecs,
  indexStudyDatasets,
  studiesIdentityMatches,
  studiesWindowMatches,
  studyKey,
  type StudiesRequest,
} from "./indicatorStudies.ts";
import {
  INDICATORS,
  indicatorParamSummary,
  type IndicatorDef,
} from "./indicators.ts";
import type { LegendRowModel } from "./legendView.ts";
import { loadIndicatorStorage, saveIndicatorInstances } from "./prefs.ts";
import {
  chartFrameKey,
  chartScopeKey,
  createStudyWorkspace,
} from "./studyWorkspace.ts";
import type { ChartResponse, StudiesResponse } from "./types.ts";

export interface IndicatorWorkspacePort {
  readonly active: ChartPane;
  visiblePanes(): readonly ChartPane[];
}

export interface IndicatorControllerHost {
  workspace: IndicatorWorkspacePort;
  fetchStudies(
    request: StudiesRequest,
    signal?: AbortSignal,
  ): Promise<StudiesResponse>;
  showToast(message: string): void;
  isAutoRefreshRunning(): boolean;
  onLegendChanged(): void;
  openSettings(instance: IndicatorInstance): void;
}

export interface IndicatorControllerOptions {
  initialInstances?: readonly IndicatorInstance[];
}

/** v2 优先；没有 v2 时懒迁移 v1，写成功后再删旧 key。 */
function restoreFromStorage(): IndicatorInstance[] {
  const storage = loadIndicatorStorage();
  if (storage.current !== null) {
    const parsed = parseStoredIndicatorInstances(storage.current);
    if (parsed !== null) {
      return restoreIndicatorInstances(parsed);
    }
  }
  if (storage.legacy !== null) {
    const migrated = migrateLegacyIndicatorStates(storage.legacy, INDICATORS);
    if (migrated !== null) {
      saveIndicatorInstances(migrated);
      return restoreIndicatorInstances(migrated);
    }
  }
  return restoreIndicatorInstances(null);
}

export class IndicatorController {
  private readonly host: IndicatorControllerHost;
  private readonly instancesValue: IndicatorInstance[];

  constructor(
    host: IndicatorControllerHost,
    options: IndicatorControllerOptions = {},
  ) {
    this.host = host;
    this.instancesValue =
      options.initialInstances === undefined
        ? restoreFromStorage()
        : [...options.initialInstances];
  }

  get instances(): readonly IndicatorInstance[] {
    return this.instancesValue;
  }

  canAdd(def: IndicatorDef): boolean {
    return canAddIndicatorInstance(def, this.instancesValue);
  }

  add(def: IndicatorDef): boolean {
    const instance = createIndicatorInstance(def, this.instancesValue);
    if (instance === null) {
      return false;
    }
    this.instancesValue.push(instance);
    this.persist();
    this.applyEverywhere();
    this.host.onLegendChanged();
    this.syncStudiesEverywhere();
    return true;
  }

  remove(instanceId: string): void {
    const index = this.instancesValue.findIndex(
      (item) => item.instanceId === instanceId,
    );
    if (index < 0) {
      return;
    }
    this.instancesValue.splice(index, 1);
    this.persist();
    this.applyEverywhere();
    this.host.onLegendChanged();
    this.syncStudiesEverywhere();
  }

  toggle(instanceId: string): void {
    const instance = this.instancesValue.find(
      (item) => item.instanceId === instanceId,
    );
    if (instance === undefined) {
      return;
    }
    instance.visible = !instance.visible;
    this.persist();
    this.applyEverywhere();
    this.host.onLegendChanged();
  }

  updateParams(instanceId: string, values: Record<string, number>): void {
    const instance = this.instancesValue.find(
      (item) => item.instanceId === instanceId,
    );
    if (instance === undefined) {
      return;
    }
    instance.params = sanitizeIndicatorParams(instance.def, values);
    this.persist();
    this.applyEverywhere();
    this.host.onLegendChanged();
    this.syncStudiesEverywhere();
  }

  applyEverywhere(): void {
    for (const pane of this.host.workspace.visiblePanes()) {
      this.applyToPane(pane);
    }
  }

  applyToPane(pane: ChartPane): void {
    const data = pane.data;
    if (data === null) {
      pane.view.syncOverlays("ind:", []);
      pane.view.syncMarkerContributions("ind:", []);
      pane.view.syncChanlunLayers("ind:", []);
      pane.view.syncLegChipLayers("ind:", []);
      pane.view.setSupplementalReadouts([]);
      pane.view.setSmcVisible(false);
      pane.view.setSessionVisible(false, true);
      pane.view.setStructureHealth([], false);
      pane.view.setVolume(false, [], null);
      pane.view.setDailyOhlc([], false);
      pane.view.setSqueezeMomentum(false, [], []);
      return;
    }
    const plan = buildIndicatorRenderPlan(
      this.instancesValue,
      pane.studyWorkspace.datasets,
      data.bars,
    );
    pane.view.syncOverlays("ind:", plan.overlays);
    pane.view.syncMarkerContributions("ind:", plan.markers);
    pane.view.syncChanlunLayers("ind:", plan.chanlunLayers);
    pane.view.syncLegChipLayers("ind:", plan.legChipLayers);
    pane.view.setSupplementalReadouts(plan.readouts);
    pane.view.setSmcVisible(plan.smcVisible);
    pane.view.setSessionVisible(plan.session.visible, plan.session.showAsiaRange);
    pane.view.setStructureHealth(
      plan.structureHealth.points,
      plan.structureHealth.visible,
    );
    pane.view.setVolume(
      plan.volume.visible,
      plan.volume.bars,
      plan.volume.instanceId,
    );
    pane.view.setDailyOhlc(plan.dailyOhlc.bars, plan.dailyOhlc.visible);
    pane.view.setSqueezeMomentum(
      plan.squeezeMomentum.visible,
      plan.squeezeMomentum.bars,
      plan.squeezeMomentum.stateMarkers,
    );
  }

  syncStudiesEverywhere(): void {
    for (const pane of this.host.workspace.visiblePanes()) {
      void this.syncStudies(pane, pane.data, pane.query);
    }
  }

  /** 批量拉取单个面板当前窗口的指标 study；显示参数变化不会走到这里。 */
  async syncStudies(
    pane: ChartPane,
    data: ChartResponse | null,
    query: ChartQuery | null,
  ): Promise<void> {
    if (data === null || query === null) {
      pane.studyAbort?.abort();
      pane.studyAbort = null;
      pane.studyWorkspace = createStudyWorkspace();
      this.applyToPane(pane);
      if (pane.id === this.host.workspace.active.id) {
        this.host.onLegendChanged();
      }
      return;
    }

    const specs = collectStudySpecs(this.instancesValue);
    if (specs.length === 0) {
      pane.studyAbort?.abort();
      pane.studyAbort = null;
      pane.studyWorkspace = createStudyWorkspace();
      this.applyToPane(pane);
      if (pane.id === this.host.workspace.active.id) {
        this.host.onLegendChanged();
      }
      return;
    }

    const request = buildStudiesRequest(query, this.instancesValue);
    if (request === null) {
      return;
    }
    const scopeKey = chartScopeKey(query);
    const frameKey = chartFrameKey(data);
    if (
      pane.studyWorkspace.scopeKey !== null &&
      pane.studyWorkspace.scopeKey !== scopeKey
    ) {
      pane.studyAbort?.abort();
      pane.studyAbort = null;
      pane.studyWorkspace = createStudyWorkspace();
    }

    const complete =
      pane.studyWorkspace.scopeKey === scopeKey &&
      pane.studyWorkspace.frameKey === frameKey &&
      pane.studyWorkspace.error === null &&
      specs.every((spec) =>
        pane.studyWorkspace.datasets.has(studyKey(spec)),
      );
    if (complete) {
      return;
    }

    pane.studyAbort?.abort();
    const controller = new AbortController();
    pane.studyAbort = controller;
    const seq = pane.studyWorkspace.seq + 1;
    pane.studyWorkspace = {
      ...pane.studyWorkspace,
      scopeKey,
      frameKey,
      loading: true,
      error: null,
      seq,
    };
    if (pane.id === this.host.workspace.active.id) {
      this.host.onLegendChanged();
    }

    try {
      const response = await this.host.fetchStudies(request, controller.signal);
      if (seq !== pane.studyWorkspace.seq || pane.data !== data) {
        return;
      }
      if (
        !studiesIdentityMatches(response, data) ||
        !studiesWindowMatches(response.window, data.bars)
      ) {
        throw new Error("指标窗口与行情窗口不一致，请重新加载");
      }
      pane.studyWorkspace = {
        scopeKey,
        frameKey,
        datasets: indexStudyDatasets(response.datasets),
        loading: false,
        error: null,
        seq,
      };
      this.applyToPane(pane);
      if (pane.id === this.host.workspace.active.id) {
        this.host.onLegendChanged();
      }
    } catch (error) {
      if (controller.signal.aborted || seq !== pane.studyWorkspace.seq) {
        return;
      }
      pane.studyWorkspace = {
        ...pane.studyWorkspace,
        loading: false,
        error: errorMessage(error),
      };
      this.applyToPane(pane);
      if (pane.id === this.host.workspace.active.id) {
        this.host.onLegendChanged();
        if (!this.host.isAutoRefreshRunning()) {
          this.host.showToast(`指标计算失败：${errorMessage(error)}`);
        }
      }
    }
  }

  /** 生成指标部分的图例行模型，策略部分由策略控制器追加。 */
  legendRows(): LegendRowModel[] {
    const active = this.host.workspace.active;
    return this.instancesValue.map((instance) => {
      const name = instanceDisplayName(
        instance.def,
        this.instancesValue,
        instance.instanceId,
      );
      const study = instance.def.source === "study";
      const status =
        study && active.studyWorkspace.loading
          ? " · 计算中"
          : study && active.studyWorkspace.error !== null
            ? " · 计算失败"
            : "";
      return {
        key: `indicator:${instance.instanceId}`,
        valueHostKey: instance.instanceId,
        color: instance.def.color,
        name,
        meta: indicatorParamSummary(instance.def, instance.params) + status,
        visible: instance.visible,
        active: false,
        warning: study && active.studyWorkspace.error !== null,
        onMain: () => this.host.openSettings(instance),
        onToggle: () => this.toggle(instance.instanceId),
        onSettings: () => this.host.openSettings(instance),
        onRemove: () => this.remove(instance.instanceId),
      };
    });
  }

  private persist(): void {
    saveIndicatorInstances(serializeIndicatorInstances(this.instancesValue));
  }
}
