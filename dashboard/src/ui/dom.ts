import { publicHttps } from "../data/security.ts";
import type { Evidence } from "../data/module-schemas.ts";
import type { SourceHealth } from "../data/contract.ts";

type Attributes = Record<string, string | number | boolean | null | undefined>;
type Child = string | number | Node | null | undefined | false;

function attributes(node: Element, values: Attributes) {
  for (const [name, value] of Object.entries(values)) {
    if (value !== null && value !== undefined && value !== false) {
      node.setAttribute(name, value === true ? "" : String(value));
    }
  }
}

export function html<K extends keyof HTMLElementTagNameMap>(
  tag: K, values: Attributes = {}, ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  attributes(node, values);
  for (const child of children) {
    if (child !== null && child !== undefined && child !== false) node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

export function svg<K extends keyof SVGElementTagNameMap>(tag: K, values: Attributes = {}, ...children: (Node | string)[]) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  attributes(node, values);
  node.append(...children);
  return node;
}

const icons = {
  pulse: "M2 13h5l4-9 4 16 4-10h3",
  brief: "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5",
  bench: "M4 4v16h16M8 15l4-5 3 2 5-6",
  ext: "m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10",
  radar: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Zm-4 0 7-7",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4m0-14.2-1.4 1.4m-11.4 11.4-1.4 1.4",
  moon: "M20.5 15A8.5 8.5 0 0 1 9 3.5 8.5 8.5 0 1 0 20.5 15Z",
  chevron: "m6 9 6 6 6-6",
  arrow: "M4 12h15m-6-6 6 6-6 6",
  back: "M20 12H5m6-6-6 6 6 6",
  sort: "m9 8 3-3 3 3m-6 8 3 3 3-3",
  sortUp: "m7 14 5-5 5 5",
  sortDown: "m7 10 5 5 5-5",
  check: "m5 12 4 4L19 6",
  alert: "M12 4 3 20h18L12 4Zm0 6v4m0 3v.5",
  stop: "M6 6l12 12M18 6 6 18",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9-1v6m0-10v.5",
  spark: "M12 2v20M2 12h20M5 5l14 14m0-14L5 19",
  external: "M14 4h6v6m0-6-9 9m7-1v8H4V6h8",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Zm-1.5 5 4.5 4.5",
  refresh: "M20 7v5h-5M4 17v-5h5m10-.5A7.5 7.5 0 0 0 6 6m-1 6.5A7.5 7.5 0 0 0 18 18",
  shield: "M12 3 4 6v5c0 5 3 8 8 10 5-2 8-5 8-10V6l-8-3Zm-3 9 2 2 4-4",
  branch: "M3 12h5m8-7h5m-5 7h5m-5 7h5M8 12h8M8 12c4 0 4-7 8-7M8 12c4 0 4 7 8 7",
  broadcast: "M12 20v-6m0 0a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM7.8 7.8a6 6 0 0 0 0 8.4m8.4 0a6 6 0 0 0 0-8.4M5 5a10 10 0 0 0 0 14m14 0a10 10 0 0 0 0-14",
  play: "m8 5 11 7-11 7Z",
  pause: "M9 5v14m6-14v14",
  replay: "M4 11a8 8 0 1 1 2 6m-2-6V5m0 6h6",
  step: "m6 5 9 7-9 7Zm12 0v14",
  cinema: "M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5",
  cinemaExit: "M4 9h5V4m11 5h-5V4M9 20v-5H4m11 5v-5h5",
  copy: "M9 9h10v11H9zM5 15H4V4h11v1",
};

export function icon(name: keyof typeof icons, className = "icon") {
  return svg("svg", { class: className, viewBox: "0 0 24 24", "aria-hidden": "true", fill: "none",
    stroke: "currentColor", "stroke-width": 1.65, "stroke-linecap": "round", "stroke-linejoin": "round" },
  svg("path", { d: icons[name] }));
}

export function action(label: string, onClick: () => void, values: Attributes = {}) {
  const button = html("button", { type: "button", ...values }, label);
  button.addEventListener("click", onClick);
  return button;
}

export function externalLink(value: unknown, label: string) {
  const url = publicHttps(value);
  return url ? html("a", { class: "source-link", href: url, target: "_blank",
    rel: "noopener noreferrer", referrerpolicy: "no-referrer" }, label, icon("external")) : null;
}

export function evidenceLinks(items: Evidence[], sources: SourceHealth[], primaryOnly = false) {
  const list = items.filter((item) => !primaryOnly || item.kind === "primary");
  return list.map((item) => {
    const url = publicHttps(item.source_url);
    if (!url) return null;
    const source = sources.find((source) => source.source_id === item.source_id)?.label ?? item.source_id;
    const repeated = list.filter((entry) => entry.source_id === item.source_id).length > 1;
    return externalLink(url, repeated ? source + " · " + new URL(url).hostname : source);
  });
}

export function timestamp(value: string | null, timezone: string) {
  if (!value) return html("span", { class: "mono muted" }, "—");
  const formatted = new Intl.DateTimeFormat("sv-SE", { timeZone: timezone, year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset" }).format(new Date(value));
  return html("time", { class: "mono", datetime: value, title: value }, formatted);
}

export const summarize = (title: Child, className = "") =>
  html("summary", { class: className }, title, icon("chevron", "icon chevron"));

export function panel(title: string, content: Child, extra?: Child, className = "") {
  return html("section", { class: "panel " + className },
    html("header", { class: "panel-head" }, html("h2", {}, title), extra), content);
}

export function empty(message = "当期暂无记录", actionButton?: HTMLButtonElement) {
  return html("div", { class: "empty" }, html("p", {}, message), actionButton);
}

export function focusAndScroll(
  node: HTMLElement | null | undefined,
  block: ScrollLogicalPosition = "nearest",
) {
  node?.focus({ preventScroll: true });
  node?.scrollIntoView?.({ block });
}

export function queryTokens(raw: string): string[] {
  const trimmed = raw.trim().toLocaleLowerCase();
  return trimmed ? trimmed.split(/\s+/).filter(Boolean) : [];
}

export function matchesTokens(haystack: string | undefined, tokens: string[]): boolean {
  if (!tokens.length) return true;
  if (!haystack) return false;
  return tokens.every((token) => haystack.includes(token));
}

export function toggleGroup(label: string, data: string, options: Record<string, string>,
  current: string, change: (value: string) => void) {
  const group = html("div", { class: "group", role: "group", "aria-label": label });
  const buttons = new Map<string, HTMLButtonElement>();
  const select = (value: string) => {
    for (const [key, button] of buttons) button.setAttribute("aria-pressed", String(value === key));
  };
  for (const [key, name] of Object.entries(options)) {
    const button = action(name, () => { select(key); change(key); },
      { class: "filter", ["data-" + data]: key });
    buttons.set(key, button);
    group.append(button);
  }
  select(current);
  return { group, select, button: (value: string) => buttons.get(value) };
}

export function options(node: HTMLSelectElement, values: [string, string][], current: string | null) {
  node.replaceChildren(...values.map(([id, label]) => html("option", { value: id }, label)));
  if (current !== null) node.value = current;
}

export function dataTable(headers: string[], rows: HTMLTableRowElement[], label: string, numeric: number[]) {
  return html("table", { class: "table", "aria-label": label, role: "table" },
    html("thead", { role: "rowgroup" }, html("tr", { role: "row" },
      ...headers.map((name, index) => html("th", { scope: "col", role: "columnheader",
        class: numeric.includes(index) ? "num" : "" }, name)))),
    html("tbody", { role: "rowgroup" }, ...rows));
}

export function cell(label: string, value: Child, numeric = false) {
  return html("td", { class: numeric ? "num mono" : "", role: "cell" },
    html("span", { class: "cell-label", "aria-hidden": "true" }, label), value);
}
