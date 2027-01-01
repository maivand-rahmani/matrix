import { icon } from "../../shared/ui/icons.js";
import { weatherArt } from "../../shared/ui/weather-art.js";

export function createTodayPage({
  t,
  h,
  haptic,
  state,
  run,
  show,
  addSheet,
  taskRow,
  kit,
}) {
  return function renderToday(d) {
    const part = d.hour < 5 ? "night" : d.hour < 12 ? "morning" : d.hour < 18 ? "day" : d.hour < 23 ? "evening" : "night";
    const w = d.weather;
    const greeting = t(part) + (state.name ? ", " + state.name : "");
    const go = (screen) => () => {
      haptic("pick");
      show(screen);
    };
    const hero = h("button", {
      type: "button",
      class: "hero tap " + (w ? kit.skyClass(w) : part === "night" ? "sk-night" : "sk-violet"),
      onclick: go("weather"),
    },
      w ? weatherArt(w.sky, w.night, true) : null,
      h("div", { class: "small" }, d.date),
      h("div", { class: "title", style: "max-width:" + (w ? "60%" : "100%") }, greeting),
      w ? [
        h("div", { class: "big" }, w.temp + "°"),
        h("div", { class: "small" }, w.city + " · " + w.words + " · ↑" + w.high + "° ↓" + w.low + "°"),
        kit.hoursStrip(w.hours.slice(0, 6)),
      ] : h("div", { class: "small", style: "margin-top:10px" }, d.city ? t("no_weather") : t("set_city")));

    const alerts = d.attention.map((a) => {
      const map = {
        approvals: ["key", "orange", () => { state.segment = "goals"; show("plan"); }],
        questions: ["question", "violet", () => { state.segment = "goals"; show("plan"); }],
        jobs: ["alert", "red", () => { state.segment = "work"; show("plan"); }],
        server: ["server", "red", () => show("server")],
        speaker: ["speaker", "orange", () => show("speaker")],
      }[a.kind];
      if (!map) return null;
      const sub = a.kind === "server"
        ? a.problems.map((p) => t("p_" + p)).join(", ")
        : a.kind === "speaker" ? t("attention_speaker_sub") : t("tap_to_open");
      return h("button", {
        type: "button",
        class: "alert tap",
        onclick: () => {
          haptic();
          map[2]();
        },
      }, kit.tile(map[0], map[1]),
        h("span", { class: "main" }, t("attention_" + a.kind, { n: a.count }), h("small", null, sub)),
        icon("chevron"));
    });

    const all = d.open + d.done;
    const tasks = h("section", { class: "card" },
      h("div", { class: "progress" },
        kit.ring(all ? (d.done / all) * 100 : 0, all ? d.done + "/" + all : "0", "var(--green)", 64),
        h("div", null,
          h("b", null, !all ? t("no_tasks") : !d.open ? t("all_done") : t("done_of", { done: d.done, all })),
          h("small", null, !all ? t("add_first") : !d.open ? t("great_day") : t("left", { n: d.open })))),
      d.tasks.length ? h("div", { class: "inner" }, d.tasks.map(taskRow)) : null);

    const timeline = h("section", { class: "card" },
      h("h2", null, t("timeline")),
      d.timeline.length
        ? d.timeline.map((item) => h("div", { class: "timeline " + item.kind }, h("time", null, item.time), h("i"), h("div", null, item.title)))
        : h("div", { class: "muted" }, t("free_day")),
      d.calendar_failed ? h("div", { class: "muted" }, t("calendar_failed")) : null);

    const quick = h("div", { class: "quick" }, [
      ["q_task", "plus", "green", () => addSheet("task")],
      ["q_reminder", "bell", "violet", () => addSheet("reminder")],
      ["q_pause", "pause", "orange", () => run("speaker.key", { key: "pause" })],
      ["q_chat", "chat", "blue", () => run("settings.new")],
    ].map(([label, name, color, action]) => h("button", {
      type: "button",
      class: "tap",
      onclick: () => {
        haptic();
        action();
      },
    }, kit.tile(name, color), t(label))));

    return [hero, alerts.length ? h("div", null, alerts) : null, quick, tasks, timeline];
  };
}
