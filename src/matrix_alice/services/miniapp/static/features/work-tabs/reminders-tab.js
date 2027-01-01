export function createRemindersTab({
  t,
  h,
  haptic,
  run,
  addSheet,
  confirm,
  sheets,
  kit,
}) {
  return function renderReminders(d) {
    if (!d.reminders.length) {
      return [h("section", { class: "card" },
        kit.empty("bell", "violet", t("empty_reminders"), t("empty_reminders_sub"),
          kit.button(t("add_reminder"), () => addSheet("reminder"), "primary")))];
    }
    const remove = async (item) => {
      if (await confirm(t("sure_reminder"), t("remove"), item.text)) {
        run("reminder.delete", { id: item.id }, { quiet: true });
      }
    };
    return ["today", "tomorrow", "later"].map((group) => {
      const items = d.reminders.filter((r) => r.group === group);
      if (!items.length) return null;
      return [
        h("div", { class: "section" }, t(group)),
        h("section", { class: "card flush" }, items.map((item) => kit.swipeRow(
          h("div", { class: "row" },
            kit.tile(item.agent ? "bolt" : "bell", item.agent ? "orange" : "violet"),
            h("button", {
              type: "button",
              class: "main",
              style: "text-align:left",
              onclick: () => {
                haptic();
                sheets.open(item.text, [
                  h("p", { class: "muted" }, item.when),
                  h("div", { class: "btns" },
                    kit.button(t("remove"), () => {
                      sheets.close(true);
                      remove(item);
                    }, "danger"),
                    kit.button(t("plus_hour"), () => {
                      sheets.close();
                      run("reminder.snooze", { id: item.id });
                    }, "primary")),
                ]);
              },
            },
              h("div", { class: "title" }, item.text),
              h("div", { class: "sub" }, item.when + (item.agent ? " · " + t("by_agent") : ""))),
            item.repeat ? null : kit.button(t("plus_hour"), () => run("reminder.snooze", { id: item.id }), "small")),
          () => remove(item))),
        ),
      ];
    });
  };
}
