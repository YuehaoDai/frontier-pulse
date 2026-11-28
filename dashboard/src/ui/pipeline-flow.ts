import type { PipelineEdge, PipelineTone } from "../pipeline-model.ts";
import { html, svg } from "./dom.ts";

type Point = { x: number; y: number };
type Curve = [Point, Point, Point, Point];
const palette: Record<PipelineTone, string> = {
  teal: "#76dfca", blue: "#a9c3ff", gold: "#f0c076", red: "#f6a0aa", warn: "#ffb05e",
};

function cable(from: DOMRect, to: DOMRect, stage: DOMRect): Curve {
  if (Math.abs(from.left - to.left) < 4) {
    const x = from.left + from.width / 2 - stage.left;
    const y = from.bottom - stage.top;
    const nextY = to.top - stage.top;
    return [{ x, y }, { x, y: y + (nextY - y) / 2 }, { x, y: nextY - (nextY - y) / 2 }, { x, y: nextY }];
  }
  const x = from.right - stage.left;
  const y = from.top + from.height / 2 - stage.top;
  const nextX = to.left - stage.left;
  const nextY = to.top + to.height / 2 - stage.top;
  const mid = (x + nextX) / 2;
  return [{ x, y }, { x: mid, y }, { x: mid, y: nextY }, { x: nextX, y: nextY }];
}

const coordinates = ({ x, y }: Point) => x.toFixed(1) + " " + y.toFixed(1);
const curvePath = ([start, a, b, end]: Curve) =>
  "M" + coordinates(start) + " C" + [a, b, end].map(coordinates).join(" ");

function verticalCable(from: DOMRect, to: DOMRect, board: DOMRect, index: number) {
  // Connect to the outside of split rows so the cables never run behind a neighboring card.
  const narrow = from.width < to.width ? from : to;
  const left = narrow.width < board.width / 2
    ? narrow.left + narrow.width / 2 < board.left + board.width / 2 : index % 2 === 0;
  const inset = 5 + index % 6 * 3;
  const rail = left ? inset : board.width - inset;
  const port = (node: DOMRect) => ({ x: (left ? node.left : node.right) - board.left,
    y: node.top + node.height / 2 - board.top });
  const start = port(from);
  const end = port(to);
  const turn = Math.sign(end.y - start.y) * Math.min(14, Math.abs(end.y - start.y) / 3);
  return "M" + coordinates(start)
    + " C" + [coordinates({ x: rail, y: start.y }), coordinates({ x: rail, y: start.y }),
      coordinates({ x: rail, y: start.y + turn })].join(" ")
    + " V" + (end.y - turn).toFixed(1)
    + " C" + [coordinates({ x: rail, y: end.y }), coordinates({ x: rail, y: end.y }), coordinates(end)].join(" ");
}

function sample([start, a, b, end]: Curve, t: number) {
  const u = 1 - t;
  const left = u ** 3;
  const innerLeft = 3 * u * u * t;
  const innerRight = 3 * u * t * t;
  const right = t ** 3;
  return { x: left * start.x + innerLeft * a.x + innerRight * b.x + right * end.x,
    y: left * start.y + innerLeft * a.y + innerRight * b.y + right * end.y };
}

export function pipelineFlow(edges: PipelineEdge[], mobile: MediaQueryList | undefined) {
  const canvas = html("canvas", { class: "pipeline-particles", "aria-hidden": "true" });
  const wires = svg("svg", { class: "pipeline-wires", "aria-hidden": "true", focusable: "false", preserveAspectRatio: "none" });
  const strongest = Math.max(1, ...edges.map(({ weight, quiet }) => quiet ? 0 : weight ?? 0));
  const paths = edges.map((edge, index) => {
    const glow = svg("path", { class: "pipeline-wire-glow" });
    const line = svg("path", { class: "pipeline-wire-line" });
    const group = svg("g", { "data-pipeline-edge": edge.id, "data-tone": edge.tone, "data-health": edge.health,
      "data-member-failed": edge.memberFailed ? "true" : null, "data-quiet": edge.quiet ? "true" : null }, glow, line);
    wires.append(group);
    return { edge, glow, line, group, curve: null as Curve | null, alpha: 1,
      particles: !edge.quiet && edge.weight ? Math.ceil(Math.sqrt(edge.weight / strongest) * 4) : 0,
      seed: index * 0.381966 };
  });

  const motion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  let board: HTMLElement | null = null;
  let buttons: Map<string, HTMLButtonElement> | null = null;
  let context: CanvasRenderingContext2D | null | undefined;
  let frame: number | null = null;
  let width = 0;
  let height = 0;
  let density = 0;
  let colors = palette;

  function canAnimate() {
    return board?.isConnected && width > 0 && height > 0 && !document.hidden
      && !motion?.matches && !mobile?.matches && paths.some(({ particles, curve }) => particles > 0 && curve);
  }

  function clear() {
    if (frame !== null) window.cancelAnimationFrame(frame);
    frame = null;
    context?.clearRect(0, 0, width, height);
  }

  function hide() {
    clear();
    canvas.hidden = true;
  }

  function draw(time: number) {
    frame = null;
    const ctx = context;
    if (!ctx || !canAnimate()) {
      hide();
      return;
    }
    ctx.clearRect(0, 0, width, height);
    ctx.lineCap = "round";
    for (const { edge, curve, particles, seed, alpha } of paths) {
      if (!curve || !particles || alpha < 0.2) continue;
      const distance = Math.hypot(curve[3].x - curve[0].x, curve[3].y - curve[0].y);
      const color = colors[edge.tone];
      const duration = 1000 + distance * (edge.tone === "blue" ? 10 : 16);
      for (let index = 0; index < particles; index += 1) {
        const t = (time / duration + seed + index / particles) % 1;
        const head = sample(curve, t);
        const tail = sample(curve, Math.max(0, t - 16 / Math.max(30, distance)));
        const trail = ctx.createLinearGradient(tail.x, tail.y, head.x, head.y);
        trail.addColorStop(0, "transparent");
        trail.addColorStop(1, color);
        ctx.globalAlpha = alpha * 0.82;
        ctx.lineWidth = 2.4;
        ctx.strokeStyle = trail;
        ctx.beginPath();
        ctx.moveTo(tail.x, tail.y);
        ctx.lineTo(head.x, head.y);
        ctx.stroke();
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(head.x, head.y, 1.65, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    frame = window.requestAnimationFrame(draw);
  }

  function syncMotion() {
    board?.toggleAttribute("data-suspended", document.hidden);
    if (!canAnimate()) {
      hide();
      return;
    }
    if (context === undefined) context = canvas.getContext("2d");
    if (!context) return;
    canvas.hidden = false;
    context.setTransform(density, 0, 0, density, 0, 0);
    if (frame === null) frame = window.requestAnimationFrame(draw);
  }

  function emphasize(linked: Set<string> | null, stage: number) {
    for (const path of paths) {
      const related = linked?.has(path.edge.id);
      const future = stage > 0 && path.edge.stage > stage;
      path.group.toggleAttribute("data-related", related === true);
      path.group.toggleAttribute("data-dim", related === false || (related === undefined && future));
      path.group.toggleAttribute("data-active", stage === path.edge.stage);
      path.alpha = related === false ? 0.12 : related === undefined && future ? 0.18 : 1;
    }
  }

  function layout() {
    if (!board || !buttons) return;
    const bounds = board.getBoundingClientRect();
    width = Math.round(bounds.width);
    height = Math.round(bounds.height);
    density = Math.min(2, window.devicePixelRatio || 1);
    if (width && height) {
      const vertical = mobile?.matches === true;
      const viewBox = "0 0 " + width + " " + height;
      if (wires.getAttribute("viewBox") !== viewBox) wires.setAttribute("viewBox", viewBox);
      if (!vertical) {
        const pixelWidth = Math.round(width * density);
        const pixelHeight = Math.round(height * density);
        if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
        if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
      }
      const positions = new Map([...buttons].map(([id, node]) => [id, node.getBoundingClientRect()]));
      for (const [index, path] of paths.entries()) {
        const from = positions.get(path.edge.from);
        const to = positions.get(path.edge.to);
        if (!from || !to) continue;
        const curve = vertical ? null : cable(from, to, bounds);
        path.curve = curve;
        const d = curve ? curvePath(curve) : verticalCable(from, to, bounds, index);
        if (d !== path.line.getAttribute("d")) {
          path.glow.setAttribute("d", d);
          path.line.setAttribute("d", d);
        }
      }
    }
    syncMotion();
  }

  function mount(element: HTMLElement, nodes: Map<string, HTMLButtonElement>) {
    board = element;
    buttons = nodes;
    function theme() {
      const props = window.getComputedStyle(element);
      colors = {
        teal: props.getPropertyValue("--pipeline-teal").trim() || palette.teal,
        blue: props.getPropertyValue("--pipeline-blue").trim() || palette.blue,
        gold: props.getPropertyValue("--pipeline-gold").trim() || palette.gold,
        red: props.getPropertyValue("--pipeline-red").trim() || palette.red,
        warn: props.getPropertyValue("--pipeline-warn").trim() || palette.warn,
      };
    }
    const resize = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(layout);
    resize?.observe(element);
    const watchTheme = new MutationObserver(theme);
    watchTheme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    motion?.addEventListener("change", syncMotion);
    mobile?.addEventListener("change", layout);
    document.addEventListener("visibilitychange", syncMotion);
    window.addEventListener("resize", layout);
    theme();
    layout();
    return () => {
      clear();
      board = null;
      buttons = null;
      resize?.disconnect();
      watchTheme.disconnect();
      motion?.removeEventListener("change", syncMotion);
      mobile?.removeEventListener("change", layout);
      document.removeEventListener("visibilitychange", syncMotion);
      window.removeEventListener("resize", layout);
    };
  }

  return { wires, canvas, mount, layout, emphasize };
}
