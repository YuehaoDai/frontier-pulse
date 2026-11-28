import { cohortQualifier, compareHistory, midrankTable, pareto, rankRuns, runName } from "../analytics.ts";
import type { HistorySample } from "../analytics.ts";
import type { BenchmarkRun, Benchmarks, Cohort, Layer } from "../data/module-schemas.ts";
import { costUnit, formatCost, formatScore, historicalChart, paretoPlot } from "./chart.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, cell, dataTable, empty, evidenceLinks, html, options, panel, summarize, timestamp, toggleGroup } from "./dom.ts";

const layers = { model: "Model", model_harness: "Model×Harness", harness: "Harness" } as const;
const modes = { pareto: "能力 / 成本", percentiles: "多榜百分位" };
export type BenchmarkChoice = {
  layer: Layer; mode: keyof typeof modes; board: string | null; run: string | null; composite: string | null;
  historyOpen: boolean;
};
export const benchmarkChoice = (): BenchmarkChoice => ({
  layer: "model_harness", mode: "pareto", board: null, run: null, composite: null, historyOpen: false,
});

function rubric(board: Cohort, context: ViewContext) {
  const { benchmark, task_set, protocol, fixed_model, fixed_harness, cost_basis } = board;
  const fixed = fixed_model ? " · 固定模型 " + fixed_model.name + " " + fixed_model.version :
    fixed_harness ? " · 固定 Harness " + fixed_harness.name + " " + fixed_harness.version : "";
  return html("dl", { class: "scope" },
    html("div", {}, html("dt", {}, "评测版本"), html("dd", {}, benchmark.name + " · " + benchmark.version)),
    html("div", {}, html("dt", {}, "任务集"), html("dd", {}, task_set.id + " · " + task_set.version +
      (task_set.task_count === null ? "" : " · " + task_set.task_count + " 项"))),
    html("div", {}, html("dt", {}, "运行配置"), html("dd", {}, protocol.settings_id + fixed)),
    html("div", {}, html("dt", {}, "计价口径"), html("dd", {}, cost_basis
      ? costUnit(board) + " · " + cost_basis.metering_id : "未公布",
    cost_basis?.pricing_at ? html("span", { class: "small muted" }, " · 定价时点 ",
      timestamp(cost_basis.pricing_at, context.domain?.timezone ?? "UTC")) : null)));
}

function compositePanel(snapshot: Benchmarks, choice: BenchmarkChoice, context: ViewContext) {
  const composites = snapshot.composites.filter((item) => item.layer === choice.layer);
  if (!composites.length) return panel("多榜百分位", empty("当期暂无同层合成榜"));
  const selected = composites.find((item) => item.id === choice.composite) ?? composites[0];
  choice.composite = selected.id;
  const select = html("select", { class: "control", "aria-label": "合成榜" });
  options(select, composites.map((item) => [item.id, item.label]), selected.id);
  const content = html("div");
  const render = () => {
    const composite = composites.find((item) => item.id === select.value)!;
    choice.composite = composite.id;
    const { components, rows } = midrankTable(composite, snapshot.cohorts);
    const labels = components.map((item) => item.board.benchmark.name + " " + item.board.benchmark.version);
    const details = html("details", { class: "composite-method", open: true }, summarize("组件榜与计算口径"),
      html("div", { class: "panel-body small" },
        html("p", { class: "muted" }, "并列中位秩 · " + composite.method),
        html("ul", {}, ...components.map((item, index) => html("li", {},
          labels[index] + " · " + item.weight_pct + "% · n=" + item.sampleCount,
          html("div", { class: "byline" }, ...evidenceLinks(item.board.runs[0]?.evidence.slice(0, 1) ?? [],
            context.domain?.source_health ?? [], true)))))));
    const value = (number: number | null) => number === null ? "—" : number.toFixed(1);
    const entries = rows.map((item) => html("tr", { role: "row", "data-composite-id": item.id },
      cell("运行", html("strong", {}, item.name)), ...item.values.map((number, index) => cell(labels[index], value(number), true)),
      cell("覆盖", item.coverage + "/" + components.length, true), cell("合成百分位", value(item.combined), true)));
    content.replaceChildren(details, rows.length
      ? dataTable(["运行", ...labels, "覆盖", "合成百分位"], entries, "多榜百分位", labels.map((_, i) => i + 1)
        .concat(labels.length + 1, labels.length + 2)) : empty());
  };
  select.addEventListener("change", render);
  render();
  return panel("多榜百分位", content, select);
}

type HistoryLoader = (signal: AbortSignal) => Promise<HistorySample[]>;

export function benchmarks(context: ViewContext, choice: BenchmarkChoice, history: HistoryLoader) {
  const entry = context.state.modules.benchmarks;
  const snapshot = entry.snapshot;
  const lead = hero("榜单实验室", "Benchmark Lab", "benchmarks", context);
  const body = html("div", { class: "stack benchmark-body" });
  const boardControls = html("div", { class: "filter-line board-line" });
  const select = html("select", { class: "control", id: "benchmark-board", "aria-label": "榜单 / 版本" });
  const boardMeta = html("div", { class: "filter-line scope-line" });
  boardControls.append(html("label", { class: "board-choice" },
    html("span", { class: "filter-label", "aria-hidden": "true" }, "榜单 / 版本"), select));
  const layerBar = toggleGroup("排名实体层级", "layer", layers, choice.layer, (value) => {
    if (Object.hasOwn(layers, value) && value !== choice.layer) {
      choice.layer = value as Layer;
      choice.board = null;
      choice.run = null;
      choice.composite = null;
    }
    render();
  });
  const modeBar = toggleGroup("榜单分析方式", "benchmark-mode", modes, choice.mode, (value) => {
    if (value === "pareto" || value === "percentiles") choice.mode = value;
    render();
  });
  const topBar = html("div", { class: "filters" },
    html("div", { class: "filter-line analysis-filters" }, layerBar.group, modeBar.group), boardControls, boardMeta);
  const view = html("div", { class: "benchmark-view" }, lead, moduleNotice(entry, context), topBar, body);
  let unmountPlot: (() => void) | undefined;
  let cachedHistory: HistorySample[] | null = null;
  let fetching = false;
  let updateHistory: (() => void) | undefined;
  const controller = new AbortController();

  function loadHistory() {
    if (fetching || cachedHistory !== null) { updateHistory?.(); return; }
    fetching = true;
    updateHistory?.();
    void history(controller.signal).then((samples) => {
      if (controller.signal.aborted) return;
      cachedHistory = samples;
      fetching = false;
      updateHistory?.();
    });
  }

  select.addEventListener("change", () => { choice.board = select.value; choice.run = null; render(); });

  function render() {
    unmountPlot?.();
    unmountPlot = undefined;
    updateHistory = undefined;
    const boards = snapshot?.cohorts.filter((board) => board.layer === choice.layer) ?? [];
    const board = boards.find((board) => board.id === choice.board) ?? boards[0];
    choice.board = board?.id ?? null;
    options(select, boards.map((item) => [
      item.id, [item.benchmark.name, item.benchmark.version, cohortQualifier(item)].filter(Boolean).join(" · "),
    ]), choice.board);
    select.disabled = !board;
    boardControls.hidden = choice.mode !== "pareto";
    boardMeta.hidden = choice.mode !== "pareto" || !board;
    boardMeta.replaceChildren(...(board ? [rubric(board, context)] : []));
    if (!snapshot) {
      body.replaceChildren(unavailable(entry, context));
      return;
    }
    if (choice.mode === "percentiles") {
      body.replaceChildren(compositePanel(snapshot, choice, context));
      return;
    }
    if (!board) {
      choice.run = null;
      body.replaceChildren(panel("快照排名", empty(snapshot.cohorts.length ? "当期暂无记录 · 当前层级" : "当期暂无记录")));
      return;
    }
    renderBoard(board, snapshot);
  }

  function renderBoard(board: Cohort, snapshot: Benchmarks) {
    const ranked = rankRuns(board);
    const analysis = pareto(board);
    if (!ranked.some((item) => item.run.subject_id === choice.run)) choice.run = ranked[0]?.run.subject_id ?? null;
    const details = html("div", { class: "panel-body run-summary", "aria-live": "polite" });
    const rows = new Map<string, { row: HTMLTableRowElement; button: HTMLButtonElement }>();
    const sources = context.domain?.source_health ?? [];
    const zone = context.domain?.timezone ?? "UTC";

    function frontStatus(run: BenchmarkRun) {
      if (run.score === null) return "缺得分";
      if (run.cost === null) return "缺成本";
      return analysis.front.has(run.subject_id) ? "◆ 前沿" : "○ 被支配";
    }
    function designation(run: BenchmarkRun) {
      return [frontStatus(run), analysis.lowestCost.has(run.subject_id) ? "最低成本" : null,
        analysis.knee === run.subject_id ? "甜点" : null].filter(Boolean).join(" · ");
    }

    function selectRun(id: string | null) {
      choice.run = id;
      plot.select(id);
      for (const [key, { row, button }] of rows) {
        row.dataset.selected = String(key === id);
        button.setAttribute("aria-pressed", String(key === id));
      }
      const item = ranked.find((item) => item.run.subject_id === id);
      if (!item) {
        details.replaceChildren(html("p", { class: "muted" }, "当期暂无记录"));
      } else {
        const { run, rank, calculated } = item;
        const scope = board.cost_basis?.scope ?? "未公布";
        const price = board.cost_basis?.input_token_share;
        const sameRank = rank !== null && ranked.filter((item) => item.rank === rank && item.calculated === calculated).length > 1;
        const versions = [run.model ? "模型版本 " + run.model.version : "", run.harness ? "Harness 版本 " + run.harness.version : ""]
          .filter(Boolean).join(" · ");
        details.replaceChildren(html("span", { class: "tag " + (analysis.front.has(run.subject_id) ? "accent" : "info") },
          designation(run)), html("h3", { id: "run-title" }, runName(run)),
        html("dl", { class: "run-metrics" },
          html("div", {}, html("dt", {}, board.metric.label), html("dd", { class: "mono" }, formatScore(run.score, board))),
          html("div", {}, html("dt", {}, costUnit(board)), html("dd", { class: "mono" }, formatCost(run.cost)))),
        html("div", { class: "run-extras" },
          html("p", {}, "排名 " + (rank ?? "—") + (calculated ? " · 按得分计算" : "") + (sameRank ? " · 并列" : "")),
          html("p", {}, versions),
          html("p", {}, "运行口径 · " + board.protocol.description),
          html("p", {}, [board.protocol.evaluator_version, board.protocol.environment_id,
            board.protocol.settings_id, board.protocol.budget_id].join(" · ")),
          html("p", {}, "成本范围 · " + scope + (price == null ? "" : " · 输入占比 " + price * 100 + "%")),
          html("p", {}, "取样 ", timestamp(run.evidence[0]?.observed_at ?? snapshot.generated_at, zone)),
          (run.started_tasks !== null || run.runtime_seconds !== null) ? html("p", {}, [
            run.started_tasks === null ? null : "试验 " + run.started_tasks + " 次",
            run.runtime_seconds === null ? null : "耗时 " + run.runtime_seconds + " 秒",
          ].filter(Boolean).join(" · ")) : null,
          html("div", { class: "byline" }, ...evidenceLinks(run.evidence, sources))));
      }
      updateHistory?.();
    }
    const plot = paretoPlot(board, analysis, sources, choice.run, selectRun);
    const headings = ["运行", "名次", "得分", "成本", "前沿状态"];
    const entries = ranked.map(({ run, rank, calculated }) => {
      const button = action(runName(run), () => selectRun(run.subject_id), {
        "data-select-run": run.subject_id, "aria-label": "选择运行 " + runName(run),
      });
      const row = html("tr", { role: "row", "data-ranking-id": run.subject_id },
        cell("运行", button), cell("名次", rank === null ? "—" : String(rank) + (calculated ? "＊" : ""), true),
        cell("得分", formatScore(run.score, board), true), cell("成本", formatCost(run.cost), true),
        cell("前沿状态", html("span", { class: analysis.front.has(run.subject_id) ? "accent" : "muted" }, designation(run))));
      rows.set(run.subject_id, { row, button });
      return row;
    });

    const historyBody = html("div", { class: "history-body" });
    const historyBox = html("details", { class: "panel history", open: choice.historyOpen },
      summarize(html("span", { class: "heading" }, "历史走势 ", html("span", { class: "small muted" }, "同口径样本"))),
      historyBody);
    historyBox.addEventListener("toggle", () => {
      if (!historyBox.isConnected) return;
      choice.historyOpen = historyBox.open;
      if (historyBox.open) loadHistory();
    });
    updateHistory = () => {
      if (!historyBox.open) return;
      if (fetching) historyBody.replaceChildren(empty("正在加载历史…"));
      else if (choice.run && cachedHistory) historyBody.replaceChildren(
        historicalChart(board, compareHistory(board, choice.run, snapshot, cachedHistory)));
      else historyBody.replaceChildren(empty("暂无同口径历史样本"));
    };

    body.replaceChildren(html("div", { class: "split" }, plot.figure, panel("运行详情", details,
      html("span", { class: "small muted" }, "选择散点或排名行"))),
    panel("快照排名", entries.length ? dataTable(headings, entries, "快照排名", [1, 2, 3]) : empty(),
      html("span", { class: "small muted" }, entries.length ? "保留上游名次 · ＊按得分计算" : null)), historyBox);
    selectRun(choice.run);
    unmountPlot = plot.mount();
    if (historyBox.open) loadHistory();
  }

  render();
  return { view, dispose: () => { controller.abort(); unmountPlot?.(); } };
}
