import { createTasksTab } from "./tasks-tab.js";
import { createRemindersTab } from "./reminders-tab.js";
import { createGoalsTab } from "./goals-tab.js";
import { createWorkTab } from "./work-tab.js";

export function createWorkTabs({
  t,
  h,
  icon,
  haptic,
  run,
  addSheet,
  taskRow,
  confirm,
  sheets,
  openRunPanel,
  openTaskComposer,
  runStatusTitle,
  kit,
}) {
  return {
    tasks: createTasksTab({ t, h, icon, haptic, run, addSheet, taskRow, kit }),
    reminders: createRemindersTab({ t, h, haptic, run, addSheet, confirm, sheets, kit }),
    goals: createGoalsTab({ t, h, icon, haptic, run, addSheet, confirm, sheets, kit }),
    work: createWorkTab({
      t, h, icon, haptic, run, confirm, sheets,
      openRunPanel, openTaskComposer, runStatusTitle, kit,
    }),
  };
}
