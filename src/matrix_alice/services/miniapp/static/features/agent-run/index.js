import { createRunStatus } from "./status.js";
import { createRunPanel } from "./run-panel.js";
import { createConfirmDialog } from "./confirm.js";
import { createComposer } from "./composer.js";
import {
  parseModelKey,
  validPreview,
  normalizeOptions,
  emptyAgentDraft,
  AGENT_LIMIT,
} from "./model.js";

export {
  parseModelKey,
  validPreview,
  normalizeOptions,
  emptyAgentDraft,
  AGENT_LIMIT,
};

export function createAgentRun({
  t,
  h,
  icon,
  haptic,
  call,
  syncBody,
  fatalError,
  draw,
  toast,
  store,
  sheets,
  closeSheet,
  kit,
}) {
  const status = createRunStatus(t);
  const runPanel = createRunPanel({
    t,
    h,
    icon,
    haptic,
    call,
    syncBody,
    fatalError,
    sheets,
    kit,
    runStatusTitle: status.runStatusTitle,
  });

  let openTaskComposerRef = () => {};
  let openTaskConfirmRef = () => {};

  const confirm = createConfirmDialog({
    t,
    h,
    icon,
    haptic,
    call,
    syncBody,
    fatalError,
    draw,
    toast,
    store,
    sheets,
    closeSheet,
    kit,
    openTaskComposer: (...args) => openTaskComposerRef(...args),
    openRunPanel: runPanel,
  });
  openTaskConfirmRef = confirm;

  const composer = createComposer({
    t,
    h,
    icon,
    haptic,
    call,
    syncBody,
    fatalError,
    store,
    sheets,
    closeSheet,
    kit,
    openTaskConfirm: (...args) => openTaskConfirmRef(...args),
  });
  openTaskComposerRef = composer;

  return {
    openTaskComposer: composer,
    openTaskConfirm: confirm,
    openRunPanel: runPanel,
    runStatusTitle: status.runStatusTitle,
  };
}
