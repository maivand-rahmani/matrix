export function createWorkTab({
  t,
  h,
  icon,
  haptic,
  run,
  confirm,
  sheets,
  openRunPanel,
  openTaskComposer,
  runStatusTitle,
  kit,
}) {
  return function renderWork(d) {
    const w = d.work || { sessions: [], running: [], failed: [], unresolved: [], done: [] };
    const workingDir = typeof d.working_dir === "string" ? d.working_dir : "";
    const unresolved = (Array.isArray(w.unresolved) ? w.unresolved : []).filter((item) =>
      item && typeof item === "object" && item.id !== undefined && item.id !== null &&
      ["cancel_requested", "unknown"].includes(String(item.status || "").toLowerCase()));
    const launch = h("section", { class: "card agent-launch" },
      h("div", { class: "agent-launch-copy" },
        kit.tile("bolt", "blue"),
        h("div", null,
          h("b", null, t("agent_card_title")),
          h("p", { class: "muted" }, t("agent_card_sub")))),
      workingDir ? h("div", { class: "work-dir" },
        h("div", { class: "agent-label" }, t("agent_working_dir")),
        h("code", { class: "agent-path" }, workingDir)) : null,
      kit.button(t("new_agent_task"), openTaskComposer, "primary wide"));
    if (!w.sessions.length && !w.running.length && !unresolved.length && !w.failed.length && !w.done.length) {
      return [
        launch,
        h("section", { class: "card" }, kit.empty("bolt", "blue", t("empty_work"), t("empty_work_sub"))),
      ];
    }
    const busy = (items) => h("section", { class: "card flush" }, items.map((item) => h("div", { class: "row" },
      h("span", { class: "pulse", "aria-hidden": "true" }),
      h("div", { class: "main" }, h("div", { class: "title" }, item.title || "…")))));
    const running = (items) => h("section", { class: "card flush" }, items.map((item) =>
      h("button", {
        type: "button",
        class: "row run-row",
        "aria-haspopup": "dialog",
        "aria-label": t("run_open_aria", { title: item.title || t("run_status_title") }),
        onclick: () => {
          haptic();
          openRunPanel(item);
        },
      },
        h("span", { class: "pulse", "aria-hidden": "true" }),
        h("div", { class: "main" }, h("div", { class: "title" }, item.title || "…")),
        h("span", { class: "chev" }, icon("chevron")))));
    const unresolvedList = (items) => h("section", {
      class: "card flush unresolved-list",
      "aria-label": t("needs_attention"),
    }, items.map((item) => {
      const info = runStatusTitle(item.status);
      const mark = String(item.status || "").toLowerCase() === "cancel_requested" ? "alert" : "question";
      return h("button", {
        type: "button",
        class: "row run-row unresolved-row",
        "aria-haspopup": "dialog",
        "aria-label": t("run_open_aria", { title: item.title || t("needs_attention") }),
        onclick: () => {
          haptic();
          openRunPanel(item);
        },
      },
        h("span", { class: "unresolved-mark " + info.tone, "aria-hidden": "true" }, icon(mark)),
        h("div", { class: "main" },
          h("div", { class: "title" }, item.title || "…"),
          h("div", { class: "sub unresolved-status " + info.tone }, info.label)),
        h("span", { class: "chev" }, icon("chevron")));
    }));
    const result = async (item) => {
      haptic();
      const body = await run("job.show", { id: item.id }, { quiet: true });
      if (body.ok) sheets.open(t("result"), h("div", { class: "code" }, body.result));
    };
    const statusLine = (item) => {
      const label = item && item.status ? runStatusTitle(item.status).label : "";
      return label && label !== t("run_status_done") ? label : "";
    };
    return [
      launch,
      w.sessions.length ? [
        h("div", { class: "section" }, t("sessions")),
        busy(w.sessions),
        h("div", { style: "margin-bottom:12px" },
          kit.button(t("stop_all"), async () => {
            if (await confirm(t("sure_stop"), t("stop_all"))) run("sessions.stop");
          }, "danger wide")),
      ] : null,
      w.running.length ? [h("div", { class: "section" }, t("running")), running(w.running)] : null,
      unresolved.length ? [h("div", { class: "section" }, t("needs_attention")), unresolvedList(unresolved)] : null,
      w.failed.length ? [
        h("div", { class: "section" }, t("failed")),
        w.failed.map((job) => h("section", { class: "card" },
          h("div", { style: "display:flex;gap:12px;align-items:center" },
            kit.tile("alert", "red"),
            h("div", { style: "min-width:0;overflow-wrap:anywhere" },
              job.title,
              statusLine(job) ? h("div", { class: "muted" }, statusLine(job)) : null)),
          h("div", { class: "btns", style: "margin-top:12px" },
            kit.button(t("dismiss"), async () => {
              if (await confirm(t("sure_dismiss"), t("dismiss"), job.title)) run("job.drop", { id: job.id });
            }, "small"),
            kit.button(t("result"), () => result(job), "small"),
            kit.button(t("retry"), () => run("job.retry", { id: job.id }), "small primary")))),
      ] : null,
      w.done.length ? [
        h("div", { class: "section" }, t("finished")),
        h("section", { class: "card flush" }, w.done.map((job) =>
          h("button", { type: "button", class: "row", onclick: () => result(job) },
            kit.tile(job.ok ? "check" : "stop", job.ok ? "green" : "gray"),
            h("div", { class: "main" },
              h("div", { class: "title" }, job.title),
              statusLine(job) ? h("div", { class: "sub" }, statusLine(job)) : null),
            h("span", { class: "chev" }, icon("chevron"))))),
      ] : null,
    ];
  };
}
