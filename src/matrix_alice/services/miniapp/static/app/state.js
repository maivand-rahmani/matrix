import { emptyAgentDraft } from "../features/agent-run/model.js";

export const PAGES = ["today", "work", "agents", "system", "settings", "plan", "weather", "speaker", "more", "server", "memory"];
export const TABS = ["today", "work", "agents", "system", "settings"];
export const PARENTS = {
  plan: "work",
  weather: "today",
  speaker: "system",
  server: "system",
  memory: "settings",
  more: "settings",
};
export const SKELETON = {
  today: [290, 78, 150, 130],
  work: [44, 180, 150, 90],
  agents: [44, 180, 120, 120],
  system: [180, 120, 140, 120],
  settings: [100, 100, 60, 160],
  plan: [44, 220, 90],
  weather: [330, 260],
  speaker: [150, 170, 90],
  more: [180, 60],
  server: [110, 150, 90],
  memory: [60, 240],
};

export function createState(screen = "today") {
  return {
    screen,
    cache: {},
    name: "",
    segment: "tasks",
    mode: "command",
    draft: "",
    filter: "",
    problem: "",
    agentsSegment: "models",
    agentsRolesExpanded: false,
    systemSegment: "overview",
    settingsSegment: "general",
    agentDraft: emptyAgentDraft(),
  };
}
