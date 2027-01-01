import { createTasksTab } from "./tasks-tab.js";
import { createRemindersTab } from "./reminders-tab.js";
import { createGoalsTab } from "./goals-tab.js";
import { createWorkTab } from "./work-tab.js";

export function createPlanPage({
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
  const tabs = {
    tasks: createTasksTab({ t, h, icon, haptic, run, addSheet, taskRow, kit }),
    reminders: createRemindersTab({ t, h, haptic, run, addSheet, confirm, sheets, kit }),
    goals: createGoalsTab({ t, h, icon, haptic, run, addSheet, confirm, sheets, kit }),
    work: createWorkTab({
      t, h, icon, haptic, run, confirm, sheets,
      openRunPanel, openTaskComposer, runStatusTitle, kit,
    }),
  };

  return function renderPlan(d) {
    const segments = [["tasks", t("tasks")], ["reminders", t("reminders")]];
    if (d.goals) segments.push(["goals", t("goals")]);
    segments.push(["work", t("work")]);
    if (!segments.some((s) => s[0] === state.segment)) state.segment = "tasks";
    // Only what waits for you carries a number; the lists show their own size.
    const counts = {
      goals: d.goals ? d.goals.approvals.length + d.goals.questions.length : 0,
      work: d.work.failed.length,
    };
    return [
      kit.head(t("tab_plan"), null, kit.refreshButton(() => load(state.screen))),
      kit.segmented(segments, state.segment, (value) => {
        state.segment = value;
        draw("fade");
      }, counts),
      ...tabs[state.segment](d),
    ];
  };
}
