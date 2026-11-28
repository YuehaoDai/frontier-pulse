import {
  healthNames, initialReplay, pipelineLineage, pipelineModules, reduceReplay, snapshotNames,
} from "../pipeline-model.ts";
import type { PipelineEvent, PipelineHealth, PipelineModel, PipelineNode, ReplayAction } from "../pipeline-model.ts";
import type { View } from "../navigation.ts";
import { action, html, icon, timestamp } from "./dom.ts";
import { pipelineFlow } from "./pipeline-flow.ts";

const format = new Intl.NumberFormat("zh-CN");
const display = (value: string | number | null, missing = "—") =>
  typeof value === "number" ? format.format(value) : value ?? missing;
const marks: Record<PipelineHealth, string> = {
  ok: "●", degraded: "▲", failed: "×", not_run: "○", stale: "◷", unavailable: "—",
};
const stageTime = 3200;

function indicator(health: PipelineHealth, label: string = healthNames[health]) {
  return html("span", { class: "pipeline-state", "data-health": health },
    html("span", { "aria-hidden": "true", class: "pipeline-state-mark" }, marks[health]), label);
}

function decorate(button: HTMLButtonElement, symbol: Parameters<typeof icon>[0], label: string) {
  button.replaceChildren(icon(symbol), html("span", {}, label));
}

export function pipelinePulse(model: PipelineModel, open: () => void) {
  const button = action("", open, { class: "control pipeline-pulse-open", "data-open-pipeline": true });
  button.append(html("span", {}, "打开动态拓扑 / 演播"), icon("arrow"));
  return html("section", { class: "pipeline-pulse", "data-pipeline-pulse": true, "aria-label": "Live Pipeline Pulse" },
    html("div", { class: "pipeline-pulse-label" }, icon("pulse"), html("h2", {}, "Live Pipeline Pulse")),
    html("ol", { class: "pipeline-pulse-track" }, ...model.stages.map((stage, index) => {
      const { count, unit, health } = model.pulse[index];
      return html("li", { "data-health": health }, html("span", { class: "pipeline-pulse-beacon", "aria-hidden": "true" }),
        html("span", { class: "pipeline-pulse-name" }, stage.pulse),
        html("span", { class: "pipeline-pulse-metric" }, html("strong", { class: "mono" }, display(count)),
          html("span", {}, unit)));
    })), button);
}

function inspect(node: PipelineNode, zone: string, stage: string) {
  return [
    html("div", { class: "pipeline-inspector-heading" },
      html("span", { class: "pipeline-code" }, stage), indicator(node.health)),
    html("h3", {}, node.title),
    html("div", { class: "pipeline-inspector-metric", "data-tone": node.tone },
      html("strong", { class: "mono" }, display(node.count, "未上报")), html("span", {}, node.unit)),
    node.description ? html("p", { class: "pipeline-inspector-note" }, node.description) : null,
    node.facts?.length ? html("dl", { class: "pipeline-facts" }, ...node.facts.map(({ label, value }) =>
      html("div", {}, html("dt", {}, label), html("dd", { class: typeof value === "number" || label === "snapshot_id" ? "mono" : null },
        display(value, "未上报"))))) : null,
    node.sources?.length ? html("ul", { class: "pipeline-source-details", "aria-label": "信源状态明细" },
      ...node.sources.map((source) => html("li", {},
        html("div", {}, html("strong", {}, source.label), indicator(source.status)),
        html("span", { class: "muted" }, "最近尝试 ", timestamp(source.attempted_at, zone)),
        source.issue ? html("p", { class: "muted" }, source.issue.message) : null))) : null,
    node.examples?.length ? html("div", { class: "pipeline-examples" },
      html("h4", {}, "代表条目"), html("ul", {}, ...node.examples.map((label) => html("li", {}, label)))) : null,
  ].filter((child) => child !== null);
}

function archiveStatus(model: PipelineModel) {
  const id = model.snapshotIds.length === 1 ? model.snapshotIds[0]
    : model.snapshotIds.length > 1 ? model.snapshotIds.length + " 个版本" : "—";
  return html("div", { class: "pipeline-archive-status" },
    html("p", { class: "pipeline-version mono", title: model.snapshotIds.join(" / "), "aria-label": "snapshot_id " + id }, id),
    html("ul", { "aria-label": "四模块快照状态" }, ...model.snapshots.map(({ module, status, health, pending }) =>
      html("li", { "data-snapshot-status": status }, pipelineModules[module].name,
        indicator(health, pending ? "加载中" : snapshotNames[status])))));
}

function eventRow(event: PipelineEvent, zone: string) {
  return html("li", { class: "pipeline-event", "data-event-stage": event.stage },
    timestamp(event.time, zone),
    html("span", { class: "pipeline-event-module" }, event.module ? pipelineModules[event.module].name : "领域"),
    html("span", { class: "pipeline-event-label" }, event.label),
    html("span", { class: "pipeline-event-count" }, html("strong", { class: "mono" }, display(event.count)), " " + event.unit),
    indicator(event.health));
}

export function pipelineView(model: PipelineModel, app: HTMLElement, navigate: (view: View) => void) {
  const mobile = window.matchMedia?.("(max-width: 759px)");
  const flow = pipelineFlow(model.edges, mobile);
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const nodes = new Map<string, HTMLButtonElement>();
  const modelById = new Map(model.nodes.map((node) => [node.id, node]));
  const lineage = new Map(model.nodes.map(({ id }) => [id, pipelineLineage(model.edges, id)]));
  let pinned: string | null = null;
  let hovered: string | null = null;
  let focused: string | null = null;
  let inline: string | null = null;
  let inspected: string | null = null;
  let replay = initialReplay;
  let renderedStage: number | null = null;
  let timer: number | null = null;
  let cinema = app.hasAttribute("data-pipeline-cinema");
  let fullscreenOwned = document.fullscreenElement === app;

  const playButton = action("", () => advance(replay.mode === "playing" ? "pause" : "play"),
    { class: "control pipeline-play", "data-pipeline-play": true });
  const restart = action("", () => advance("restart"), { class: "control", "data-pipeline-restart": true });
  decorate(restart, "replay", "从头演播");
  const step = action("", () => advance("step"), { class: "control", "data-pipeline-step": true });
  decorate(step, "step", "下一阶段");
  const speed = action("", () => advance("speed"), { class: "control mono", "data-pipeline-speed": true });
  const stageStatus = html("span", { class: "pipeline-stage-status", role: "status" });
  const progress = html("progress", { max: model.stages.length, value: 0, "aria-label": "演播进度", "data-replay-progress": true });
  const cinemaButton = action("", () => setCinema(!cinema, true), { class: "control pipeline-cinema-toggle",
    "data-pipeline-cinema-toggle": true });
  function updateCinemaControl() {
    cinemaButton.setAttribute("aria-pressed", String(cinema));
    decorate(cinemaButton, cinema ? "cinemaExit" : "cinema", cinema ? "退出影院" : "影院模式");
  }
  updateCinemaControl();

  const inspectorBody = html("div", { class: "pipeline-inspector-body", id: "pipeline-node-details", tabindex: 0,
    role: "group", "aria-label": "节点详情" });
  const inspector = html("aside", { class: "panel pipeline-inspector", id: "pipeline-inspector",
    "aria-labelledby": "pipeline-inspector-title" },
  html("header", { class: "pipeline-panel-head" }, html("h2", { id: "pipeline-inspector-title" }, "节点遥测"),
    icon("pulse")), inspectorBody);
  const eventRows = model.telemetry.map((event) => ({ stage: event.stage, row: eventRow(event, model.zone) }));
  const log = html("ol", { class: "pipeline-log", tabindex: 0, "aria-label": "Mission Telemetry 遥测日志",
    "data-pipeline-log": true });

  function nodeCard(node: PipelineNode) {
    const { id, count, title, health } = node;
    const button = action("", () => {
      if (node.view) { navigate(node.view); return; }
      if (mobile?.matches) inline = inline === id ? null : id;
      else pinned = pinned === id ? null : id;
      updateHighlight();
    }, { class: "pipeline-node", "data-pipeline-node": id, "data-tone": node.tone, "data-health": health,
      "aria-label": [title, count === null ? "数据未上报" : display(count) + " " + node.unit,
        id === "firewall" ? "排除源" : count === null && health === "unavailable" ? null : healthNames[health]].filter(Boolean).join("，") });
    nodes.set(id, button);
    const meter = id === "gateway" ? (model.funnel.run ?? model.funnel.evidence)?.rate : null;
    const bar = meter == null ? null : html("span", { class: "pipeline-funnel-meter", "aria-hidden": "true" }, html("span"));
    if (bar) bar.style.setProperty("--retained", ((meter ?? 0) * 100) + "%");
    const points = node.sources?.length ? html("span", { class: "pipeline-source-points", "aria-hidden": "true" },
      ...node.sources.slice(0, 8).map((source) => html("span", { "data-health": source.status }))) : null;
    const moduleIcon = node.module ? pipelineModules[node.module].icon : "broadcast";
    button.append(html("span", { class: "pipeline-node-title" },
      html("span", { class: "pipeline-node-lamp", "aria-hidden": "true" }),
      icon(id === "firewall" || id === "security" ? "shield" : node.view ? moduleIcon : "pulse"),
      html("strong", {}, title), node.view ? icon("arrow", "icon pipeline-node-arrow") : null),
    html("span", { class: "pipeline-node-stats" },
      html("span", { class: "pipeline-node-value" }, html("b", { class: "mono" }, display(count)), html("span", {}, node.unit)), points));
    if (node.caption) button.append(html("span", { class: "pipeline-node-note" }, node.caption));
    if (bar) button.append(bar);
    button.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "touch" || mobile?.matches) return;
      hovered = id;
      updateHighlight();
    });
    button.addEventListener("pointerleave", () => {
      if (hovered !== id) return;
      hovered = null;
      updateHighlight();
    });
    button.addEventListener("focus", () => {
      focused = id;
      hovered = null;
      if (mobile?.matches && node.view && button.matches(":focus-visible")) inline = id;
      updateHighlight();
    });
    button.addEventListener("blur", () => { if (focused === id) focused = null; updateHighlight(); });
    return button;
  }

  const lanes = model.stages.map((stage) =>
    html("section", { class: "pipeline-lane", "data-stage": stage.id, "aria-labelledby": "pipeline-stage-" + stage.id },
      html("header", { class: "pipeline-lane-head" }, icon(stage.icon),
        html("div", {}, html("p", { class: "pipeline-code" }, "0" + stage.id + " / " + stage.key),
          html("h3", { id: "pipeline-stage-" + stage.id }, stage.title))),
      html("div", { class: "pipeline-lane-nodes" },
        ...model.nodes.filter((node) => node.stage === stage.id).map(nodeCard),
        stage.id === 4 ? archiveStatus(model) : null)));
  const board = html("div", { class: "pipeline-topology", "data-pipeline-topology": true }, flow.wires, flow.canvas, ...lanes);
  const sourceLabel = model.domain ? format.format(model.sources.length) + " 个信源 · " +
    format.format(model.sourceCounts.ok) + " 正常" : "等待信源清单";
  const topology = html("section", { class: "panel pipeline-map", "aria-labelledby": "pipeline-map-title" },
    html("header", { class: "pipeline-panel-head" }, html("h2", { id: "pipeline-map-title" }, "动态拓扑"),
      html("span", { class: "pipeline-map-meta" }, sourceLabel)),
    board, html("div", { class: "pipeline-key" },
      html("span", {}, html("i", { "aria-hidden": "true" }), "已知流量"),
      html("span", {}, html("i", { class: "pipeline-key-warn", "aria-hidden": "true" }), "降级 / 陈旧"),
      html("span", {}, html("i", { class: "pipeline-key-quiet", "aria-hidden": "true" }), "零流量 / 未上报"),
      html("span", {}, html("i", { class: "pipeline-key-gold", "aria-hidden": "true" }), "精选"),
      html("span", {}, html("i", { class: "pipeline-key-red", "aria-hidden": "true" }), "安全隔离")));
  const workspace = html("div", { class: "pipeline-workspace" }, topology, inspector);
  const provenance = model.publication === "bootstrap" ? "内置初始快照" : model.publishedAt ? "data 分支快照" : "快照未加载";
  const view = html("div", { class: "pipeline-view" },
    html("header", { class: "pipeline-hero" },
      html("div", { class: "pipeline-hero-title" }, html("span", { class: "pipeline-hero-icon" }, icon("pulse")),
        html("div", {}, html("h1", {}, "情报管线"), html("p", { class: "pipeline-provenance" }, provenance,
          model.manifestCached ? " · 浏览器缓存" : null, model.domain ? " · " + model.domain : null,
          model.publishedAt ? timestamp(model.publishedAt, model.zone) : null))),
      cinemaButton),
    html("section", { class: "panel pipeline-replay", "aria-labelledby": "pipeline-replay-title" },
      html("div", { class: "pipeline-replay-actions" },
        html("h2", { id: "pipeline-replay-title" }, "Replay Pipeline"), playButton, restart, step, speed),
      html("div", { class: "pipeline-progress" }, stageStatus, progress)),
    html("p", { id: "pipeline-output-hint", class: "sr-only" }, "键盘聚焦查看遥测，按 Enter 打开对应视图。"),
    workspace,
    html("section", { class: "panel pipeline-telemetry", "aria-labelledby": "pipeline-telemetry-title" },
      html("header", { class: "pipeline-panel-head" },
        html("h2", { id: "pipeline-telemetry-title" }, icon("pulse"), "Mission Telemetry"),
        html("span", { class: "pipeline-map-meta" }, "快照遥测日志")), log));

  function updateHighlight() {
    const narrow = !!mobile?.matches;
    const id = narrow ? inline ?? focused : hovered ?? focused ?? pinned;
    const selected = id ? lineage.get(id) : undefined;
    for (const [key, button] of nodes) {
      button.toggleAttribute("data-picked", key === id);
      button.toggleAttribute("data-muted", selected?.nodes.has(key) === false);
      if (modelById.get(key)?.view) {
        if (narrow) {
          button.setAttribute("aria-controls", inspector.id);
          button.setAttribute("aria-describedby", "pipeline-output-hint");
        } else {
          button.removeAttribute("aria-controls");
          button.removeAttribute("aria-describedby");
        }
        continue;
      }
      button.setAttribute("aria-controls", inspector.id);
      if (narrow) {
        button.removeAttribute("aria-pressed");
        button.setAttribute("aria-expanded", String(key === inline));
      } else {
        button.removeAttribute("aria-expanded");
        button.setAttribute("aria-pressed", String(key === pinned));
      }
    }
    flow.emphasize(selected?.edges ?? null, replay.stage);
    const detail = modelById.get((narrow ? inline : id) ?? "archive")!;
    const anchor = narrow && inline ? nodes.get(inline) : null;
    inspector.hidden = narrow && !anchor;
    let layoutChanged = false;
    if (anchor && anchor.nextElementSibling !== inspector) {
      anchor.after(inspector);
      layoutChanged = true;
    } else if (!anchor && inspector.parentElement !== workspace) {
      workspace.append(inspector);
      layoutChanged = true;
    }
    if (inspected !== detail.id) {
      inspected = detail.id;
      inspectorBody.replaceChildren(...inspect(detail, model.zone, model.stages[detail.stage - 1].key));
      inspectorBody.scrollTop = 0;
      layoutChanged ||= !!anchor;
    }
    if (layoutChanged) flow.layout();
  }

  function paintReplay() {
    updateHighlight();
    const playing = replay.mode === "playing";
    decorate(playButton, playing ? "pause" : "play", playing ? "暂停" : "播放");
    speed.textContent = replay.speed + "×";
    speed.setAttribute("aria-label", "演播倍速 " + replay.speed + "×，切换到 " + (replay.speed === 1 ? "2×" : "1×"));
    speed.setAttribute("aria-pressed", String(replay.speed === 2));
    step.setAttribute("aria-disabled", String(replay.stage === model.stages.length));
    progress.value = replay.stage;
    const active = model.stages[replay.stage - 1];
    stageStatus.textContent = replay.mode === "overview" ? "准备演播 · 0 / 5" :
      replay.mode === "complete" ? "演播完成 · 5 / 5" : "Stage " + replay.stage + " / 5 · " + active.label;
    for (const [index, lane] of lanes.entries()) {
      lane.dataset.phase = !active ? "overview" : index + 1 === replay.stage ? "active" :
        index + 1 < replay.stage ? "done" : "pending";
    }
    if (renderedStage !== replay.stage) {
      renderedStage = replay.stage;
      log.replaceChildren(...eventRows.filter(({ stage }) => !replay.stage || stage <= replay.stage).map(({ row }) => row));
      log.scrollTop = log.scrollHeight;
    }
  }

  function advance(command: ReplayAction) {
    if (document.hidden && (command === "play" || command === "restart")) return;
    const next = reduceReplay(replay, command);
    if (next === replay) return;
    if (timer !== null) window.clearTimeout(timer);
    replay = next;
    paintReplay();
    timer = replay.mode === "playing"
      ? window.setTimeout(() => advance(document.hidden ? "pause" : "tick"), stageTime / replay.speed) : null;
  }

  function leaveFullscreen() {
    if (document.fullscreenElement === app) void document.exitFullscreen?.().catch(() => {});
  }

  function setCinema(enabled: boolean, focus: boolean) {
    cinema = enabled;
    app.toggleAttribute("data-pipeline-cinema", enabled);
    updateCinemaControl();
    if (enabled && !document.fullscreenElement && app.requestFullscreen) {
      void app.requestFullscreen({ navigationUI: "hide" }).then(() => {
        if (!app.hasAttribute("data-pipeline-cinema")) leaveFullscreen();
      }).catch(() => {});
    } else if (!enabled) leaveFullscreen();
    if (focus) cinemaButton.focus({ preventScroll: true });
  }

  function mount() {
    paintReplay();
    const disposeFlow = flow.mount(board, nodes);
    const visibility = () => { if (document.hidden) advance("pause"); };
    mobile?.addEventListener("change", updateHighlight, { signal });
    document.addEventListener("visibilitychange", visibility, { signal });
    document.addEventListener("fullscreenchange", () => {
      if (document.fullscreenElement === app) fullscreenOwned = true;
      else if (fullscreenOwned) {
        fullscreenOwned = false;
        if (cinema) setCinema(false, true);
      }
    }, { signal });
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (cinema) {
        event.preventDefault();
        setCinema(false, true);
      } else if (pinned || inline) {
        event.preventDefault();
        const trigger = nodes.get(inline ?? pinned!);
        trigger?.focus({ preventScroll: true });
        pinned = null;
        inline = null;
        if (mobile?.matches) focused = null;
        updateHighlight();
      }
    }, { signal });
    return (keepCinema = false) => {
      lifetime.abort();
      disposeFlow();
      if (timer !== null) window.clearTimeout(timer);
      if (cinema && !keepCinema) setCinema(false, false);
    };
  }

  return { view, mount };
}
