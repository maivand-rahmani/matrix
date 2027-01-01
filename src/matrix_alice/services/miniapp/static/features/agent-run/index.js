import { createRunStatus } from "./status.js";
import { createRunPanel } from "./run-panel.js";
import { createConfirmDialog } from "./confirm.js";
import { createComposer } from "./composer.js";
import {
  parseModelKey,
  validPreview,
  normalizeOptions,
  normalizeBrowse,
  emptyAgentDraft,
  AGENT_LIMIT,
} from "./model.js";

export {
  parseModelKey,
  validPreview,
  normalizeOptions,
  normalizeBrowse,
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
  let openTaskComposerRef = () => {};
  let openTaskConfirmRef = () => {};

  const runPanel = createRunPanel({
    t,
    h,
    icon,
    haptic,
    call,
    syncBody,
    fatalError,
    store,
    sheets,
    kit,
    runStatusTitle: status.runStatusTitle,
    openTaskConfirm: (...args) => openTaskConfirmRef(...args),
  });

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
