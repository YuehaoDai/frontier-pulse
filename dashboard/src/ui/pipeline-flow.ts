import type { PipelineEdge, PipelineTone } from "../pipeline-model.ts";
import { html, svg } from "./dom.ts";

type Point = { x: number; y: number };
type Curve = [Point, Point, Point, Point];
const palette: Record<PipelineTone, string> = { teal: "#76dfca", blue: "#a9c3ff", gold: "#f0c076", red: "#f6a0aa" };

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

function sample([start, a, b, end]: Curve, t: number) {
  const u = 1 - t;
  const left = u ** 3;
  const innerLeft = 3 * u * u * t;
  const innerRight = 3 * u * t * t;
  const right = t ** 3;
  return { x: left * start.x + innerLeft * a.x + innerRight * b.x + right * end.x,
    y: left * start.y + innerLeft * a.y + innerRight * b.y + right * end.y };
}

export function pipelineFlow(edges: PipelineEdge[]) {
  const canvas = html("canvas", { class: "pipeline-particles", "aria-hidden": "true" });
  const wires = svg("svg", { class: "pipeline-wires", "aria-hidden": "true", focusable: "false" });
  const strongest = Math.max(1, ...edges.map(({ weight }) => weight ?? 0));
  const paths = edges.map((edge, index) => {
    const glow = svg("path", { class: "pipeline-wire-glow" });
    const line = svg("path", { class: "pipeline-wire-line" });
    const group = svg("g", { "data-pipeline-edge": edge.id, "data-tone": edge.tone,
      "data-quiet": !edge.weight || null }, glow, line);
    wires.append(group);
    return { edge, glow, line, group, curve: null as Curve | null, alpha: 1,
      particles: edge.weight ? Math.ceil(Math.sqrt(edge.weight / strongest) * 4) : 0, seed: index * 0.381966 };
  });

  const motion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const mobile = window.matchMedia?.("(max-width: 759px)");
  let board: HTMLElement | null = null;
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
      path.group.toggleAttribute("data-dim", related === false || future);
      path.group.toggleAttribute("data-active", stage === path.edge.stage);
      path.alpha = related === false ? 0.12 : future ? 0.18 : 1;
    }
  }

  function mount(element: HTMLElement, nodes: Map<string, HTMLButtonElement>) {
    board = element;
    function theme() {
      const props = window.getComputedStyle(element);
      colors = {
        teal: props.getPropertyValue("--pipeline-teal").trim() || palette.teal,
        blue: props.getPropertyValue("--pipeline-blue").trim() || palette.blue,
        gold: props.getPropertyValue("--pipeline-gold").trim() || palette.gold,
        red: props.getPropertyValue("--pipeline-red").trim() || palette.red,
      };
    }
    function layout() {
      const bounds = element.getBoundingClientRect();
      const nextWidth = Math.round(bounds.width);
      const nextHeight = Math.round(bounds.height);
      const nextDensity = Math.min(2, window.devicePixelRatio || 1);
      if (nextWidth !== width || nextHeight !== height || nextDensity !== density) {
        width = nextWidth;
        height = nextHeight;
        density = nextDensity;
        if (!mobile?.matches) {
          wires.setAttribute("viewBox", "0 0 " + width + " " + height);
          if (width && height) {
            canvas.width = Math.round(width * density);
            canvas.height = Math.round(height * density);
          }
        }
      }
      if (width && height && !mobile?.matches) {
        const positions = new Map([...nodes].map(([id, node]) => [id, node.getBoundingClientRect()]));
        for (const path of paths) {
          const from = positions.get(path.edge.from);
          const to = positions.get(path.edge.to);
          if (!from || !to) continue;
          path.curve = cable(from, to, bounds);
          const d = curvePath(path.curve);
          path.glow.setAttribute("d", d);
          path.line.setAttribute("d", d);
        }
      }
      syncMotion();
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
      resize?.disconnect();
      watchTheme.disconnect();
      motion?.removeEventListener("change", syncMotion);
      mobile?.removeEventListener("change", layout);
      document.removeEventListener("visibilitychange", syncMotion);
      window.removeEventListener("resize", layout);
    };
  }

  return { wires, canvas, mount, emphasize };
}
