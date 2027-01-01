import { errorCode, confirmationFailure, emptyAgentDraft } from "./model.js";

export function createConfirmDialog({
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
  openTaskComposer,
  openRunPanel,
}) {
  const agentIdentity = (canonical, friendly) => {
    const name = typeof friendly === "string" && friendly && friendly !== canonical ? friendly : "";
    return h("span", { class: "agent-ident" },
      name ? h("span", { class: "agent-name" }, name) : null,
      h("code", { class: "agent-id" }, canonical));
  };

  return function openTaskConfirm(preview, options) {
    const token = preview.token;
    const taskText = preview.task;
    const effortValue = preview.effort || "";
    const agentValue = preview.agent || "";
    const modelBase = preview.model || "";
    const reason = preview.reason;
    const workingDir = preview.working_dir;
    const targetValue = preview.target || "server";
    const targetName = preview.target_name || (targetValue.startsWith("node:") ? targetValue.slice(5) : t("agent_target_server"));
    const targetLabel = targetValue === "server" ? t("agent_target_server") : targetName;
    const auto = t("agent_effective_auto");
    const agents = options && Array.isArray(options.agents) ? options.agents : [];
    const models = options && Array.isArray(options.models) ? options.models : [];
    const low = (value) => value.toLowerCase();
    const agentChoice = agentValue ? (agents.find((item) => item.id === agentValue) || agents.find((item) => low(item.id) === low(agentValue))) : null;
    const modelChoice = modelBase ? (models.find((item) => item.key === modelBase) || models.find((item) => low(item.key) === low(modelBase))) : null;
    const showReason = reason.trim().length > 0;
    let busy = false, mode = "ready";

    const errorBox = h("div", { class: "callout agent-error", role: "alert", hidden: true });
    const primary = h("button", { type: "button", class: "btn primary tap", onclick: () => { haptic(); primaryAction(); } });
    const secondary = h("button", { type: "button", class: "btn tap", onclick: () => { haptic(); secondaryAction(); } });
    const actions = h("div", { class: "btns agent-actions" }, secondary, primary);
    const fact = (label, value, cls) => h("div", { class: "agent-fact" },
      h("dt", null, label),
      h("dd", { class: cls || "" }, value));
    const content = h("div", { class: "agent-form" },
      h("div", { class: "callout warn" }, icon("alert"), h("p", null, t("agent_warning_access"))),
      showReason ? h("div", { class: "callout bad agent-risk" }, icon("alert"),
        h("div", null, h("b", null, t("agent_risk")), h("p", { class: "pre" }, reason))) : null,
      h("div", null,
        h("div", { class: "agent-label" }, t("agent_task_label")),
        h("div", { class: "agent-text" }, taskText)),
      h("dl", { class: "agent-facts" },
        fact(t("agent_target"), targetLabel),
        fact(t("agent_working_dir"), h("code", { class: "agent-id" }, workingDir)),
        fact(t("agent_agent"), agentValue ? agentIdentity(agentValue, agentChoice && agentChoice.name) : auto, agentValue ? "" : "auto"),
        fact(t("agent_model"), modelBase ? agentIdentity(modelBase, modelChoice && modelChoice.name) : auto, modelBase ? "" : "auto"),
        fact(t("agent_effort"), effortValue ? h("code", { class: "agent-id" }, effortValue) : t("agent_model_default"), effortValue ? "" : "auto")),
      errorBox, actions);

    function setError(text, tone) {
      if (!text) {
        errorBox.hidden = true;
        errorBox.replaceChildren();
        return;
      }
      errorBox.className = "callout " + (tone || "bad") + " agent-error";
      errorBox.replaceChildren(icon("alert"), h("p", { class: "pre" }, text));
      errorBox.hidden = false;
    }

    function syncButtons() {
      if (busy) {
        primary.disabled = true;
        secondary.disabled = true;
        primary.setAttribute("aria-busy", "true");
        primary.replaceChildren(kit.spinner(), t("agent_confirming"));
        return;
      }
      primary.removeAttribute("aria-busy");
      primary.disabled = false;
      secondary.disabled = false;
      secondary.hidden = false;
      let main = t("agent_start"), side = t("agent_edit");
      if (mode === "uncertain") {
        main = t("agent_confirm_retry");
        side = t("close");
      } else if (mode === "edit") {
        main = t("agent_edit");
        side = t("close");
      } else if (mode === "closed") {
        main = t("close");
        secondary.hidden = true;
      }
      primary.replaceChildren(main);
      secondary.replaceChildren(side);
    }

    function editTask() {
      if (busy) return;
      closeSheet(true);
      openTaskComposer();
    }

    async function submitConfirm() {
      if (busy) return;
      if (!token) {
        mode = "edit";
        setError(t("agent_preview_expired"), "bad");
        syncButtons();
        focusPrimary();
        return;
      }
      busy = true;
      setError("");
      syncButtons();
      let body;
      try {
        body = await call(store.screen, "run.confirm", { token });
      } catch (error) {
        busy = false;
        if (fatalError(error)) return;
        mode = "uncertain";
        setError(t("agent_uncertain"), "warn");
        syncButtons();
        focusPrimary();
        return;
      }
      busy = false;
      syncBody(body, false);
      if (body && body.ok === true && typeof body.run_id === "number" && Number.isInteger(body.run_id) && body.run_id > 0) {
        store.agentDraft = emptyAgentDraft();
        closeSheet(true);
        if (store.screen === "plan" || store.screen === "work") draw("");
        haptic("ok");
        const runId = body.run_id;
        toast(t("agent_started"), () => openRunPanel({ id: runId, title: "" }), t("run_view"));
        return;
      }
      if (body && body.ok === false) {
        const failure = confirmationFailure(errorCode(body), t);
        mode = failure.mode;
        setError(failure.text, failure.mode === "uncertain" ? "warn" : "bad");
        syncButtons();
        focusPrimary();
        return;
      }
      mode = "uncertain";
      setError(t("agent_uncertain"), "warn");
      syncButtons();
      focusPrimary();
    }

    function focusPrimary() {
      if (primary && typeof primary.focus === "function") {
        try {
          primary.focus({ preventScroll: true });
        } catch (_) {
          primary.focus();
        }
      }
    }

    function primaryAction() {
      if (busy) return;
      if (mode === "ready" || mode === "uncertain") submitConfirm();
      else if (mode === "edit") editTask();
      else if (mode === "closed") closeSheet(true);
    }

    function secondaryAction() {
      if (busy) return;
      if (mode === "ready") editTask();
      else if (mode === "uncertain" || mode === "edit") closeSheet(true);
    }

    syncButtons();
    sheets.open(t("agent_confirm_title"), content, null, () => !busy);
  };
}
