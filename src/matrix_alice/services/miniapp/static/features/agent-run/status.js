export const RUN_TERMINAL = new Set([
  "done", "completed", "succeeded", "failed", "error", "cancelled", "canceled",
  "interrupted", "timeout", "timed_out",
]);

export const CANCEL_PENDING = new Set([
  "cancel_requested", "cancellation_requested", "cancelling", "canceling",
]);

export const RUN_ACTIVE = new Set([
  "queued", "pending", "starting", "running", "in_progress", "started",
  ...CANCEL_PENDING,
]);

export function createRunStatus(t) {
  const RUN_STATUS = {
    queued: ["run_status_queued", "orange"],
    pending: ["run_status_pending", "orange"],
    starting: ["run_status_starting", "orange"],
    running: ["run_status_running", "blue"],
    in_progress: ["run_status_running", "blue"],
    started: ["run_status_running", "blue"],
    done: ["run_status_done", "green"],
    completed: ["run_status_done", "green"],
    succeeded: ["run_status_done", "green"],
    failed: ["run_status_failed", "red"],
    error: ["run_status_failed", "red"],
    cancelled: ["run_status_cancelled", "gray"],
    canceled: ["run_status_cancelled", "gray"],
    interrupted: ["run_status_interrupted", "red"],
    timeout: ["run_status_timeout", "red"],
    timed_out: ["run_status_timeout", "red"],
    cancel_requested: ["run_status_cancel_requested", "orange"],
    cancellation_requested: ["run_status_cancel_requested", "orange"],
    cancelling: ["run_status_cancel_requested", "orange"],
    canceling: ["run_status_cancel_requested", "orange"],
    unknown: ["run_status_unknown", "gray"],
  };

  const runStatusTitle = (status) => {
    const raw = typeof status === "string" ? status.trim() : "";
    const found = RUN_STATUS[raw.toLowerCase()];
    if (found) return { label: t(found[0]), tone: found[1] };
    if (raw) return { label: raw.length > 40 ? raw.slice(0, 39) + "…" : raw, tone: "gray" };
    return { label: t("run_status_unknown"), tone: "gray" };
  };

  return { runStatusTitle, normalizeRun };
}

export function normalizeRun(raw) {
  const text = (value) => (typeof value === "string" ? value : "");
  return {
    id: raw.id,
    status: text(raw.status),
    result: text(raw.result),
    error: text(raw.error),
    result_truncated: raw.result_truncated === true,
    error_truncated: raw.error_truncated === true,
    retryable: raw.retryable === true,
    can_cancel: raw.can_cancel === true,
    cancel_requested: raw.cancel_requested === true,
  };
}
