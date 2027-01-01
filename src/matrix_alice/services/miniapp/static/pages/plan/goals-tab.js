export function createGoalsTab({
  t,
  h,
  icon,
  haptic,
  run,
  addSheet,
  confirm,
  sheets,
  kit,
}) {
  return function renderGoals(d) {
    const g = d.goals;
    const approvals = g.approvals.map((a) => h("section", { class: "card" },
      h("div", { class: "muted" }, a.goal),
      h("b", null, a.title),
      h("p", { class: "pre muted", style: "margin-top:6px" }, a.what),
      a.destructive ? h("div", { class: "pill red", style: "margin-top:8px" }, t("destructive")) : null,
      h("div", { class: "btns", style: "margin-top:12px" },
        kit.button(t("deny"), () => run("step.no", { id: a.id })),
        kit.button(t("allow"), async () => {
          if (!a.destructive || await confirm(t("sure_step"), t("allow"), a.what)) {
            run("step.ok", { id: a.id });
          }
        }, "primary"))));
    const questions = g.questions.map((q) => {
      const input = h("input", { type: "text", placeholder: t("answer_ph"), maxlength: 1500, enterkeyhint: "send" });
      const send = () => {
        if (input.value.trim()) run("step.answer", { id: q.id, text: input.value.trim() });
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") send();
      });
      return h("section", { class: "card" },
        h("div", { class: "muted" }, q.goal),
        h("p", { class: "pre", style: "margin:4px 0 12px" }, q.question),
        h("div", { class: "field" },
          input,
          h("button", { type: "button", class: "send tap", "aria-label": t("send"), onclick: send }, icon("send"))),
        h("div", { style: "margin-top:10px" }, kit.button(t("skip"), () => run("step.skip", { id: q.id }), "small")));
    });
    const openGoal = (goal) => () => {
      haptic();
      const marks = { done: "✓", running: "●", waiting: "…", approval: "?", failed: "✕", skipped: "−", pending: "○" };
      sheets.open(goal.title, [
        goal.about ? h("p", { class: "pre muted" }, goal.about) : null,
        goal.deadline ? h("p", { class: "muted" }, t("deadline") + ": " + goal.deadline) : null,
        goal.summary ? h("p", { class: "pre", style: "margin-top:8px" }, goal.summary) : null,
        goal.steps.length ? [
          h("div", { class: "section", style: "padding-left:0;margin-top:10px" }, t("steps")),
          goal.steps.map((s) => h("div", { class: "timeline" },
            h("time", { style: "width:18px" }, marks[s.status] || "○"),
            h("div", null, s.title))),
        ] : null,
        h("div", { class: "btns" },
          goal.status === "paused"
            ? kit.button(t("resume"), () => { sheets.close(); run("goal.resume", { id: goal.id }); })
            : kit.button(t("pause"), () => { sheets.close(); run("goal.pause", { id: goal.id }); }),
          kit.button(t("finish"), () => { sheets.close(); run("goal.done", { id: goal.id }); }, "primary")),
        h("div", { style: "margin-top:8px" },
          kit.button(t("drop_goal"), async () => {
            sheets.close(true);
            if (await confirm(t("sure_goal"), t("drop_goal"), goal.title)) {
              run("goal.cancel", { id: goal.id });
            }
          }, "danger wide")),
      ]);
    };
    return [
      approvals.length ? [h("div", { class: "section" }, t("approvals")), approvals] : null,
      questions.length ? [h("div", { class: "section" }, t("questions")), questions] : null,
      g.items.length
        ? g.items.map((goal) => h("button", {
          type: "button",
          class: "card block tap",
          onclick: openGoal(goal),
        },
          h("div", { class: "between" },
            h("b", { style: "overflow-wrap:anywhere" }, goal.title),
            h("span", { class: "pill " + (goal.status === "paused" ? "orange" : "green") },
              t(goal.status === "paused" ? "paused" : "active"))),
          h("div", { class: "bar" }, h("i", { style: "width:" + (goal.total ? Math.round((goal.done / goal.total) * 100) : 0) + "%" })),
          h("div", { class: "between muted", style: "margin-top:8px" },
            h("span", null, t("steps") + " " + goal.done + "/" + goal.total),
            h("span", null, goal.deadline))))
        : h("section", { class: "card" },
          kit.empty("target", "orange", t("empty_goals"), t("empty_goals_sub"),
            kit.button(t("add_goal"), () => addSheet("goal"), "primary"))),
    ];
  };
}
