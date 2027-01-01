export function createAddEntry({
  t,
  h,
  haptic,
  run,
  sheets,
  kit,
}) {
  return function addSheet(kind) {
    const spec = {
      task: ["add_task", "add_task_ph", "task.add", "add"],
      reminder: ["add_reminder", "add_reminder_ph", "reminder.add", "add"],
      goal: ["add_goal", "add_goal_ph", "goal.add", "add"],
      fact: ["add_fact", "add_fact_ph", "memory.add", "add_fact"],
      city: ["change_city", "city_ph", "weather.city", "save"],
    }[kind];
    const input = h("input", {
      type: "text",
      placeholder: t(spec[1]),
      maxlength: kind === "city" ? 60 : 500,
      enterkeyhint: "done",
      autocomplete: "off",
    });
    let choice = "", when = null;
    const picker = h("input", { type: "datetime-local", hidden: true });
    const chips = kind === "reminder" ? h("div", { class: "chips" }, ["in_hour", "tonight", "tomorrow9", "pick_time"].map((key) =>
      h("button", {
        type: "button",
        class: "chip tap",
        onclick: (e) => {
          haptic("pick");
          choice = choice === key ? "" : key;
          [...chips.children].forEach((c) => c.classList.toggle("on", c === e.currentTarget && !!choice));
          picker.hidden = choice !== "pick_time";
        },
      }, t(key)))) : null;
    const goalFields = kind === "goal" ? {
      description: h("textarea", { rows: "2", maxlength: 2000, placeholder: t("goal_description_ph") }),
      criteria: h("textarea", { rows: "2", maxlength: 1600, placeholder: t("goal_criteria_ph") }),
      priority: kit.selectControl("goal-add-priority", "2", [
        { value: "1", label: t("goal_priority_1") },
        { value: "2", label: t("goal_priority_2") },
        { value: "3", label: t("goal_priority_3") },
      ], () => {}),
      deadline: h("input", { type: "date" }),
    } : null;
    const goalNodes = goalFields ? [
      h("div", { class: "agent-block" }, h("div", { class: "agent-label" }, t("goal_description")), goalFields.description),
      h("div", { class: "agent-block" }, h("div", { class: "agent-label" }, t("goal_criteria")), goalFields.criteria),
      h("div", { class: "agent-block" }, h("div", { class: "agent-label" }, t("goal_priority")), goalFields.priority),
      h("div", { class: "agent-block" }, h("div", { class: "agent-label" }, t("goal_deadline")), goalFields.deadline),
    ] : [];
    const moment = () => {
      const date = new Date();
      if (choice === "in_hour") return Date.now() / 1000 + 3600;
      if (choice === "tonight") date.setHours(20, 0, 0, 0);
      else if (choice === "tomorrow9") {
        date.setDate(date.getDate() + 1);
        date.setHours(9, 0, 0, 0);
      } else if (choice === "pick_time" && picker.value) return new Date(picker.value).getTime() / 1000;
      else return null;
      return date.getTime() / 1000;
    };
    let busy = false;
    const submit = async () => {
      if (busy || !input.value.trim()) {
        input.focus();
        return;
      }
      busy = true;
      when = moment();
      const args = { text: input.value.trim() };
      if (when !== null) args.at = when;
      if (goalFields) {
        if (goalFields.description.value.trim()) args.description = goalFields.description.value.trim();
        if (goalFields.criteria.value.trim()) args.criteria = goalFields.criteria.value;
        const priority = Number(goalFields.priority.querySelector("select").value);
        if (priority >= 1 && priority <= 3) args.priority = priority;
        if (goalFields.deadline.value.trim()) args.deadline = goalFields.deadline.value.trim();
      }
      const body = await run(spec[2], args);
      busy = false;
      if (body.ok) sheets.close();
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") submit();
    });
    sheets.open(t(spec[0]), [
      h("div", { class: "field" }, input),
      ...goalNodes,
      chips,
      picker,
      kind === "reminder" ? h("p", { class: "muted", style: "margin-top:10px" }, t("time_hint")) : null,
      h("div", { class: "btns" }, kit.button(t(spec[3]), submit, "primary")),
    ]);
    setTimeout(() => input.focus(), 60);
  };
}
