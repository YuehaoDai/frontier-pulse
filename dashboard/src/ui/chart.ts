import { runName } from "../analytics.ts";
import type { pareto, compareHistory } from "../analytics.ts";
import type { Cohort } from "../data/module-schemas.ts";
import { evidenceLinks, html, svg, dataTable, cell, empty } from "./dom.ts";
import type { SourceHealth } from "../data/contract.ts";

const displayed = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const preciseCost = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const shortNumber = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 3, useGrouping: false });
const pickRadius = 14;

type PlotPoint = { id: string; x: number; y: number; name: string; value: string; node: SVGGElement };

function axisNumber(value: number) {
  if (Math.abs(value) >= 10_000 || (value !== 0 && Math.abs(value) < 0.001)) return value.toExponential(1);
  return shortNumber.format(value);
}

export function formatScore(value: number | null, board: Cohort) {
  if (value === null) return "—";
  const units = { percentage_points: "%", points: " 分", seconds: " 秒" };
  return displayed.format(value) + units[board.metric.unit];
}

export function formatCost(value: number | null) {
  if (value === null) return "—";
  return "$" + (value > 0 && value < 0.0001 ? value.toExponential(2) : preciseCost.format(value));
}

export function costUnit(board: Cohort) {
  if (!board.cost_basis) return "计价口径未公布";
  return {
    usd_per_task: "USD / 任务", usd_per_trial: "USD / 试验", usd_per_rollout: "USD / rollout",
    usd_per_pass: "USD / 通过任务", usd_per_1m_tokens: "USD / 百万 tokens",
  }[board.cost_basis.unit];
}

function line(x1: number, y1: number, x2: number, y2: number, className: string) {
  return svg("line", { x1, x2, y1, y2, class: className });
}

function label(x: number, y: number, value: string, anchor: "start" | "middle" | "end" = "start",
  className = "axis-label") {
  return svg("text", { x, y, class: className, "text-anchor": anchor }, value);
}

function range(values: number[], min: number | null, max: number | null) {
  let low = min ?? Math.min(...values);
  let high = max ?? Math.max(...values);
  if (low === high) {
    const margin = Math.abs(low) * 0.1 || 1;
    low = low - margin;
    high = high + margin;
  }
  return { low, high };
}

export function paretoPlot(board: Cohort, data: ReturnType<typeof pareto>, sources: SourceHealth[],
  selected: string | null, choose: (id: string) => void) {
  const { points, front, frontier, lowestCost, knee, missingCost, missingScore } = data;
  const svgChart = svg("svg", { id: "pareto-chart", role: "group", "aria-label": "能力成本散点图，可选择运行查看详情" });
  const tooltip = html("div", { class: "chart-tooltip", "aria-hidden": "true", hidden: true });
  const wrap = html("div", { class: "plot-wrap" }, svgChart, tooltip);
  const legend = html("div", { class: "plot-key" },
    html("span", {}, html("b", { class: "accent", "aria-hidden": "true" }, "◆ "), "帕累托前沿"),
    html("span", {}, html("b", { class: "info", "aria-hidden": "true" }, "○ "), "被支配"),
    knee ? html("span", { class: "accent" }, "甜点 · 最大偏离拐点") : null,
    (missingCost || missingScore) ? html("span", {}, [
      missingCost ? missingCost + " 条缺成本" : null, missingScore ? missingScore + " 条缺得分" : null,
    ].filter(Boolean).join("、") + "，仅列在排名表") : null);
  const figure = html("figure", { class: "panel plot-panel", "aria-labelledby": "plot-title" },
    html("figcaption", { class: "panel-head" }, html("h2", { id: "plot-title" }, "能力-成本帕累托前沿"),
      html("span", { class: "mono small muted" }, points.length + " 个散点 · " + front.size + " 个前沿")),
    points.length ? wrap : empty("当前口径暂无同时具备能力得分和成本的运行"), legend);
  const source = points[0]?.evidence.filter((item) => item.kind === "primary").slice(0, 1) ?? [];
  if (source.length) legend.append(...evidenceLinks(source, sources, true).filter((node): node is HTMLAnchorElement => !!node));

  let current = selected;
  const plotted = new Map<string, PlotPoint>();
  let hovered: PlotPoint | undefined;
  let focused: string | null = null;
  let previousSize = "";
  let observer: ResizeObserver | undefined;

  const hide = () => { tooltip.hidden = true; };
  const dismiss = (event: KeyboardEvent) => { if (event.key === "Escape" && !tooltip.hidden) hide(); };
  const select = (id: string | null) => {
    current = id;
    for (const [key, { node }] of plotted) node.setAttribute("aria-pressed", String(key === id));
  };

  function show({ x, y, name, value }: PlotPoint) {
    tooltip.replaceChildren(html("strong", {}, name), html("span", { class: "mono" }, value));
    tooltip.hidden = false;
    const maximum = wrap.clientWidth - tooltip.offsetWidth - 6;
    tooltip.style.left = Math.max(6, Math.min(x + 14, maximum)) + "px";
    const position = y - tooltip.offsetHeight - 5;
    tooltip.style.top = (position > 5 ? position : y + 12) + "px";
  }

  function nearestPoint(event: MouseEvent) {
    const inverse = svgChart.getScreenCTM()?.inverse();
    if (!inverse) return;
    const x = inverse.a * event.clientX + inverse.c * event.clientY + inverse.e;
    const y = inverse.b * event.clientX + inverse.d * event.clientY + inverse.f;
    let nearest: PlotPoint | undefined;
    let best = pickRadius ** 2;
    for (const point of plotted.values()) {
      const distance = (point.x - x) ** 2 + (point.y - y) ** 2;
      if (distance < best || (distance === best && (!nearest || point.id < nearest.id))) {
        nearest = point;
        best = distance;
      }
    }
    return nearest;
  }

  function hover(point?: PlotPoint) {
    if (hovered === point) return;
    hovered?.node.removeAttribute("data-hovered");
    hovered = point;
    svgChart.toggleAttribute("data-pointer-near", point !== undefined);
    if (point) {
      point.node.setAttribute("data-hovered", "");
      show(point);
    }
  }

  svgChart.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "touch") hover(nearestPoint(event));
  });
  svgChart.addEventListener("click", (event) => {
    // A click synthesized by assistive technology can identify a button without screen coordinates.
    const id = event.detail === 0 && event.target instanceof Element
      ? event.target.closest("[data-run-point]")?.getAttribute("data-run-point") : null;
    const point = id ? plotted.get(id) : nearestPoint(event);
    if (!point) return;
    choose(point.id);
    point.node.focus({ preventScroll: true });
    show(point);
  });

  function draw() {
    if (!points.length) return;
    const bounds = svgChart.getBoundingClientRect();
    const width = Math.max(235, Math.round(bounds.width || 720));
    const height = Math.round(bounds.height || 313);
    const measured = width + "x" + height;
    if (previousSize === measured) return;
    previousSize = measured;
    const restoreFocus = focused;

    const left = 52;
    const top = 35;
    const right = width - 27;
    const bottom = height - 48;
    const maxCost = points.at(-1)?.cost || 1;
    const { low, high } = range(points.map((point) => point.score), board.metric.scale_min, board.metric.scale_max);
    const x = (cost: number) => left + cost / maxCost * (right - left);
    const y = (score: number) => bottom - (score - low) / (high - low) * (bottom - top);
    const axes = svg("g", { "aria-hidden": "true" }, svg("rect", { width, height, fill: "transparent" }));
    const ticks = width < 420 ? 3 : 4;
    for (let index = 0; index <= ticks; index += 1) {
      const ratio = index / ticks;
      const yTick = bottom - ratio * (bottom - top);
      const cost = ratio * maxCost;
      axes.append(line(left, yTick, right, yTick, "axis-grid"),
        label(left - 9, yTick + 4, axisNumber(low + (high - low) * ratio), "end"),
        line(x(cost), top, x(cost), bottom, "axis-grid"),
        label(x(cost), bottom + 20, axisNumber(cost), "middle"));
    }
    axes.append(svg("path", { class: "axis-baseline", fill: "none",
      d: "M" + left + " " + top + "V" + bottom + "H" + right }),
      label(12, 17, board.metric.label + (board.metric.better === "lower" ? " ↓ 越低越好" : " ↑ 越高越好")),
      label(right, height - 7, costUnit(board), "end"));
    if (frontier.length > 1) axes.append(svg("polyline", { class: "frontier-line",
      points: frontier.map((point) => x(point.cost) + "," + y(point.score)).join(" ") }));
    const marks = svg("g", { "aria-hidden": "true" });
    const min = points[0];
    const bend = points.find((point) => point.subject_id === knee);
    function annotate(point: typeof min, text: string, offset: number) {
      const center = x(point.cost);
      const position = Math.max(10, Math.min(center + 10, width - 75));
      const height = y(point.score) + offset;
      marks.append(label(position, height, text, "start", "plot-annotation"));
    }
    annotate(min, "最低成本", y(min.score) > bottom - 25 ? -14 : 22);
    if (bend) annotate(bend, "甜点", y(bend.score) < top + 17 ? 19 : -12);

    hover();
    plotted.clear();
    const nodes = [...points].sort((a, b) => Number(front.has(a.subject_id)) - Number(front.has(b.subject_id))).map((run) => {
      const id = run.subject_id;
      const ahead = front.has(id);
      const name = runName(run);
      const value = formatScore(run.score, board) + " · " + formatCost(run.cost) + " " + costUnit(board);
      const note = [ahead ? "前沿" : "被支配", lowestCost.has(id) ? "最低成本" : "", knee === id ? "甜点" : ""]
        .filter(Boolean).join(" · ");
      const centerX = x(run.cost);
      const centerY = y(run.score);
      const group = svg("g", { class: "plot-point" + (ahead ? " on-front" : ""), role: "button", tabindex: 0,
        "aria-label": name + " · " + value + " · " + note, "aria-pressed": String(current === id),
        "data-run-point": id, transform: "translate(" + centerX + " " + centerY + ")" },
        svg("circle", { class: "point-ring", r: 10 }),
        ahead ? svg("path", { class: "point-mark", d: "M0 -6 6 0 0 6 -6 0Z" }) :
          svg("circle", { class: "point-mark", r: 5 }));
      const point: PlotPoint = { id, x: centerX, y: centerY, name, value, node: group };
      plotted.set(id, point);
      group.addEventListener("focus", () => { focused = id; show(point); });
      group.addEventListener("blur", () => { focused = null; hide(); });
      group.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        choose(id);
      });
      return group;
    });
    svgChart.setAttribute("viewBox", "0 0 " + width + " " + height);
    svgChart.replaceChildren(axes, ...nodes, marks);
    hide();
    if (restoreFocus) plotted.get(restoreFocus)?.node.focus({ preventScroll: true });
  }

  wrap.addEventListener("pointerleave", () => { hover(); if (!focused) hide(); });
  function mount() {
    draw();
    document.addEventListener("keydown", dismiss);
    if (typeof ResizeObserver !== "undefined" && points.length) {
      observer = new ResizeObserver(draw);
      observer.observe(svgChart);
    }
    return () => {
      observer?.disconnect();
      document.removeEventListener("keydown", dismiss);
    };
  }

  return { figure, select, mount };
}

export function historicalChart(board: Cohort, points: ReturnType<typeof compareHistory>) {
  const values = points.flatMap((point) => point.score === null ? [] : [point.score]);
  if (values.length < 2) return empty("暂无同口径历史样本");
  const plot = svg("svg", { class: "history-chart", viewBox: "0 0 450 166", role: "img",
    "aria-label": "同口径得分走势，缺测或口径变更保留间隔" });
  const { low, high } = range(values, null, null);
  const x = (index: number) => 56 + index * 366 / (points.length - 1);
  const y = (score: number) => 123 - (score - low) / (high - low) * 97;
  const middle = (low + high) / 2;
  for (const score of [low, middle, high]) {
    plot.append(line(55, y(score), 422, y(score), "axis-grid"), label(47, y(score) + 4, axisNumber(score), "end"));
  }
  const labels = new Set([0, Math.floor((points.length - 1) / 2), points.length - 1]);
  let previous: number | null = null;
  points.forEach((point, index) => {
    if (labels.has(index)) plot.append(label(x(index), 147, point.date.slice(5), "middle"));
    if (point.score !== null) {
      if (previous !== null) plot.append(line(x(index - 1), y(previous), x(index), y(point.score), "frontier-line"));
      plot.append(svg("circle", { cx: x(index), cy: y(point.score), r: 3, class: "history-point" }));
    }
    previous = point.score;
  });
  const rows = points.map(({ date, score, cost }) => html("tr", { role: "row" },
    cell("日期", date), cell("得分", formatScore(score, board), true), cell("成本", formatCost(cost), true)));
  return html("div", { class: "history-data" }, plot, dataTable(["日期", "得分", "成本"], rows, "历史样本", [1, 2]));
}
