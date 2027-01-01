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
  sheets,
  confirm,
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

    const alerts = (d.attention || []).map((a) => {
      const map = {
        approvals: ["key", "orange", () => show("work", "goals")],
        questions: ["question", "violet", () => show("work", "goals")],
        jobs: ["alert", "red", () => show("work", "work")],
        server: ["server", "red", () => show("system")],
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
      h("div", { class: "between" },
        h("h2", { style: "margin-bottom:0" }, t("timeline")),
        kit.smallButton(t("add_event"), () => openEventSheet(), false)),
      (d.timeline || []).length
        ? h("div", { style: "margin-top:8px" }, d.timeline.map((item) => h("div", { class: "timeline " + item.kind }, h("time", null, item.time), h("i"), h("div", null, item.title))))
        : h("div", { class: "muted", style: "margin-top:8px" }, t("free_day")),
      d.calendar_failed ? h("div", { class: "muted" }, t("calendar_failed")) : null);

    const openNoteSheet = (note) => {
      const editing = !!(note && note.id !== undefined && note.id !== null);
      const input = h("textarea", {
        rows: "5",
        maxlength: 4000,
        placeholder: t("note_ph"),
      });
      if (editing) input.value = note.text || "";
      let busy = false;
      const save = async () => {
        const text = input.value.trim();
        if (busy || !text) {
          input.focus();
          return;
        }
        busy = true;
        const body = editing
          ? await run("note.edit", { id: note.id, text })
          : await run("note.add", { text });
        busy = false;
        if (body.ok) sheets.close(true);
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
      });
      const actions = [kit.button(t("cancel"), () => sheets.close())];
      if (editing) {
        actions.push(kit.button(t("remove"), async () => {
          if (await confirm(t("sure_note"), t("remove"), note.text)) {
            run("note.delete", { id: note.id }, { quiet: true });
          }
        }, "danger"));
      }
      actions.push(kit.button(t("save"), save, "primary"));
      sheets.open(t(editing ? "note_edit_title" : "note_new_title"), [
        h("div", { class: "agent-area" }, input),
        h("div", { class: "btns" }, actions),
      ]);
      setTimeout(() => input.focus(), 60);
    };

    const openEventSheet = () => {
      const input = h("input", {
        type: "text",
        placeholder: t("event_add_ph"),
        maxlength: 500,
        enterkeyhint: "done",
        autocomplete: "off",
      });
      let busy = false;
      const submit = async () => {
        const text = input.value.trim();
        if (busy || !text) {
          input.focus();
          return;
        }
        busy = true;
        const body = await run("calendar.add", { text });
        busy = false;
        if (body.ok) sheets.close(true);
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") submit();
      });
      sheets.open(t("event_new_title"), [
        h("div", { class: "field" }, input),
        h("p", { class: "muted", style: "margin-top:10px" }, t("event_add_hint")),
        h("div", { class: "btns" }, kit.button(t("add"), submit, "primary")),
      ]);
      setTimeout(() => input.focus(), 60);
    };

    const notesBlock = d.notes && d.notes.available
      ? h("section", { class: "card" },
        h("div", { class: "between" },
          h("h2", { style: "margin-bottom:0" }, t("notes")),
          kit.smallButton(t("new_note"), () => openNoteSheet(null), false)),
        d.notes.items.length
          ? h("div", { class: "plain-notes" }, d.notes.items.map((note) =>
            h("button", {
              type: "button",
              class: "note-row tap",
              onclick: () => {
                haptic();
                openNoteSheet(note);
              },
            }, h("span", { class: "pre" }, note.text))))
          : h("p", { class: "muted", style: "margin-top:8px" }, t("empty_notes")))
      : d.notes ? h("section", { class: "card" }, h("p", { class: "muted" }, t("notes_off"))) : null;

    const calendarBlock = d.calendar && d.calendar.available
      ? h("section", { class: "card" },
        h("div", { class: "between" },
          h("h2", { style: "margin-bottom:0" }, t("calendar")),
          kit.smallButton(t("add_event"), () => openEventSheet(), false)),
        d.calendar.events.length
          ? h("div", { style: "margin-top:8px" }, ["today", "tomorrow", "later"].map((group) => {
            const items = d.calendar.events.filter((item) => item.group === group);
            if (!items.length) return null;
            return [
              h("div", { class: "section", style: "padding-left:0" }, t(group)),
              h("div", { class: "card flush", style: "box-shadow:none;background:var(--soft);margin-bottom:8px" }, items.map((item) =>
                h("button", {
                  type: "button",
                  class: "row",
                  onclick: () => {
                    haptic();
                    sheets.open(item.title, [
                      h("p", { class: "muted" }, item.when),
                      h("div", { class: "btns" },
                        kit.button(t("close"), () => sheets.close()),
                        kit.button(t("remove"), async () => {
                          if (await confirm(t("sure_event"), t("remove"), item.title)) {
                            run("calendar.delete", { id: item.id }, { quiet: true });
                          }
                        }, "danger")),
                    ]);
                  },
                },
                  kit.tile("calendar", "blue"),
                  h("div", { class: "main" },
                    h("div", { class: "title" }, item.title),
                    h("div", { class: "sub" }, item.when))),
              )),
            ];
          }))
          : h("p", { class: "muted", style: "margin-top:8px" }, t("empty_calendar")))
      : d.calendar ? h("section", { class: "card" }, h("p", { class: "muted" }, t("calendar_off"))) : null;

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

    return [hero, alerts.length ? h("div", null, alerts) : null, quick, tasks, timeline, calendarBlock, notesBlock];
  };
}
