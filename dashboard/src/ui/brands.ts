import type { BenchmarkRun } from "../data/module-schemas.ts";
import { svg } from "./dom.ts";

const marks = {
  starburst: "M12 10V2m0 20v-8M10 12H2m20 0h-8m-1-2 4-7m-10 18 4-7m-1-1-7 4M21 7l-7 4m-4 0L3 7m18 10-7-4m-1 1 4 7M7 3l4 7",
  knot: "M9 3a4.5 4.5 0 0 1 7 2.8V12l-4 2.3",
  sparkle: "M12 2c1.35 6.1 3.9 8.65 10 10-6.1 1.35-8.65 3.9-10 10C10.65 15.9 8.1 13.35 2 12 8.1 10.65 10.65 8.1 12 2Z",
  whale: "M2 7c2 0 3.2 1.2 4 3.1 1.6-.9 3.1-1.3 5.2-1.3 3.4 0 4.1 2.6 7.3 2.6.9 0 2-.5 3.5-1.6-.5 4.1-4.6 7.7-9.4 7.7-4.4 0-7.8-2.6-8.7-6.8C2.5 10.4 1.8 9.2 2 7Zm13 5h.1",
  orbit: "m3 20 18-16M17 4h4v4M6 4h3m-1.5-1.5v3m5.5 13h4m-2-2v4M3 8.5l12.5 12",
  goggles: "M3 10 5 5h14l2 5v7l-4 1h-3l-2-2-2 2H7l-4-1ZM7 8h3v5H7Zm7 0h3v5h-3Z",
  crescent: "M18.8 16.4A8.8 8.8 0 0 1 7.6 5.2 8.8 8.8 0 1 0 18.8 16.4ZM16 4v7m-3.5-3.5h7",
  zigzag: "M4 5h16l-4 5-8 4-4 5h16",
  prism: "m12 2 8.7 5v10L12 22l-8.7-5V7Zm0 0v10m8.7-5L12 12m-8.7-5L12 12m0 0v10",
  loop: "M13 12c-2.3-3.7-4-6.1-6.3-6.1C3.7 5.9 2 9.5 2 13c0 3 1.3 5.1 3.8 5.1 3.2 0 4.9-4.1 6.2-6.1 1.8-3 3.4-6.1 5.5-6.1 2.9 0 4.5 3.6 4.5 7.1 0 3-1.3 5.1-3.8 5.1-2 0-3.1-1.9-5.2-6.1Z",
  stair: "M3 19V6h4v4h3V6h4v4h3V6h4v13h-4v-5h-3v3h-4v-3H7v5Z",
  waves: "M2 14 6 6l4 12 4-12 4 12 4-8",
  shift: "M4 16h9V5H9v7H4Zm7 3h9V8h-4v7h-5Z",
  horizon: "M3 17c5 5 13 5 18-1M5 13l3-6 3 6m-5-2h4m5-4 2.5 6L20 7",
  brackets: "m8 5-6 7 6 7m8-14 6 7-6 7m-3-16-2 18",
  eye: "M2 12s4-5.5 10-5.5S22 12 22 12s-4 5.5-10 5.5S2 12 2 12Zm14 0a4 4 0 1 0-8 0 4 4 0 1 0 8 0Z",
  chevrons: "m3 7 6 5-6 5m6-10 6 5-6 5m9-8h3m-3 6h3",
  cube: "m12 2 9 5v10l-9 5-9-5V7Zm-9 5 9 5 9-5m-9 5v10",
  wave: "M3 11c4-8 7 4 11 1 2-1 3-5 7-5M3 17c4-8 7 4 11 1 2-1 3-5 7-5",
  terminal: "M3 5h18v14H3Zm4 4 3.5 3L7 15m6 0h4",
  diamond: "m12 2 9 10-9 10L3 12Zm0 5 4 5-4 5-4-5Z",
  arch: "M3 18V9l9-5 9 5v9M7 18v-6l5-3 5 3v6",
  lambda: "m4 19 7-14m-3 0h3l8 14m-3-5h5",
  bolt: "m13 2-9 12h7l-1 8 10-12h-7Z",
  anvil: "M2 7h20l-4 5h-5v4l4 3H7l4-3v-4H7Z",
  grid: "M4 4h6v6H4Zm10 0h6v6h-6Zm-10 10h6v6H4Zm10 0h6v6h-6Z",
  ruler: "M3 5v14h18M7 15v-3m4 3V9m4 6v-5m4 5V6",
  book: "M3 4h7l2 2 2-2h7v15h-7l-2 2-2-2H3Zm9 2v15",
  flag: "M5 22V3h14l-3 4 3 4H5",
  radar: "M21 12a9 9 0 1 1-9-9m4 9a4 4 0 1 1-4-4m0 4 8-8",
};

type Mark = keyof typeof marks;
export type Brand = { id: string; label: string; color: string; dark: string; mark: Mark };
type Family = Brand & { names: RegExp };

const families: Family[] = [
  { id: "anthropic", label: "Anthropic", color: "#D97757", dark: "#F0A98E", mark: "starburst",
    names: /\b(?:anthropic|claude|(?:fable|haiku|opus|sonnet)\s+\d)\b/i },
  { id: "openai", label: "OpenAI", color: "#10A37F", dark: "#56C5A5", mark: "knot",
    names: /\b(?:openai|codex|gpt(?:\b|[0-9])|o[134]\b|chatgpt)\b/i },
  { id: "google", label: "Google", color: "#2563EB", dark: "#88ACFF", mark: "sparkle",
    names: /\b(?:google|gemini|gemma|antigravity)\b/i },
  { id: "deepseek", label: "DeepSeek", color: "#4D6BFE", dark: "#9AABFF", mark: "whale",
    names: /\bdeep[\s-]?seek\b/i },
  { id: "xai", label: "xAI", color: "#18181B", dark: "#E4E4E7", mark: "orbit", names: /\b(?:xai|grok)\b/i },
  { id: "microsoft", label: "GitHub / Microsoft", color: "#6E40C9", dark: "#BD9AF7", mark: "goggles",
    names: /\b(?:copilot|microsoft|phi-?\d*|github)\b/i },
  { id: "moonshot", label: "Moonshot", color: "#0284C7", dark: "#6ECDF3", mark: "crescent",
    names: /\b(?:moonshot|kimi(?:code)?|k2\.\d+)\b/i },
  { id: "zhipu", label: "Zhipu / Z.ai", color: "#4F46E5", dark: "#A8A5FF", mark: "zigzag",
    names: /\b(?:zhipu|glm(?:\b|[0-9])|z[\s.-]?code|z\.ai)\b/i },
  { id: "alibaba", label: "Alibaba", color: "#7C3AED", dark: "#C0A2FF", mark: "prism", names: /\b(?:alibaba|qwen)(?=\b|\d)/i },
  { id: "meta", label: "Meta", color: "#0668E1", dark: "#75B2FF", mark: "loop", names: /\b(?:meta|llama|muse)(?=\b|\d)/i },
  { id: "mistral", label: "Mistral", color: "#D97706", dark: "#F3BC67", mark: "stair",
    names: /\b(?:mistral|devstral|magistral|pixtral|codestral)(?=\b|\d)/i },
  { id: "minimax", label: "MiniMax", color: "#BE2F59", dark: "#F497B4", mark: "waves", names: /\bmini[\s-]?max\b/i },
  { id: "bytedance", label: "ByteDance", color: "#0868C8", dark: "#76D8E8", mark: "shift",
    names: /\b(?:bytedance|doubao|seed(?:ance|ream)?)(?=\b|\d)/i },
  { id: "amazon", label: "Amazon Nova", color: "#7E5460", dark: "#E5A5B4", mark: "horizon",
    names: /\b(?:amazon|aws|nova)\b/i },
  { id: "cohere", label: "Cohere", color: "#A7551B", dark: "#F2AD7B", mark: "brackets",
    names: /\b(?:cohere|command[\s-]?[ar]\b|north mini)\b/i },
  { id: "nvidia", label: "NVIDIA", color: "#5D820F", dark: "#BAE46A", mark: "eye", names: /\b(?:nvidia|nemotron)\b/i },
  { id: "cognition", label: "Cognition", color: "#575C6D", dark: "#AEBCD4", mark: "chevrons",
    names: /\b(?:cognition|devin|swe-[12](?:\.\d+)?)\b/i },
  { id: "cursor", label: "Cursor", color: "#383B42", dark: "#D8DCE5", mark: "cube", names: /\bcursor\b/i },
  { id: "windsurf", label: "Windsurf", color: "#0C756A", dark: "#83DACA", mark: "wave", names: /\b(?:windsurf|cascade)\b/i },
  { id: "opencode", label: "OpenCode", color: "#5753A2", dark: "#AEA9EE", mark: "terminal", names: /\bopen[\s-]?code\b/i },
  { id: "roo", label: "Roo Code", color: "#98631B", dark: "#E9BB75", mark: "diamond", names: /\broo\b/i },
  { id: "cline", label: "Cline", color: "#19767B", dark: "#80D4D8", mark: "arch", names: /\bcline\b/i },
  { id: "aider", label: "Aider", color: "#4261A4", dark: "#99B9F2", mark: "lambda", names: /\baider\b/i },
  { id: "alma", label: "Alma", color: "#AC3B70", dark: "#ED9FC4", mark: "sparkle", names: /\balma\b/i },
  { id: "amp", label: "Amp", color: "#B83933", dark: "#FA938D", mark: "bolt", names: /\bamp\b/i },
  { id: "forge", label: "Forge", color: "#9D501D", dark: "#EEAC7B", mark: "anvil", names: /\bforge\b/i },
  { id: "stepfun", label: "StepFun", color: "#3D7791", dark: "#8DCEE4", mark: "stair", names: /\bstep(?:fun|\s+\d)\b/i },
  { id: "baidu", label: "Baidu", color: "#554ACE", dark: "#ADA6FF", mark: "sparkle", names: /\b(?:baidu|ernie)\b/i },
  { id: "tencent", label: "Tencent", color: "#235EC2", dark: "#8CB7FF", mark: "horizon",
    names: /\b(?:tencent|hunyuan)\b/i },
  { id: "xiaomi", label: "Xiaomi", color: "#BF581D", dark: "#FFA66F", mark: "zigzag", names: /\b(?:xiaomi|mimo)\b/i },
  { id: "liquid", label: "Liquid AI", color: "#4B7277", dark: "#98CED3", mark: "wave", names: /\b(?:liquid ai|lfm\d)/i },
  { id: "upstage", label: "Upstage", color: "#6E539E", dark: "#C9A9F9", mark: "sparkle", names: /\b(?:upstage|solar pro)\b/i },
];

const sources: Record<string, [string, string, string, Mark]> = {
  artificial_analysis_coding_agents: ["AA Coding Agents", "#326EAE", "#8CBDF3", "terminal"],
  artificial_analysis_models: ["AA Intelligence Index", "#4454A5", "#A3B0F1", "grid"],
  benchmark_almanac: ["Benchmark Almanac", "#815698", "#C7A8DE", "book"],
  cognition_frontiercode: ["Cognition FrontierCode", "#006D68", "#77C9BD", "chevrons"],
  frontier_harness_arena: ["FrontierHarness Arena", "#966221", "#DFC082", "flag"],
  frontier_harness_eval: ["FrontierHarness Eval", "#9C4D43", "#EEA79B", "ruler"],
  livebench: ["LiveBench", "#2A744B", "#9BDAB4", "radar"],
  terminal_bench: ["Terminal-Bench", "#4C5462", "#BBC5D6", "terminal"],
};

function fallback(name: string) {
  const label = name.trim() || "厂商未披露";
  const key = label.normalize("NFKC").toLowerCase().replace(/\s+/g, " ");
  const hash = [...key].reduce((value, letter) => Math.imul(value ^ letter.codePointAt(0)!, 16777619), 2166136261) >>> 0;
  const hue = hash % 360;
  return { id: "unlisted-" + hash.toString(36), label, color: `oklch(0.53 0.09 ${hue})`,
    dark: `oklch(0.76 0.08 ${hue})`, mark: "diamond" } satisfies Brand;
}

export function brandFor(name: string): Brand {
  const normalized = name.normalize("NFKC");
  return families.find((family) => family.names.test(normalized)) ?? fallback(name);
}

export function benchmarkBrand(id: string): Brand {
  const source = Object.hasOwn(sources, id) ? sources[id] : undefined;
  if (!source) return fallback(id);
  const [label, color, dark, mark] = source;
  return { id, label, color, dark, mark };
}

export function runBrand(run: BenchmarkRun) {
  return brandFor(run.model?.name || run.harness?.name || run.display_name || "");
}

export const brandStyle = (brand: Brand) => "--brand-light:" + brand.color + ";--brand-night:" + brand.dark;

export function brandIcon(brand: Brand) {
  const attrs = { class: "brand-icon", viewBox: "0 0 24 24", "aria-hidden": "true", "data-brand": brand.id,
    style: brandStyle(brand), fill: "none", stroke: "currentColor", "stroke-width": 1.8,
    "stroke-linecap": "round", "stroke-linejoin": "round" };
  if (brand.mark === "knot") return svg("svg", attrs,
    ...Array.from({ length: 6 }, (_, index) => svg("path", { d: marks.knot, transform: "rotate(" + index * 60 + " 12 12)" })));
  return svg("svg", attrs, svg("path", { d: marks[brand.mark], fill: brand.mark === "sparkle" ? "currentColor" : "none" }));
}
