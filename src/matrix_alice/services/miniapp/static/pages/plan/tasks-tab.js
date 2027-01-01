export function createTasksTab({ t, h, icon, haptic, run, addSheet, taskRow, kit }) {
  return function renderTasks(d) {
    return [
      d.tasks.length
        ? h("section", { class: "card flush" }, d.tasks.map(taskRow))
        : h("section", { class: "card" }, kit.empty("check", "green", t("empty_tasks"), t("empty_tasks_sub"),
          kit.button(t("add_task"), () => addSheet("task"), "primary"))),
      d.done.length ? [
        h("div", { class: "section" }, t("done_today")),
        h("section", { class: "card flush" }, d.done.map((task) =>
          h("button", {
            type: "button",
            class: "row on",
            onclick: () => {
              haptic();
              run("task.reopen", { id: task.id }, { quiet: true });
            },
          },
            h("span", { class: "check on" }, icon("check")),
            h("div", { class: "main" }, h("div", { class: "title" }, task.text))))),
      ] : null,
    ];
  };
}
