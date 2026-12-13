import { cohortName, compareHistory, midrankTable, pareto, rankRuns, representativeBoards, runName } from "../analytics.ts";
import type { HistorySample } from "../analytics.ts";
import type { BenchmarkRun, Benchmarks, Cohort, Layer } from "../data/module-schemas.ts";
import { costUnit, formatCost, formatScore, historicalChart, paretoPlot, scoreBars, scoreRuler, scoreTrack } from "./chart.ts";
import { benchmarkBrand, brandFor, brandIcon, brandStyle, runBrand } from "./brands.ts";
import type { Brand } from "./brands.ts";
import { hero, moduleNotice, unavailable } from "./context.ts";
import type { ViewContext } from "./context.ts";
import { action, cell, dataTable, empty, evidenceLinks, externalLink, html, icon, matchesTokens, options, panel, queryTokens, summarize, timestamp, toggleGroup } from "./dom.ts";

const layers = { model: "Model", model_harness: "Model×Harness", harness: "Harness" } as const;
const modes = { pareto: "能力 / 成本", percentiles: "多榜百分位" };
export type SortKey = "rank" | "score" | "cost";
export type Sort = { key: SortKey; ascending: boolean };
export type BenchmarkChoice = {
  layer: Layer; mode: keyof typeof modes; board: string | null; run: string | null; composite: string | null;
  historyOpen: boolean; brand: string | null; baseline: string | null; search: string;
  sort: Sort | null; chartView: "scatter" | "bars";
  costScale: "log" | "linear" | null; plotScope: "curated" | "all" | null; plotEffort: "best" | "levels" | null;
};
export const benchmarkChoice = (): BenchmarkChoice => ({
  layer: "model_harness", mode: "pareto", board: null, run: null, composite: null,
  historyOpen: false, brand: null, baseline: null, search: "",
  sort: null, chartView: "scatter", costScale: null, plotScope: null, plotEffort: null,
});

function rubric(board: Cohort, context: ViewContext) {
  const { task_set, protocol, fixed_model, fixed_harness, cost_basis } = board;
  const fixed = fixed_model ? "固定模型 " + fixed_model.name + " " + fixed_model.version :
    fixed_harness ? "固定 Harness " + fixed_harness.name + " " + fixed_harness.version : null;
  return html("dl", { class: "scope" },
    html("div", {}, html("dt", {}, "评测版本"), html("dd", {}, cohortName(board),
      board.category ? " · " + board.category : null)),
    html("div", {}, html("dt", {}, "任务集"), html("dd", {}, task_set.version +
      (task_set.task_count === null ? "" : " · " + task_set.task_count + " 项"))),
    html("div", {}, html("dt", {}, "运行配置"), html("dd", {},
      [board.description ?? protocol.description, fixed, board.evaluation_models].filter(Boolean).join(" · "))),
    html("div", {}, html("dt", {}, "计价口径"), html("dd", {}, cost_basis
      ? costUnit(board) + " · " + cost_basis.scope : "未公布",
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
    const labels = components.map((item) => cohortName(item.board));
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
type Ranked = ReturnType<typeof rankRuns>[number];

function evidenceFor(run: BenchmarkRun) {
  return run.evidence.find((item) => item.kind === "primary") ?? run.evidence[0];
}

function harnessMark(run: BenchmarkRun) {
  return run.harness && run.model ? html("span", { class: "harness-tag" },
    brandIcon(brandFor(run.harness.name)), run.harness.name) : null;
}

function boardRail(boards: Cohort[], choose: (board: Cohort) => void) {
  const shortcuts = new Map<string, HTMLButtonElement>();
  const list = html("ul", { class: "board-shortcuts" });
  for (const board of boards) {
    const brand = benchmarkBrand(board.benchmark.id);
    const button = action("", () => choose(board), {
      class: "board-shortcut", "data-board-shortcut": board.id, style: brandStyle(brand),
    });
    button.append(html("span", { class: "brand-dot", "aria-hidden": "true" }),
      html("span", {}, html("strong", {}, board.benchmark.name),
        html("span", { class: "shortcut-meta mono" }, board.benchmark.version, " · ", board.runs.length, " 条")),
      icon("arrow", "icon shortcut-arrow"));
    shortcuts.set(board.benchmark.id, button);
    list.append(html("li", {}, button));
  }
  return {
    rail: html("aside", { class: "board-rail", "aria-label": "榜单直达", hidden: !boards.length },
      html("div", { class: "rule-head" }, html("h2", {}, "榜单直达"),
        html("span", { class: "small mono muted" }, boards.length, " 榜")), list),
    select: (id: string | undefined) => {
      for (const [key, button] of shortcuts) button.setAttribute("aria-pressed", String(key === id));
    },
  };
}

function brandLegend(ranked: Ranked[], choose: (brand: string | null) => void) {
  const totals = new Map<string, { brand: Brand; count: number }>();
  for (const { run } of ranked) {
    const brand = runBrand(run);
    const item = totals.get(brand.id);
    if (item) item.count += 1;
    else totals.set(brand.id, { brand, count: 1 });
  }
  const entries = [...totals.values()].sort((a, b) => b.count - a.count || a.brand.label.localeCompare(b.brand.label));
  const content = html("div", { class: "brand-legend", role: "group", "aria-label": "按厂商筛选" });
  const more = html("div", { class: "brand-legend-more" });
  const options = new Map<string, HTMLButtonElement>();
  let current: string | null = null;
  for (const [index, { brand, count }] of entries.entries()) {
    const button = action("", () => choose(current === brand.id ? null : brand.id), {
      class: "brand-filter", style: brandStyle(brand), "data-brand-filter": brand.id, "aria-pressed": "false",
    });
    button.append(brandIcon(brand), html("span", { class: "brand-dot", "aria-hidden": "true" }),
      brand.label, html("span", { class: "mono brand-count" }, count));
    options.set(brand.id, button);
    (index < 10 ? content : more).append(button);
  }
  const extra = html("details", { class: "brand-overflow" }, summarize("更多厂商"), more);
  if (more.childElementCount) content.append(extra);
  return { content, select: (id: string | null) => {
    current = id;
    for (const [key, button] of options) button.setAttribute("aria-pressed", String(key === id));
    if (id && more.contains(options.get(id) ?? null)) extra.open = true;
  } };
}

function withinMatrix(a: Ranked, b: Ranked, { key, ascending }: Sort) {
  const first = key === "rank" ? a.rank : a.run[key];
  const second = key === "rank" ? b.rank : b.run[key];
  if (first === null) return second === null ? 0 : 1;
  if (second === null) return -1;
  return (first - second) * (ascending ? 1 : -1);
}

export function benchmarks(context: ViewContext, choice: BenchmarkChoice, history: HistoryLoader,
  onBoardChange: (id: string | null) => void) {
  const entry = context.state.modules.benchmarks;
  const snapshot = entry.snapshot;
  const lead = hero("榜单实验室", "benchmarks", context);
  const sources = context.domain?.source_health ?? [];
  const zone = context.domain?.timezone ?? "UTC";
  const body = html("div", { class: "benchmark-body" });
  const select = html("select", { class: "control", id: "benchmark-board", "aria-label": "榜单 / 版本" });
  const boardChoice = html("label", { class: "board-choice" },
    html("span", { class: "filter-label", "aria-hidden": "true" }, "榜单 / 版本"), select);

  function changeBoard(board: Cohort) {
    if (choice.board !== board.id) {
      Object.assign(choice, {
        board: board.id, run: null, brand: null, baseline: null, search: "",
        sort: null, chartView: "scatter", costScale: null, plotScope: null, plotEffort: null,
      });
    }
    Object.assign(choice, { layer: board.layer, mode: "pareto" });
    onBoardChange(board.id);
    render();
  }

  const layerBar = toggleGroup("排名实体层级", "layer", layers, choice.layer, (value) => {
    if (Object.hasOwn(layers, value) && value !== choice.layer) {
      Object.assign(choice, {
        layer: value as Layer, board: null, run: null, brand: null, composite: null, baseline: null, search: "",
        sort: null, chartView: "scatter", costScale: null, plotScope: null, plotEffort: null,
      });
      onBoardChange(null);
    }
    render();
  });
  const modeBar = toggleGroup("榜单分析方式", "benchmark-mode", modes, choice.mode, (value) => {
    if (value === "pareto" || value === "percentiles") choice.mode = value;
    render();
  });
  const rail = boardRail(representativeBoards(snapshot?.cohorts ?? []), changeBoard);
  const bench = html("div", { class: "benchmark-desk" },
    html("div", { class: "lab-controls" }, layerBar.group, modeBar.group, boardChoice), body);
  const view = html("div", { class: "benchmark-view" }, lead, moduleNotice(entry, context),
    html("div", { class: "benchmark-sheet", "data-has-boards": rail.rail.hidden ? "false" : "true" }, rail.rail, bench));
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

  select.addEventListener("change", () => {
    const board = snapshot?.cohorts.find((item) => item.id === select.value);
    if (board) changeBoard(board);
  });

  function render() {
    unmountPlot?.();
    unmountPlot = undefined;
    updateHistory = undefined;
    const boards = snapshot?.cohorts.filter((item) => item.layer === choice.layer) ?? [];
    const board = boards.find((item) => item.id === choice.board) ?? boards[0];
    if (board?.id !== choice.board) {
      Object.assign(choice, {
        board: board?.id ?? null, run: null, brand: null, baseline: null, search: "",
        sort: null, chartView: "scatter", costScale: null, plotScope: null, plotEffort: null,
      });
    }
    options(select, boards.map((item) => [item.id, cohortName(item)]), choice.board);
    select.disabled = !board;
    boardChoice.hidden = choice.mode !== "pareto";
    modeBar.select(choice.mode);
    layerBar.select(choice.layer);
    rail.select(choice.mode === "pareto" ? board?.benchmark.id : undefined);
    if (!snapshot) body.replaceChildren(unavailable(entry, context));
    else if (choice.mode === "percentiles") body.replaceChildren(compositePanel(snapshot, choice, context));
    else if (board) renderBoard(board, snapshot);
    else body.replaceChildren(empty(snapshot.cohorts.length ? "当期暂无记录 · 当前层级" : "当期暂无记录"));
  }

  function renderBoard(board: Cohort, snapshot: Benchmarks) {
    const ranked = rankRuns(board);
    const byId = new Map(ranked.map((item) => [item.run.subject_id, item]));
    const providers = new Map(ranked.map(({ run }) => [run.subject_id, runBrand(run)]));
    const searchIndex = new Map(ranked.map(({ run }) => [
      run.subject_id,
      [runName(run), run.model?.name ?? "", run.harness?.name ?? "", run.effort ?? "",
        run.variant ?? "", providers.get(run.subject_id)?.label ?? ""].join(" ").toLocaleLowerCase(),
    ]));
    const analysis = pareto(board);
    const ratio = scoreRuler(board);
    const boardSource = sources.find((item) => item.source_id === board.benchmark.id);
    const firstEvidence = ranked.length ? evidenceFor(ranked[0].run) : undefined;
    const boardBrand = benchmarkBrand(board.benchmark.id);
    const boardInfo = html("header", { class: "board-info" },
      html("div", { class: "board-heading" }, brandIcon(boardBrand), html("h2", {}, board.benchmark.name)),
      html("div", { class: "byline board-byline" },
        html("span", { class: "board-category" }, board.category ?? layers[board.layer]),
        html("span", { class: "mono muted" }, board.benchmark.version),
        html("span", { class: "mono muted" }, ranked.length, " 条运行"),
        externalLink(boardSource?.source_url ?? firstEvidence?.source_url, "评测原文"),
        html("details", { class: "board-rubric" }, summarize("任务集与计价口径"), rubric(board, context))),
      html("p", { class: "board-method" }, board.description ?? board.protocol.description));

    const details = html("div", { class: "run-summary" });
    const inspector = html("aside", { class: "run-inspector", "aria-labelledby": "comparison-point" },
      html("div", { class: "rule-head" }, html("h3", { id: "comparison-point" }, "当前比较点")), details);
    const rows = new Map<string, {
      row: HTMLTableRowElement;
      button: HTMLButtonElement;
      baselineBadge: HTMLSpanElement;
    }>();
    const tableBody = html("tbody", { role: "rowgroup" });
    const legend = brandLegend(ranked, filterBrand);
    const sortAttributes = new Map<SortKey, { head: HTMLTableCellElement; button: HTMLButtonElement }>();
    const matrixSearch = html("input", {
      id: "benchmark-search",
      type: "search",
      placeholder: "筛选模型、Harness 或推理档位",
      "aria-label": "筛选对比矩阵",
    });
    matrixSearch.value = choice.search;
    const matrixCount = html("span", { class: "small muted mono", "data-matrix-count": true });
    let sort: Sort | null = choice.sort;
    let inspected: string | null | undefined;
    let activeHover: string | null = null;
    let visibleRows = ranked;
    const matchBrand = (run: BenchmarkRun) => !choice.brand || providers.get(run.subject_id)?.id === choice.brand;
    const matchQuery = (run: BenchmarkRun, tokens: string[]) =>
      matchesTokens(searchIndex.get(run.subject_id), tokens);

    function syncBaselineRows() {
      for (const [key, { row, baselineBadge }] of rows) {
        const pinned = choice.baseline === key;
        row.toggleAttribute("data-baseline", pinned);
        baselineBadge.hidden = !pinned;
      }
    }

    function buildDeltaChips(run: BenchmarkRun, base: BenchmarkRun): HTMLElement[] {
      const chips: HTMLElement[] = [];
      const makeChip = (text: string, state: "better" | "worse" | "neutral") => {
        const cls = state === "better" ? "good" : state === "worse" ? "bad" : "muted";
        return html("span", { class: "delta-chip " + cls, "data-delta-tone": state }, text);
      };
      if (run.score !== null && base.score !== null) {
        const rawDiff = run.score - base.score;
        const sign = rawDiff > 0 ? "+" : "";
        const suffix = board.metric.unit === "percentage_points" ? " pp" : board.metric.unit === "seconds" ? " 秒" : " 分";
        const metricName = board.metric.better === "lower" ? board.metric.label : "得分";
        const better = board.metric.better === "lower" ? rawDiff < -1e-9 : rawDiff > 1e-9;
        const worse = board.metric.better === "lower" ? rawDiff > 1e-9 : rawDiff < -1e-9;
        chips.push(makeChip(
          metricName + " " + sign + rawDiff.toFixed(2) + suffix,
          better ? "better" : worse ? "worse" : "neutral",
        ));
      }
      if (run.cost !== null && base.cost !== null) {
        const cheaper = run.cost < base.cost - 1e-9;
        const pricier = run.cost > base.cost + 1e-9;
        const state = cheaper ? "better" : pricier ? "worse" : "neutral";
        if (base.cost > 0) {
          const ratio = run.cost / base.cost;
          const pct = Math.round((1 - ratio) * 100);
          const note = pct > 0 ? "（省 " + pct + "%）" : pct < 0 ? "（+" + Math.abs(pct) + "%）" : "";
          chips.push(makeChip("费用 " + ratio.toFixed(2) + "×" + note, state));
        } else {
          chips.push(makeChip(run.cost === 0 ? "费用同为 $0.00" : "费用 +" + formatCost(run.cost), state));
        }
      }
      return chips;
    }

    function designation(run: BenchmarkRun) {
      const status = run.score === null ? "缺得分" : run.cost === null ? "缺成本" :
        analysis.front.has(run.subject_id) ? "前沿" : "被支配";
      return [status, analysis.lowestCost.has(run.subject_id) ? "最低成本" : null,
        analysis.knee === run.subject_id ? "甜点" : null].filter(Boolean).join(" · ");
    }

    function inspectRun(hover: string | null, force = false) {
      activeHover = hover;
      const id = hover ?? choice.run;
      if (!force && id === inspected) return;
      inspected = id;
      const item = id ? byId.get(id) : undefined;
      if (!item) { details.replaceChildren(html("p", { class: "muted" }, "当期暂无记录")); return; }
      const { run, rank, calculated } = item;
      const brand = providers.get(run.subject_id)!;
      const metric = (label: string, value: string | number) => html("div", {}, html("dt", {}, label),
        html("dd", { class: "mono" }, value));
      const primaryName = run.model?.name ?? run.harness?.name ?? runName(run);
      const version = run.model?.version ?? run.harness?.version;
      const extras = [
        run.variant ? html("span", {}, "设置 ", run.variant) : null,
        version && version !== primaryName ? html("span", {}, "版本 ", version) : null,
        run.harness && run.model ? html("span", {}, "Harness 版本 ", run.harness.version) : null,
        run.evaluation_set ? html("span", {}, "评测组件 ", run.evaluation_set) : null,
        run.started_tasks !== null ? html("span", {}, "试验 ", html("span", { class: "mono" }, run.started_tasks), " 次") : null,
        run.runtime_seconds !== null ? html("span", {}, "耗时 ", html("span", { class: "mono" }, run.runtime_seconds), " 秒") : null,
      ];
      const isBaseline = choice.baseline === run.subject_id;
      const baselineRun = choice.baseline ? byId.get(choice.baseline)?.run : undefined;
      const deltaChips = baselineRun && !isBaseline ? buildDeltaChips(run, baselineRun) : [];
      const pinButton = action(isBaseline ? "取消对比基线" : "设为对比基线", () => {
        choice.baseline = isBaseline ? null : run.subject_id;
        syncBaselineRows();
        context.announce(choice.baseline ? "已将 " + runName(run) + " 设为对比基线" : "已清除对比基线");
        inspectRun(activeHover, true);
      }, { class: "control baseline-pin", "data-pin-baseline": run.subject_id, "aria-pressed": String(isBaseline) });
      const deltaChildren: (Node | string)[] = [];
      if (isBaseline) {
        deltaChildren.push(html("span", { class: "delta-chip accent", "data-delta-tone": "baseline" }, "当前已钉住为对比基线"));
      } else if (deltaChips.length) {
        deltaChildren.push("对比基线差值 · ");
        deltaChips.forEach((chip, idx) => {
          if (idx > 0) deltaChildren.push(" · ");
          deltaChildren.push(chip);
        });
      } else {
        deltaChildren.push("对比基线差值 · 缺少同口径数值");
      }
      const deltaBlock = baselineRun
        ? html("p", { class: "run-delta small mono", "data-run-delta": true }, ...deltaChildren)
        : null;
      const links = evidenceLinks(run.evidence, sources);
      details.replaceChildren(
        html("h4", { id: "run-title", title: runName(run) }, primaryName),
        html("div", { class: "inspector-byline" },
          html("span", { class: "inspector-provider" }, brandIcon(brand), brand.label),
          harnessMark(run) ?? html("span", { class: "small muted" }, run.harness ? "Harness" : "模型")),
        html("dl", { class: "run-metrics" }, metric(board.metric.label, formatScore(run.score, board)),
          metric(run.cost === null ? "费用 (USD)" : costUnit(board), formatCost(run.cost)),
          metric(calculated ? "组内名次" : "名次", rank ?? "—"), metric("推理档位", run.effort ?? "—")),
        html("p", { class: "run-status" }, html("span", { class: "status-dot",
          "data-front": String(analysis.front.has(run.subject_id)) }), designation(run)),
        ...(deltaBlock ? [deltaBlock] : []),
        html("div", { class: "run-extras" }, ...extras,
          html("span", {}, "取样 ", timestamp(run.evidence[0]?.observed_at ?? snapshot.generated_at, zone))),
        html("div", { class: "byline inspector-links" }, pinButton, ...links));
    }

    function selectRun(id: string | null) {
      choice.run = id;
      plot.select(id);
      for (const [key, { row, button }] of rows) {
        row.dataset.selected = String(key === id);
        button.setAttribute("aria-pressed", String(key === id));
      }
      inspectRun(null);
      updateHistory?.();
    }

    function updateVisibleRows() {
      const tokens = queryTokens(choice.search);
      visibleRows = ranked.filter(({ run }) => matchBrand(run) && matchQuery(run, tokens));
      matrixCount.textContent = tokens.length || choice.brand
        ? visibleRows.length + " / " + ranked.length + " 条"
        : "";
    }

    function filterBrand(id: string | null) {
      choice.brand = id;
      updateVisibleRows();
      legend.select(id);
      plot.filter(id);
      renderMatrix();
      const brandMatches = ranked.filter(({ run }) => matchBrand(run));
      const selected = brandMatches.some(({ run }) => run.subject_id === choice.run);
      const plotted = analysis.points.length
        ? brandMatches.find(({ run }) => run.cost !== null && run.score !== null)?.run
        : null;
      selectRun(selected ? choice.run : (plotted ?? brandMatches[0]?.run)?.subject_id ?? null);
    }

    function renderMatrix() {
      const ordered = sort ? [...visibleRows].sort((a, b) => withinMatrix(a, b, sort!)) : visibleRows;
      if (!ordered.length && ranked.length) {
        const clear = action("清除筛选", () => {
          choice.search = "";
          matrixSearch.value = "";
          if (choice.brand) filterBrand(null);
          else {
            updateVisibleRows();
            renderMatrix();
          }
          matrixSearch.focus();
        }, { class: "text-action", "data-clear-matrix-search": true });
        tableBody.replaceChildren(
          html("tr", { class: "matrix-empty" }, html("td", { colspan: 6 }, empty("没有匹配的对比运行", clear))),
        );
        return;
      }
      tableBody.replaceChildren(...ordered.map(({ run }) => rows.get(run.subject_id)!.row));
    }

    matrixSearch.addEventListener("input", () => {
      choice.search = matrixSearch.value;
      updateVisibleRows();
      renderMatrix();
    });

    const scatter = analysis.points.length
      ? paretoPlot(board, analysis, sources, choice.run, selectRun, inspectRun, {
          scale: choice.costScale,
          scope: choice.plotScope,
          effort: choice.plotEffort,
          onChange: (next) => {
            choice.costScale = next.scale;
            choice.plotScope = next.scope;
            choice.plotEffort = next.effort;
          },
        })
      : null;
    const bars = scoreBars(board, choice.run, selectRun, inspectRun);
    const initialChartView = scatter && choice.chartView === "bars" ? "bars" : "scatter";
    let plot = scatter ? (initialChartView === "bars" ? bars : scatter) : bars;
    const plotSlot = html("div", { class: "plot-slot" }, plot.figure);
    const viewSwitch = scatter ? toggleGroup("图表视图", "chart-view", { scatter: "帕累托散点", bars: "品牌柱图" },
      initialChartView, (value) => {
        choice.chartView = value === "bars" ? "bars" : "scatter";
        const next = choice.chartView === "bars" ? bars : scatter;
        if (plot === next) return;
        unmountPlot?.();
        plot = next;
        plotSlot.replaceChildren(plot.figure);
        plot.filter(choice.brand);
        plot.select(choice.run);
        unmountPlot = plot.mount();
        inspectRun(null);
      }) : null;
    const chartDesk = html("div", { class: "chart-desk" },
      viewSwitch ? html("div", { class: "chart-view-switch" }, viewSwitch.group) : null, plotSlot);

    const headers: [string, SortKey?][] = [
      ["名次", "rank"], ["模型 / Harness"], ["得分", "score"], ["费用 (USD)", "cost"], ["帕累托状态"], ["证据"],
    ];
    function syncSortIndicators() {
      for (const [column, { head, button }] of sortAttributes) {
        const activeSort = sort?.key === column;
        if (activeSort && sort) head.setAttribute("aria-sort", sort.ascending ? "ascending" : "descending");
        else head.removeAttribute("aria-sort");
        button.lastElementChild?.replaceWith(icon(activeSort && sort ? (sort.ascending ? "sortUp" : "sortDown") : "sort"));
      }
    }
    const tableHead = html("thead", {}, html("tr", {}, ...headers.map(([label, key]) => {
      const head = html("th", { scope: "col" });
      if (key) {
        const button = action("", () => {
          sort = { key, ascending: sort?.key === key ? !sort.ascending : key !== "score" || board.metric.better === "lower" };
          choice.sort = sort;
          syncSortIndicators();
          renderMatrix();
        }, { class: "matrix-sort", "data-sort-runs": key, "aria-label": "按" + label + "排序" });
        button.append(label, icon("sort"));
        head.append(button);
        sortAttributes.set(key, { head, button });
      } else head.append(label);
      return head;
    })));
    syncSortIndicators();

    for (const { run, rank, calculated } of ranked) {
      const name = run.model?.name ?? run.harness?.name ?? runName(run);
      const brand = providers.get(run.subject_id)!;
      const button = action("", () => selectRun(run.subject_id), { class: "matrix-select", "data-select-run": run.subject_id,
        "aria-label": "选择运行 " + runName(run), title: runName(run) });
      button.append(brandIcon(brand), name);
      const baselineBadge = html("span", { class: "baseline-tag mono", "data-baseline-badge": true, hidden: true }, "基线");
      const proof = evidenceFor(run);
      const row = html("tr", { role: "row", "data-ranking-id": run.subject_id, style: brandStyle(brand) },
        cell("名次", rank === null ? "—" : String(rank) + (calculated ? "*" : ""), true),
        cell("模型 / Harness", html("div", { class: "matrix-entity" }, button, baselineBadge,
          harnessMark(run), run.effort ? html("span", { class: "effort-tag mono" }, run.effort) : null)),
        cell("得分", html("span", { class: "matrix-score", title: run.score?.toString() },
          scoreTrack(ratio(run.score)), html("span", { class: "mono" }, formatScore(run.score, board)))),
        cell("费用 (USD)", formatCost(run.cost), true),
        cell("帕累托状态", html("span", { class: analysis.front.has(run.subject_id) ? "accent" : "muted" }, designation(run))),
        cell("证据", externalLink(proof?.source_url, "原文")));
      row.addEventListener("pointerenter", () => inspectRun(run.subject_id));
      row.addEventListener("pointerleave", () => { if (!row.contains(document.activeElement)) inspectRun(null); });
      row.addEventListener("focusin", () => inspectRun(run.subject_id));
      row.addEventListener("focusout", (event) => { if (!row.contains(event.relatedTarget as Node | null)) inspectRun(null); });
      row.addEventListener("click", (event) => {
        if (!(event.target instanceof Element) || !event.target.closest("button, a")) selectRun(run.subject_id);
      });
      rows.set(run.subject_id, { row, button, baselineBadge });
    }
    syncBaselineRows();

    const matrix = html("section", { class: "matrix", "aria-labelledby": "matrix-title" },
      html("header", { class: "rule-head matrix-head" },
        html("div", { class: "matrix-title-group" },
          html("h3", { id: "matrix-title" }, "对比矩阵"),
          matrixCount,
          html("span", { class: "small muted" }, ranked.some(({ calculated }) => calculated) ? "* 组内名次按得分计算" : costUnit(board))),
        ranked.length ? html("label", { class: "control searchbox matrix-search" }, icon("search"), matrixSearch) : null),
      ranked.length ? html("div", { class: "matrix-scroll", tabindex: 0, role: "region", "aria-label": "对比矩阵" },
        html("table", { class: "table matrix-table", "aria-label": "快照排名" }, tableHead, tableBody)) : empty());

    const historyBody = html("div", { class: "history-body" });
    const historyBox = html("details", { class: "history", open: choice.historyOpen },
      summarize(html("span", { class: "heading" }, "历史走势 ", html("span", { class: "small muted" }, "同口径样本"))), historyBody);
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

    body.replaceChildren(boardInfo, legend.content,
      html("div", { class: "analysis-split" }, chartDesk, inspector), matrix, historyBox);
    filterBrand(choice.brand);
    unmountPlot = plot.mount();
    if (historyBox.open) loadHistory();
  }

  render();
  return { view, dispose: () => { controller.abort(); unmountPlot?.(); } };
}
