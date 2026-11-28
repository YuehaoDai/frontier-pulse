// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { pareto } from "../src/analytics.ts";
import { parseManifest, parseSnapshot } from "../src/data/contract.ts";
import { paretoPlot } from "../src/ui/chart.ts";
import { fixture } from "./fixtures.ts";
import { board, run } from "./records.ts";

let unmount: (() => void) | undefined;
afterEach(() => { unmount?.(); document.body.replaceChildren(); });

function mountChart(runs: (ReturnType<typeof run> & { effort?: string; variant?: string })[], fields = {}) {
  const { files, manifest } = fixture();
  const [cohort] = parseSnapshot("benchmarks", { ...files.benchmarks, cohorts: [board("close", runs, fields)] },
    parseManifest(manifest).domains[0]).cohorts;
  const selections: string[] = [];
  const inspections: (string | null)[] = [];
  const plot = paretoPlot(cohort, pareto(cohort), [], null, (id) => {
    selections.push(id);
    plot.select(id);
  }, (id) => inspections.push(id));
  document.body.append(plot.figure);
  const chart = plot.figure.querySelector<SVGSVGElement>("#pareto-chart")!;
  // jsdom does not lay out SVG. Use a scaled, offset chart to exercise screen-space hit testing.
  Object.defineProperty(chart, "getBoundingClientRect", { value: () => ({ width: 479, height: 313 }) });
  Object.defineProperty(chart, "getScreenCTM", { value: () => ({
    a: 2, b: 0, c: 0, d: 2, e: 40, f: 20,
    inverse: () => ({ a: 0.5, b: 0, c: 0, d: 0.5, e: -20, f: -10 }),
  }) });
  unmount = plot.mount();
  return { chart, figure: plot.figure, selections, inspections };
}

function pointerAt(type: string, [x, y]: number[]) {
  return new MouseEvent(type, { bubbles: true, detail: 1, clientX: 2 * x + 40, clientY: 2 * y + 20 });
}

const point = (chart: SVGSVGElement, id: string) => chart.querySelector<SVGGElement>('[data-run-point="' + id + '"]')!;
const center = (node: SVGGElement) => node.getAttribute("transform")!.slice(10, -1).split(/[ ,]+/).map(Number);
const control = (figure: HTMLElement, selector: string) => figure.querySelector<HTMLButtonElement>(selector)!;

it("selects both adjacent runs at their own centers through an overlapping event target", () => {
  const { chart, selections, figure } = mountChart([run("left", 60, 0.97), run("right", 60, 1)]);
  control(figure, '[data-cost-scale="linear"]').click();
  const overlapping = point(chart, "left");
  overlapping.dispatchEvent(pointerAt("click", center(overlapping)));
  overlapping.dispatchEvent(pointerAt("click", center(point(chart, "right"))));
  chart.dispatchEvent(pointerAt("click", [50, 280]));
  expect(selections).toEqual(["left", "right"]);
  expect(chart.querySelector(".kill-zone")?.hasAttribute("hidden")).toBe(true);
});

it("shows the tooltip for the nearest run when the pointer crosses adjacent centers", () => {
  const { chart, figure } = mountChart([run("left", 60, 0.97), run("right", 60, 1)]);
  control(figure, '[data-cost-scale="linear"]').click();
  chart.dispatchEvent(pointerAt("pointermove", center(point(chart, "left"))));
  const tooltip = document.querySelector<HTMLDivElement>(".chart-tooltip")!;
  expect(tooltip.hidden).toBe(false);
  expect(tooltip.querySelector("strong")?.textContent).toBe("LEFT");
  chart.dispatchEvent(pointerAt("pointermove", center(point(chart, "right"))));
  expect(tooltip.querySelector("strong")?.textContent).toBe("RIGHT");
});

it("breaks coincident point ties by run ID", () => {
  const { chart, selections } = mountChart([run("right", 60, 1), run("left", 60, 1)]);
  const right = point(chart, "right");
  right.dispatchEvent(pointerAt("click", center(right)));
  expect(selections).toEqual(["left"]);
});

it("spreads powers of ten evenly, marks the log floor and moves the same nodes on scale change", () => {
  const { chart, figure } = mountChart([
    run("free", 45, 0), run("tiny", 42, Number.MIN_VALUE),
    run("entry", 50, 0.1), run("middle", 60, 1), run("large", 70, 10),
  ]);
  const entry = point(chart, "entry");
  const middle = point(chart, "middle");
  const large = point(chart, "large");
  const [start, half, end] = [entry, middle, large].map((node) => center(node)[0]);
  expect(chart.dataset.scale).toBe("log");
  expect(half - start).toBeCloseTo(end - half, 5);
  expect(center(point(chart, "free"))[0]).toBeCloseTo(center(point(chart, "tiny"))[0]);
  expect(figure.querySelector(".plot-key")?.textContent).toContain("下界");
  expect(chart.innerHTML).not.toMatch(/\b(?:NaN|Infinity)\b/);
  const frontier = chart.querySelector("[data-frontier-line]");
  const before = frontier?.getAttribute("d");
  control(figure, '[data-cost-scale="linear"]').click();
  expect(chart.dataset.scale).toBe("linear");
  expect(point(chart, "middle")).toBe(middle);
  expect(center(middle)[0] - center(entry)[0]).toBeLessThan(center(large)[0] - center(middle)[0]);
  expect(chart.querySelector("[data-frontier-line]")).toBe(frontier);
  expect(frontier?.getAttribute("d")).not.toBe(before);
});

it("uses linear scale when every priced run is free", () => {
  const { chart, figure } = mountChart([run("free", 35, 0), run("also-free", 70, 0)]);
  expect(chart.dataset.scale).toBe("linear");
  expect(control(figure, '[data-cost-scale="log"]')).toBeNull();
  expect(center(point(chart, "free"))[0]).toBeCloseTo(center(point(chart, "also-free"))[0]);
});

it("keeps the frontier, top scores and a major vendor in a curated view, then expands all runs", () => {
  const batch = Array.from({ length: 30 }, (_, index) => ({
    ...run("run-" + index, 90 - index, 3 + index),
    model: { id: "model-" + index, name: "GPT-6 Run " + index, version: "1" },
  }));
  const { chart, figure } = mountChart([
    ...batch, { ...run("cheap", 30, 0.1), model: { id: "cheap", name: "Gemini Test", version: "1" } },
    { ...run("vendor", 55, 20), model: { id: "vendor", name: "Claude Test", version: "1" } },
  ]);
  const count = () => chart.querySelectorAll("[data-run-point]").length;
  expect(count()).toBe(20);
  expect(point(chart, "cheap")).not.toBeNull();
  expect(point(chart, "vendor")).not.toBeNull();
  expect(point(chart, "run-17")).not.toBeNull();
  expect(point(chart, "run-18")).toBeNull();
  expect(figure.querySelector(".plot-count")?.textContent).toContain("20 / 32");
  control(figure, '[data-plot-scope="all"]').click();
  expect(count()).toBe(32);
  control(figure, '[data-plot-scope="curated"]').click();
  expect(count()).toBe(20);
});

it("joins cost-ordered effort variants of the same model and highlights the whole series", () => {
  const model = { id: "model-a", name: "GPT-6 A", version: "1" };
  const { chart, figure, inspections } = mountChart([
    { ...run("top", 67, 4), model, effort: "high" },
    { ...run("entry", 32, 0.5), model, effort: "low" },
    { ...run("mid", 49, 2), model, variant: "medium" },
    { ...run("other", 60, 1), model: { id: "other", name: "GPT-6 B", version: "1" } },
  ]);
  expect(point(chart, "mid")).toBeNull();
  expect(chart.querySelector("[data-model-trace]")).toBeNull();
  control(figure, '[data-plot-effort="levels"]').click();
  const trace = chart.querySelector("[data-model-trace]")!;
  const positions = ["entry", "mid", "top"].map((id) => center(point(chart, id)).join(" "));
  expect(trace.getAttribute("d")).toBe("M" + positions.join("L"));
  const [x, y] = center(point(chart, "mid"));
  chart.dispatchEvent(pointerAt("pointermove", [x, y + 14]));
  expect(point(chart, "mid").hasAttribute("data-hovered")).toBe(true);
  expect(point(chart, "other").hasAttribute("data-dimmed")).toBe(true);
  expect(point(chart, "top").hasAttribute("data-dimmed")).toBe(false);
  expect(trace.hasAttribute("data-dimmed")).toBe(false);
  const crosshair = chart.querySelector(".plot-crosshair")!;
  expect(crosshair.hasAttribute("hidden")).toBe(false);
  expect(crosshair.querySelectorAll("line")).toHaveLength(2);
  expect(crosshair.textContent).toContain("$2.00");
  expect(figure.querySelector(".chart-tooltip")?.textContent).toContain("medium");
  expect(inspections.at(-1)).toBe("mid");
  chart.dispatchEvent(pointerAt("pointermove", [x, y + 19]));
  expect(point(chart, "mid").hasAttribute("data-hovered")).toBe(false);
});

it("locks and unlocks strict cost-score dominance, reversing the zone for lower-is-better scores", () => {
  const { chart, figure } = mountChart([
    run("reference", 40, 2), run("expensive", 40, 3), run("slower", 65, 3.5),
    run("faster", 10, 3), run("cheap", 68, 1),
  ], { metric: { id: "time", label: "耗时", unit: "seconds", better: "lower", scale_min: 0, scale_max: 100 } });
  const reference = point(chart, "reference");
  const click = () => reference.dispatchEvent(pointerAt("click", center(reference)));
  click();
  const zone = chart.querySelector(".kill-zone")!;
  expect(zone.hasAttribute("hidden")).toBe(false);
  expect(Number(zone.getAttribute("y"))).toBeLessThan(center(reference)[1]);
  expect(Number(zone.getAttribute("y")) + Number(zone.getAttribute("height"))).toBeCloseTo(center(reference)[1]);
  expect([...chart.querySelectorAll("[data-dominated]")].map((node) => node.getAttribute("data-run-point")).sort())
    .toEqual(["expensive", "slower"]);
  expect(figure.querySelector(".plot-status")?.textContent).toContain("已标灰 2 条");
  click();
  expect(zone.hasAttribute("hidden")).toBe(true);
  expect(chart.querySelectorAll("[data-dominated]")).toHaveLength(0);
});

it("keeps nearby frontier nameplates inside the drawing area and clear of each other", () => {
  const { chart } = mountChart(Array.from({ length: 7 }, (_, index) => {
    const id = "label-" + index;
    return { ...run(id, 50 + index, 3 + index * 0.03), model: { id, name: "Model Label " + index, version: "1" } };
  }));
  const plates = [...chart.querySelectorAll<SVGRectElement>(".plot-nameplate rect")].map((rect) => {
    const { parentElement } = rect;
    const [x, y] = center(parentElement as unknown as SVGGElement);
    return { x, y, width: Number(rect.getAttribute("width")), height: Number(rect.getAttribute("height")) };
  });
  expect(plates).toHaveLength(7);
  for (const [index, rect] of plates.entries()) {
    expect(rect.x).toBeGreaterThanOrEqual(0);
    expect(rect.y).toBeGreaterThanOrEqual(0);
    expect(rect.x + rect.width).toBeLessThanOrEqual(479);
    expect(rect.y + rect.height).toBeLessThanOrEqual(313);
    for (const other of plates.slice(index + 1)) {
      expect(rect.x < other.x + other.width && rect.x + rect.width > other.x &&
        rect.y < other.y + other.height && rect.y + rect.height > other.y).toBe(false);
    }
  }
});
