import { focusEl } from "../../shared/ui/dom.js";
import { errorCode, validPreview, retryErrorText } from "./model.js";
import {
  RUN_TERMINAL,
  CANCEL_PENDING,
  RUN_ACTIVE,
  normalizeRun,
} from "./status.js";

export function createRunPanel({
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
  runStatusTitle,
  openTaskConfirm,
}) {
  return function openRunPanel(item) {
    if (!item || item.id === undefined || item.id === null) return;
    let alive = true, mode = "loading", current = null, errorKey = "", legacyText = "", ticket = 0;
    let cancelBusy = false, localRequested = false, cancelNotice = "", cancelRetry = false;
    let retryBusy = false, retryNotice = "";
    const detailTitle = typeof item.title === "string" ? item.title : "";
    const screen = () => (store && store.screen) || "work";
    const content = h("div", { class: "agent-form run-panel" });
    sheets.open(t("run_status_title"), content, () => {
      alive = false;
      ticket++;
    });

    const fill = (kids) => content.replaceChildren(...kids.filter(Boolean));
    const runStatusKey = () => String((current && current.status) || "").toLowerCase();
    const isTerminal = () => !!(current && RUN_TERMINAL.has(runStatusKey()));
    const statusCancelling = () => !!(current && CANCEL_PENDING.has(runStatusKey()));
    const statusUnknown = () => !!(current && (runStatusKey() === "unknown" || runStatusKey() === ""));
    const requested = () => !!(current && (current.cancel_requested || localRequested || statusCancelling()) && !isTerminal());
    const canCancel = () => !!(current && current.can_cancel === true && !localRequested && !current.cancel_requested && !statusCancelling() && !isTerminal());
    const focusNotice = () => {
      const target = content.querySelector(".run-notice");
      if (target) focusEl(target);
    };

    function render() {
      if (mode === "loading") {
        fill([kit.loading(t("run_checking"))]);
        return;
      }
      if (mode === "legacyLoading") {
        fill([kit.loading(t("run_legacy_loading"))]);
        return;
      }
      if (mode === "legacy") {
        fill([
          detailTitle ? h("p", { class: "run-title pre" }, detailTitle) : null,
          h("div", null,
            h("div", { class: "agent-label" }, t("result")),
            legacyText ? h("div", { class: "code" }, legacyText) : h("p", { class: "muted" }, t("run_no_result_saved"))),
        ]);
        return;
      }
      if (mode === "error" || mode === "legacyError") {
        const message = mode === "error" ? t(errorKey || "run_unavailable") : t("run_legacy_failed");
        fill([
          detailTitle ? h("p", { class: "run-title pre" }, detailTitle) : null,
          h("div", { class: "callout bad", role: "alert", tabindex: "-1" }, icon("alert"), h("p", null, message)),
          h("div", { class: "btns" },
            kit.smallButton(t("agent_retry"), mode === "error" ? fetchRun : loadLegacy, true),
            kit.smallButton(mode === "error" ? t("run_show_result") : t("run_back_status"), mode === "error" ? loadLegacy : fetchRun, false)),
        ]);
        return;
      }
      if (!current) return;
      const info = runStatusTitle(current.status);
      const kids = [
        h("div", { class: "run-head" },
          h("span", { class: "pill " + info.tone }, info.label),
          h("button", {
            type: "button",
            class: "run-refresh tap",
            "aria-label": t("run_refresh"),
            disabled: cancelBusy || retryBusy,
            onclick: () => {
              if (cancelBusy || retryBusy) return;
              haptic();
              cancelNotice = "";
              cancelRetry = false;
              retryNotice = "";
              fetchRun();
            },
          }, icon("refresh"))),
        detailTitle ? h("p", { class: "run-title pre" }, detailTitle) : null,
      ];
      const requestedNow = requested();
      const unknownNow = statusUnknown();
      if (requestedNow) {
        kids.push(h("div", { class: "callout warn run-notice", role: "status", tabindex: "-1" },
          icon("alert"), h("p", null, t("run_cancel_requested"))));
      }
      if (cancelNotice) {
        kids.push(h("div", {
          class: "callout " + (cancelNotice === "run_cancel_failed" ? "bad" : "warn") + " run-notice",
          role: cancelNotice === "run_cancel_failed" ? "alert" : "status",
          tabindex: "-1",
        }, icon("alert"), h("p", null, t(cancelNotice))));
      }
      if (unknownNow) {
        kids.push(h("div", { class: "callout warn run-notice", role: "status", tabindex: "-1" },
          icon("alert"), h("p", null, t("run_state_unknown"))));
      }
      if (current.error) {
        kids.push(h("div", null,
          h("div", { class: "agent-label" }, t("run_error")),
          h("div", { class: "agent-text run-error" }, current.error)));
      }
      if (current.error_truncated) {
        kids.push(h("div", { class: "callout warn run-notice", role: "status", tabindex: "-1" },
          icon("alert"), h("p", null, t("run_error_truncated"))));
      }
      if (current.result) {
        kids.push(h("div", null,
          h("div", { class: "agent-label" }, t("result")),
          h("div", { class: "code" }, current.result)));
      }
      if (current.result_truncated) {
        kids.push(h("div", { class: "callout warn run-notice", role: "status", tabindex: "-1" },
          icon("alert"), h("p", null, t("run_result_truncated"))));
      }
      if (!current.error && !current.result && !requestedNow && !unknownNow && !cancelNotice) {
        const active = RUN_ACTIVE.has(runStatusKey());
        kids.push(h("p", { class: "muted" }, t(active ? "run_still_running" : "run_no_result")));
      }
      if (retryNotice) {
        kids.push(h("div", { class: "callout bad run-notice", role: "alert", tabindex: "-1" },
          icon("alert"), h("p", null, retryNotice)));
      }
      if (canCancel()) {
        const label = cancelBusy ? t("run_cancelling") : cancelRetry ? t("run_cancel_retry") : t("run_cancel");
        kids.push(h("button", {
          type: "button",
          class: "btn danger wide tap run-cancel",
          disabled: cancelBusy || retryBusy,
          "aria-busy": cancelBusy ? "true" : "false",
          onclick: () => {
            if (cancelBusy || retryBusy) return;
            haptic("medium");
            requestCancel();
          },
        }, cancelBusy ? kit.spinner() : null, label));
      }
      if (isTerminal() && current.retryable) {
        const label = retryBusy ? t("run_retrying") : t("run_retry");
        kids.push(h("button", {
          type: "button",
          class: "btn primary wide tap run-retry",
          disabled: retryBusy || cancelBusy,
          "aria-busy": retryBusy ? "true" : "false",
          onclick: () => {
            if (retryBusy || cancelBusy) return;
            haptic("medium");
            retryRun();
          },
        }, retryBusy ? kit.spinner() : null, label));
      }
      fill(kids);
    }

    async function fetchRun() {
      if (!alive) return;
      const mine = ++ticket;
      mode = "loading";
      fill([kit.loading(t("run_checking"))]);
      let body;
      try {
        body = await call(screen(), "run.get", { id: item.id });
      } catch (error) {
        if (!alive || mine !== ticket) return;
        if (fatalError(error)) return;
        mode = "error";
        errorKey = error.message === "net" ? "agent_err_net" : "run_unavailable";
        render();
        return;
      }
      if (!alive || mine !== ticket) return;
      syncBody(body, true);
      if (body && body.ok === true && typeof body.id === "number" && Number.isInteger(body.id) && body.id > 0 && typeof body.status === "string") {
        current = normalizeRun(body);
        if (isTerminal()) {
          localRequested = false;
          cancelRetry = false;
          cancelNotice = "";
        }
        mode = "run";
        render();
        return;
      }
      mode = "error";
      errorKey = body && body.ok === false && errorCode(body) === "not_found" ? "run_not_found" : "run_unavailable";
      render();
    }

    async function retryRun() {
      if (!alive || retryBusy || !current || !isTerminal() || !current.retryable) return;
      retryBusy = true;
      retryNotice = "";
      render();
      let body;
      try {
        body = await call(screen(), "run.retry", { id: item.id });
      } catch (error) {
        if (!alive) return;
        retryBusy = false;
        if (fatalError(error)) return;
        retryNotice = error.message === "net" ? t("agent_err_net") : t("run_retry_failed");
        render();
        focusNotice();
        return;
      }
      if (!alive) return;
      retryBusy = false;
      syncBody(body, true);
      if (body && body.ok === true) {
        const preview = validPreview(body);
        if (preview) {
          sheets.close(true);
          openTaskConfirm(preview, null);
          return;
        }
        retryNotice = t("agent_no_preview");
      } else if (body && body.ok === false) {
        retryNotice = retryErrorText(errorCode(body), t);
      } else {
        retryNotice = t("run_retry_failed");
      }
      render();
      focusNotice();
    }

    async function requestCancel() {
      if (!current || cancelBusy || !canCancel()) return;
      cancelBusy = true;
      cancelNotice = "";
      cancelRetry = false;
      retryNotice = "";
      render();
      let body;
      try {
        body = await call(screen(), "run.cancel", { id: item.id });
      } catch (error) {
        if (!alive) return;
        cancelBusy = false;
        if (fatalError(error)) return;
        cancelNotice = "run_cancel_failed";
        cancelRetry = true;
        render();
        focusNotice();
        return;
      }
      if (!alive) return;
      cancelBusy = false;
      syncBody(body, true);
      if (body && body.ok === true) {
        const outcome = typeof body.outcome === "string" ? body.outcome : "";
        if (outcome === "requested") {
          localRequested = true;
          cancelNotice = "";
          cancelRetry = false;
        } else if (outcome === "not_found") {
          cancelNotice = "run_not_found";
          cancelRetry = false;
          if (current) current.can_cancel = false;
        } else if (outcome === "not_running") {
          cancelNotice = "run_not_running";
          cancelRetry = false;
          if (current) current.can_cancel = false;
        } else {
          cancelNotice = "run_cancel_failed";
          cancelRetry = true;
        }
      } else {
        cancelNotice = "run_cancel_failed";
        cancelRetry = true;
      }
      render();
      focusNotice();
    }

    async function loadLegacy() {
      if (!alive) return;
      const mine = ++ticket;
      mode = "legacyLoading";
      render();
      let body;
      try {
        body = await call(screen(), "job.show", { id: item.id });
      } catch (error) {
        if (!alive || mine !== ticket) return;
        if (fatalError(error)) return;
        mode = "legacyError";
        render();
        return;
      }
      if (!alive || mine !== ticket) return;
      syncBody(body, false);
      if (body && body.ok === true) {
        legacyText = typeof body.result === "string" ? body.result : "";
        mode = "legacy";
        render();
        return;
      }
      mode = "legacyError";
      render();
    }

    fetchRun();
  };
}
