// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { pareto } from "../src/analytics.ts";
import { parseManifest, parseSnapshot } from "../src/data/contract.ts";
import { paretoPlot } from "../src/ui/chart.ts";
import { fixture } from "./fixtures.ts";
import { board, run } from "./records.ts";

let unmount: (() => void) | undefined;
afterEach(() => { unmount?.(); document.body.replaceChildren(); });

function mountChart(runs: ReturnType<typeof run>[]) {
  const { files, manifest } = fixture();
  const [cohort] = parseSnapshot("benchmarks", { ...files.benchmarks, cohorts: [board("close", runs)] },
    parseManifest(manifest).domains[0]).cohorts;
  const selections: string[] = [];
  const plot = paretoPlot(cohort, pareto(cohort), [], null, (id) => selections.push(id));
  document.body.append(plot.figure);
  const chart = plot.figure.querySelector<SVGSVGElement>("#pareto-chart")!;
  // jsdom does not lay out SVG. Supply the SVG size and an inverse screen transform for a scaled,
  // offset chart while exercising the real drawing and event listeners.
  Object.defineProperty(chart, "getBoundingClientRect", { value: () => ({ width: 479, height: 313 }) });
  Object.defineProperty(chart, "getScreenCTM", { value: () => ({
    inverse: () => ({ a: 0.5, b: 0, c: 0, d: 0.5, e: -20, f: -10 }),
  }) });
  unmount = plot.mount();
  return { chart, selections };
}

function pointerAt(type: string, x: number, y: number) {
  return new MouseEvent(type, { bubbles: true, detail: 1, clientX: 2 * x + 40, clientY: 2 * y + 20 });
}

it("selects both adjacent runs at their own centers through an overlapping event target", () => {
  const { chart, selections } = mountChart([run("left", 60, 0.97), run("right", 60, 1)]);
  const overlapping = chart.querySelector('[data-run-point="left"]')!;
  // These centers are 12 SVG pixels apart, both within the original 14 px hit circle.
  overlapping.dispatchEvent(pointerAt("click", 440, 127));
  overlapping.dispatchEvent(pointerAt("click", 452, 127));
  chart.dispatchEvent(pointerAt("click", 400, 127));
  expect(selections).toEqual(["left", "right"]);
});

it("shows the tooltip for the nearest run when the pointer crosses adjacent centers", () => {
  const { chart } = mountChart([run("left", 60, 0.97), run("right", 60, 1)]);
  chart.dispatchEvent(pointerAt("pointermove", 440, 127));
  const tooltip = document.querySelector<HTMLDivElement>(".chart-tooltip")!;
  expect(tooltip.hidden).toBe(false);
  expect(tooltip.querySelector("strong")?.textContent).toBe("LEFT");
  chart.dispatchEvent(pointerAt("pointermove", 452, 127));
  expect(tooltip.querySelector("strong")?.textContent).toBe("RIGHT");
});

it("breaks coincident point ties by run ID", () => {
  const { chart, selections } = mountChart([run("right", 60, 1), run("left", 60, 1)]);
  chart.querySelector('[data-run-point="right"]')!.dispatchEvent(pointerAt("click", 452, 127));
  expect(selections).toEqual(["left"]);
});
