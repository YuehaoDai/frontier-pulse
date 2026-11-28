export const extensionTypes = { skill: "Skill", mcp: "MCP", plugin: "Plugin", cli: "CLI" } as const;
export const statuses = { to_try: "待试", tried: "已试", daily_driver: "主力", dropped: "淘汰" } as const;
export type ArsenalStatus = keyof typeof statuses;

const ai = {
  extensions: {
    coding_engineering: "编码与工程化", frontend_ui_ux: "前端与 UI/UX 设计",
    browser_desktop_control: "浏览器与桌面操控", research_knowledge: "检索与知识管理",
    content_multimedia: "内容与多媒体创作", data_devops: "数据与自动化运维",
    agent_orchestration: "Agent 协作与编排", meta_skills: "元能力与安全治理",
  },
  ecosystem: {
    agent_workspace_orchestration: "Agent 工作区与编排台", agent_interaction_surfaces: "Agent 专用交互面",
    local_runtime_sandbox: "本地运行与沙箱基建", eval_observability: "评测与可观测性",
    vertical_agents: "垂直 Agent 应用",
    frontier_models: "前沿模型", coding_agents: "Coding Agent", open_source_frameworks: "开源框架",
    benchmarks_evaluation: "评测与基准", mcp_skills: "MCP 与 Skills", engineering_architecture: "工程架构",
    safety_alignment: "安全与对齐", industry_updates: "行业动态",
  },
};
const dictionaries = new Map<string, { extensions: Record<string, string>; ecosystem: Record<string, string> }>([
  ["ai", ai],
]);

export function categoryLabels(domain: string, module: "extensions" | "ecosystem"): Record<string, string> {
  return dictionaries.get(domain)?.[module] ?? {};
}

export function categoryKey(labels: Record<string, string>, id: string) {
  return id === "uncategorized" || Object.hasOwn(labels, id) ? id : "unknown";
}

export function categoryLabel(labels: Record<string, string>, id: string) {
  if (id === "uncategorized") return "未分类";
  return Object.hasOwn(labels, id) ? labels[id] : "未识别分类";
}

export function categoryFilters(labels: Record<string, string>, ids: string[], all: string) {
  const choices: Record<string, string> = { all, ...labels };
  if (ids.includes("uncategorized")) choices.uncategorized = "未分类";
  if (ids.some((id) => categoryKey(labels, id) === "unknown")) choices.unknown = "未识别分类";
  return choices;
}
