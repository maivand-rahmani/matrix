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
  const goalAutonomy = (value) => (value ? t("autonomy_" + value) : t("autonomy_default"));
  const priorityLabel = (value) => {
    const number = Number(value || 2);
    return t("goal_priority_" + (number >= 1 && number <= 3 ? number : 2));
  };
  const openEdit = (goal) => {
    const title = h("input", {
      type: "text",
      placeholder: t("add_goal_ph"),
      maxlength: 200,
      autocomplete: "off",
    });
    title.value = goal.title || "";
    const about = h("textarea", {
      rows: "3",
      maxlength: 2000,
      placeholder: t("goal_description_ph"),
    });
    about.value = goal.about || "";
    const criteria = h("textarea", {
      rows: "3",
      maxlength: 1600,
      placeholder: t("goal_criteria_ph"),
    });
    criteria.value = (goal.criteria || []).join("\n");
    const deadline = h("input", { type: "date" });
    deadline.value = goal.deadline || "";
    const priorities = [["1", t("goal_priority_1")], ["2", t("goal_priority_2")], ["3", t("goal_priority_3")]];
    const priority = kit.selectControl("goal-edit-priority", String(goal.priority || 2) || "2", priorities.map(([value, label]) => ({ value, label })), () => {});
    const autonomyChoices = [["", t("autonomy_default")], ["off", t("autonomy_off")], ["observe", t("autonomy_observe")], ["assist", t("autonomy_assist")], ["act", t("autonomy_act")]]
      .map(([value, label]) => ({ value, label }));
    const autonomy = kit.selectControl("goal-edit-autonomy", goal.autonomy || "", autonomyChoices, () => {});
    const field = (label, control) => h("div", { class: "agent-block" },
      h("div", { class: "agent-label" }, label),
      control);
    const save = async () => {
      const titleText = title.value.trim();
      if (!titleText) {
        title.focus();
        return;
      }
      const selectedPriority = Number(priority.querySelector("select").value);
      const selectedAutonomy = autonomy.querySelector("select").value;
      const args = {
        id: goal.id,
        title: titleText,
        description: about.value.trim(),
        criteria: criteria.value.split(/[\n;]+/).map((item) => item.trim()).filter(Boolean),
        priority: selectedPriority >= 1 && selectedPriority <= 3 ? selectedPriority : 2,
        autonomy: selectedAutonomy,
      };
      if (deadline.value.trim()) args.deadline = deadline.value.trim();
      const body = await run("goal.update", args);
      if (body.ok) sheets.close(true);
    };
    sheets.open(t("goal_edit_title"), [
      h("div", { class: "agent-form" },
        field(t("goal_title"), title),
        field(t("goal_description"), about),
        field(t("goal_criteria"), criteria),
        field(t("goal_deadline"), deadline),
        field(t("goal_priority"), priority),
        field(t("goal_autonomy"), autonomy)),
      h("div", { class: "btns" },
        kit.button(t("cancel"), () => sheets.close()),
        kit.button(t("save"), save, "primary")),
    ]);
  };

  return function renderGoals(d) {
    const g = d.goals;
    if (!g) return [];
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
        h("div", { class: "goal-meta" },
          goal.priority ? h("span", { class: "pill " + (Number(goal.priority) === 1 ? "orange" : "gray") }, priorityLabel(goal.priority)) : null,
          goal.autonomy ? h("span", { class: "pill blue" }, goalAutonomy(goal.autonomy)) : null,
          goal.deadline ? h("span", { class: "muted" }, t("deadline") + ": " + goal.deadline) : null),
        goal.about ? h("p", { class: "pre muted" }, goal.about) : null,
        goal.criteria && goal.criteria.length ? h("div", { style: "margin-top:8px" },
          h("div", { class: "agent-label" }, t("goal_criteria")),
          h("ul", { class: "plain-list" }, goal.criteria.map((item) => h("li", null, item)))) : null,
        goal.summary ? h("p", { class: "pre", style: "margin-top:8px" }, goal.summary) : null,
        goal.steps.length ? [
          h("div", { class: "section", style: "padding-left:0;margin-top:10px" }, t("steps")),
          goal.steps.map((s) => h("div", { class: "timeline" },
            h("time", { style: "width:18px" }, marks[s.status] || "○"),
            h("div", null, s.title))),
        ] : null,
        goal.journal && goal.journal.length ? h("div", { style: "margin-top:10px" },
          h("div", { class: "agent-label" }, t("goal_journal")),
          goal.journal.map((entry, index) => h("p", { class: "pre muted", key: index },
            (entry.kind ? entry.kind + ": " : "") + entry.text))) : null,
        h("div", { class: "btns" },
          kit.button(t("edit"), () => openEdit(goal)),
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
          h("div", { class: "goal-meta" },
            goal.priority ? h("span", { class: "pill gray" }, priorityLabel(goal.priority)) : null,
            goal.autonomy ? h("span", { class: "pill blue" }, goalAutonomy(goal.autonomy)) : null,
            goal.criteria && goal.criteria.length ? h("span", { class: "muted" }, t("goal_criteria_n", { n: goal.criteria.length })) : null),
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
