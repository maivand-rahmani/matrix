export function createServerPage({
  t,
  h,
  haptic,
  state,
  load,
  run,
  kit,
}) {
  return function renderServer(d) {
    const bad = d.problems.length > 0;
    const color = (value, limit) => (value >= limit ? "var(--danger)" : value >= limit - 15 ? "var(--orange)" : "var(--green)");
    const gauge = (label, value, limit) => value === null ? null : h("div", { class: "card" },
      kit.ring(value, value + "%", color(value, limit), 96),
      h("div", { class: "muted" }, label));
    const fact = (label, value) => value === null || value === undefined ? null : h("div", { class: "card" },
      h("h2", null, label),
      h("div", { class: "stat" }, value));
    const w = d.watch;
    return [
      kit.head(t("server"), null, kit.refreshButton(() => load(state.screen))),
      h("div", { class: "hero " + (bad ? "sk-bad" : d.known ? "sk-ok" : "sk-cloud") },
        h("div", { class: "title" }, !d.known ? t("no_data") : bad ? t("bad_title") : t("ok_title")),
        bad ? h("div", { class: "small", style: "margin-top:4px" }, d.problems.map((p) => t("p_" + p)).join(", ")) : null,
        d.uptime ? h("div", { class: "small", style: "margin-top:4px" }, t("up", { t: d.uptime })) : null),
      h("div", { class: "gauges" }, gauge(t("disk"), d.disk, 85), gauge(t("ram"), d.memory, 90)),
      h("div", { class: "grid2" },
        fact(t("load"), d.load === null || d.load === undefined ? null : Number(d.load).toFixed(2)),
        fact(t("units"), d.failed_units),
        fact(t("cert"), d.cert === null || d.cert === undefined ? null : d.cert + " " + t("days"))),
      h("section", { class: "card" },
        h("div", { class: "between" },
          h("div", null,
            h("b", null, t("watch")),
            h("div", { class: "muted" }, !w.available ? t("watch_off") : (w.paused ? t("watch_paused") : t("watch_on")) + (w.last ? " · " + t("watch_last", { t: w.last }) : ""))),
          w.available ? h("button", {
            type: "button",
            class: "switch" + (w.paused ? "" : " on"),
            role: "switch",
            "aria-checked": w.paused ? "false" : "true",
            "aria-label": t("watch"),
            onclick: (e) => {
              haptic("medium");
              e.currentTarget.classList.toggle("on");
              run(w.paused ? "watch.resume" : "watch.pause", {}, { quiet: true });
            },
          }) : null),
        w.problems && w.problems.length ? w.problems.map((text) => h("div", { class: "pill red", style: "margin-top:8px;white-space:normal" }, text)) : null,
        w.available ? h("div", { style: "margin-top:12px" }, kit.button(t("watch_now"), () => run("watch.now"), "wide")) : null),
    ];
  };
}
