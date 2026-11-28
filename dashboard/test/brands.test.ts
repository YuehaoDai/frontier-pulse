// @vitest-environment jsdom
import { expect, it } from "vitest";
import { benchmarkBrand, brandFor, brandIcon } from "../src/ui/brands.ts";

it.each([
  ["Claude Fable 5.2", "anthropic", "#D97757"],
  ["Codex CLI", "openai", "#10A37F"],
  ["o3-pro", "openai", "#10A37F"],
  ["Antigravity CLI", "google", "#2563EB"],
  ["DeepSeek V4.1 Flash 1017", "deepseek", "#4D6BFE"],
  ["Grok Build", "xai", "#18181B"],
  ["GitHub Copilot CLI", "microsoft", "#6E40C9"],
  ["KimiCode", "moonshot", "#0284C7"],
  ["GLM-5.3-Flash", "zhipu", "#4F46E5"],
  ["Qwen3.8-Flash-Next", "alibaba", "#7C3AED"],
  ["Llama-3.3", "meta", "#0668E1"],
  ["Devstral 2", "mistral", "#D97706"],
  ["OpenCode v2", "opencode", "#5753A2"],
])("resolves %s to its brand ink and SVG mark", (name, id, color) => {
  const brand = brandFor(name);
  expect(brand).toMatchObject({ id, color });
  const mark = brandIcon(brand);
  expect(mark.namespaceURI).toBe("http://www.w3.org/2000/svg");
  expect(mark.getAttribute("data-brand")).toBe(id);
  expect(mark.childElementCount).toBeGreaterThan(0);
});

it("keeps the xAI mark visible on the dark chart surface", () => {
  expect(brandFor("xAI").dark).toBe("#E4E4E7");
});

it("gives unrecognized families stable marks without guessing their provider", () => {
  const unknown = brandFor("Independent Model 5");
  expect(brandFor("  independent model 5 ")).toMatchObject({ id: unknown.id, color: unknown.color });
  expect(unknown.id).not.toBe(brandFor("Different project").id);
  expect(unknown.id).not.toBe(brandFor("GPT-5").id);
});

it("gives the eight data sources their own color in the benchmark rail", () => {
  const colors = ["artificial_analysis_coding_agents", "artificial_analysis_models", "benchmark_almanac",
    "cognition_frontiercode", "frontier_harness_arena", "frontier_harness_eval", "livebench", "terminal_bench"]
    .map((id) => benchmarkBrand(id).color);
  expect(new Set(colors).size).toBe(8);
});
