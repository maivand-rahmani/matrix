export function createTaskActions({
  t,
  h,
  icon,
  haptic,
  run,
  toast,
  sheets,
  kit,
  confirm,
}) {
  async function finishTask(task, row) {
    if (row.classList.contains("on")) return;
    row.classList.add("on");
    haptic("medium");
    await new Promise((r) => setTimeout(r, 380));
    await kit.collapse(row.closest(".swipe") || row);
    const body = await run("task.done", { id: task.id }, { quiet: true });
    if (body.ok) toast(t("done"), () => run("task.reopen", { id: task.id }, { quiet: true }), t("undo"));
  }

  async function dropTask(task) {
    if (await confirm(t("sure_task"), t("remove"), task.text)) run("task.delete", { id: task.id }, { quiet: true });
  }

  function taskRow(task) {
    const row = h("div", { class: "row" },
      h("button", {
        type: "button",
        class: "check",
        "aria-label": t("mark_done"),
        onclick: (e) => {
          e.stopPropagation();
          finishTask(task, row);
        },
      }, icon("check")),
      h("button", {
        type: "button",
        class: "main",
        style: "text-align:left",
        onclick: () => {
          haptic();
          sheets.open(task.text, h("div", { class: "btns" },
            kit.button(t("remove"), () => {
              sheets.close(true);
              dropTask(task);
            }, "danger"),
            kit.button(t("mark_done"), () => {
              sheets.close();
              finishTask(task, row);
            }, "primary")));
        },
      }, h("div", { class: "title" }, task.text)));
    return kit.swipeRow(row, () => dropTask(task));
  }

  return {
    taskRow,
    finishTask,
    dropTask,
  };
}
