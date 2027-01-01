export const PAGES = ["today", "plan", "weather", "speaker", "more", "server", "memory", "settings"];
export const TABS = ["today", "plan", "weather", "speaker", "more"];
export const PARENTS = { server: "more", memory: "more", settings: "more" };
export const SKELETON = {
  today: [290, 78, 150, 130],
  plan: [44, 220, 90],
  weather: [330, 260],
  speaker: [150, 170, 90],
  more: [180, 60],
  server: [110, 150, 90],
  memory: [60, 240],
  settings: [100, 100, 60],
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
    agentDraft: { task: "", effort: "normal", agent: "", model: "", variant: "" },
  };
}
