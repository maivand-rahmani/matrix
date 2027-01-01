import { createWorkTabs } from "../../features/work-tabs/index.js";

export function createWorkPage({
  t,
  h,
  icon,
  haptic,
  state,
  run,
  load,
  draw,
  addSheet,
  taskRow,
  confirm,
  sheets,
  openRunPanel,
  openTaskComposer,
  runStatusTitle,
  kit,
}) {
  const tabs = createWorkTabs({
    t, h, icon, haptic, run, addSheet, taskRow, confirm, sheets,
    openRunPanel, openTaskComposer, runStatusTitle, kit,
  });

  return function renderWork(d) {
    const segments = [["work", t("work")], ["tasks", t("tasks")], ["reminders", t("reminders")]];
    if (d.goals) segments.push(["goals", t("goals")]);
    if (!segments.some((s) => s[0] === state.segment)) state.segment = "work";
    const work = d.work || {};
    const counts = {
      goals: d.goals ? d.goals.approvals.length + d.goals.questions.length : 0,
      work: Array.isArray(work.failed) ? work.failed.length : 0,
    };
    return [
      kit.head(t("tab_work"), d.working_dir || null, kit.refreshButton(() => load(state.screen))),
      kit.segmented(segments, state.segment, (value) => {
        state.segment = value;
        draw("fade");
      }, counts),
      ...tabs[state.segment](d),
    ];
  };
}
