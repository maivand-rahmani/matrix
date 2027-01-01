import { focusEl } from "../../shared/ui/dom.js";
import {
  AGENT_LIMIT,
  normalizeOptions,
  validPreview,
  errorCode,
  prepareErrorText,
} from "./model.js";

const formOption = (value, label) => ({ value, label });

export function createComposer({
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
  openTaskConfirm,
}) {
  let agentSeq = 0;

  return function openTaskComposer() {
    const draft = store.agentDraft;
    if (typeof draft.task !== "string") draft.task = "";
    if (draft.task.length > AGENT_LIMIT) draft.task = draft.task.slice(0, AGENT_LIMIT);
    if (!["normal", "deep"].includes(draft.effort)) draft.effort = "normal";
    if (typeof draft.agent !== "string") draft.agent = "";
    if (typeof draft.model !== "string") draft.model = "";
    if (typeof draft.variant !== "string") draft.variant = "";

    const seq = ++agentSeq;
    const ids = {
      task: "agent-task-" + seq,
      count: "agent-count-" + seq,
      hint: "agent-hint-" + seq,
      effort: "agent-effort-" + seq,
      agent: "agent-agent-" + seq,
      model: "agent-model-" + seq,
      variant: "agent-variant-" + seq,
    };
    let alive = true, options = null, optionsStatus = "loading", optionsError = "";
    let optionsTicket = 0, preparing = false, variantBox = null;

    const count = h("span", { class: "char-count", id: ids.count }, "0 / " + AGENT_LIMIT);
    const input = h("textarea", {
      id: ids.task,
      rows: "6",
      maxlength: String(AGENT_LIMIT),
      placeholder: t("agent_task_ph"),
      "aria-describedby": ids.count + " " + ids.hint,
    });
    input.value = draft.task;
    const updateCount = () => {
      if (input.value.length > AGENT_LIMIT) input.value = input.value.slice(0, AGENT_LIMIT);
      const n = input.value.length;
      count.textContent = n + " / " + AGENT_LIMIT;
      count.classList.toggle("near", n > AGENT_LIMIT - 200);
    };
    input.addEventListener("input", () => {
      updateCount();
      draft.task = input.value;
      setFormError("");
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        review();
      }
    });
    updateCount();

    const effortKeys = ["normal", "deep"];
    const effortThumb = h("span", {
      class: "thumb",
      "aria-hidden": "true",
      style: "width:calc((100% - 6px) / 2);transform:translateX(" + Math.max(0, effortKeys.indexOf(draft.effort)) * 100 + "%)",
    });
    const effortButtons = effortKeys.map((key, index) => h("button", {
      type: "button",
      role: "radio",
      "aria-checked": draft.effort === key ? "true" : "false",
      tabindex: draft.effort === key ? "0" : "-1",
      onclick: () => setEffort(key),
      onkeydown: (e) => {
        if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
        e.preventDefault();
        const step = e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 1;
        const next = effortKeys[(index + step + effortKeys.length) % effortKeys.length];
        setEffort(next);
        focusEl(effortButtons[effortKeys.indexOf(next)]);
      },
    }, t("effort_" + key)));
    function setEffort(key) {
      if (!effortKeys.includes(key)) return;
      draft.effort = key;
      effortKeys.forEach((value, i) => {
        const on = value === key;
        effortButtons[i].setAttribute("aria-checked", on ? "true" : "false");
        effortButtons[i].tabIndex = on ? 0 : -1;
      });
      effortThumb.style.transform = "translateX(" + effortKeys.indexOf(key) * 100 + "%)";
      haptic("pick");
      setFormError("");
    }

    const taskBlock = h("div", { class: "agent-block" },
      h("div", { class: "between" },
        h("label", { class: "agent-label", for: ids.task }, t("agent_task_label")),
        count),
      h("div", { class: "agent-area" }, input),
      h("p", { class: "agent-help", id: ids.hint }, t("agent_task_hint")));
    const effortBlock = h("div", { class: "agent-block" },
      h("div", { class: "agent-label", id: ids.effort }, t("agent_effort")),
      h("div", { class: "seg", role: "radiogroup", "aria-labelledby": ids.effort }, effortThumb, effortButtons),
      h("p", { class: "agent-help" }, t("agent_effort_hint")));
    const catalog = h("div", { class: "agent-catalog" });
    const errorBox = h("div", { class: "callout bad agent-error", role: "alert", hidden: true });

    function setFormError(text) {
      if (!text) {
        errorBox.hidden = true;
        errorBox.replaceChildren();
        return;
      }
      errorBox.replaceChildren(icon("alert"), h("p", { class: "pre" }, text));
      errorBox.hidden = false;
    }

    function reconcileDraft() {
      if (!options) return;
      if (draft.agent && !options.agents.some((item) => item.id === draft.agent)) draft.agent = "";
      const model = options.models.find((item) => item.key === draft.model);
      if (!model) {
        draft.model = "";
        draft.variant = "";
      } else if (draft.variant && !model.variants.includes(draft.variant)) {
        draft.variant = "";
      }
    }

    function syncVariant() {
      if (!variantBox || !options) return;
      const model = options.models.find((item) => item.key === draft.model);
      if (!model || !model.variants.length) {
        variantBox.hidden = true;
        variantBox.replaceChildren();
        draft.variant = "";
        return;
      }
      if (draft.variant && !model.variants.includes(draft.variant)) draft.variant = "";
      const choices = [formOption("", t("agent_model_default"))].concat(model.variants.map((value) => formOption(value, value)));
      variantBox.hidden = false;
      variantBox.replaceChildren(
        h("label", { class: "agent-label", for: ids.variant }, t("agent_variant")),
        kit.selectControl(ids.variant, draft.variant, choices, (value) => {
          draft.variant = value;
          setFormError("");
        }),
      );
    }

    function renderCatalog() {
      if (optionsStatus === "loading") {
        catalog.replaceChildren(kit.loading(t("agent_loading_options")));
        return;
      }
      if (optionsStatus === "error") {
        catalog.replaceChildren(h("div", { class: "callout bad", role: "alert" }, icon("alert"),
          h("div", null,
            h("p", null, optionsError || t("agent_options_error")),
            kit.smallButton(t("agent_retry"), () => loadOptions(true), false))));
        return;
      }
      if (optionsStatus === "unavailable") {
        catalog.replaceChildren(h("div", { class: "callout warn", role: "status" }, icon("alert"),
          h("div", null,
            h("p", null, t("agent_off")),
            kit.smallButton(t("agent_retry"), () => loadOptions(true), false))));
        return;
      }
      variantBox = h("div", { class: "agent-block", hidden: true });
      const workDir = h("div", { class: "agent-block" },
        h("div", { class: "agent-label" }, t("agent_working_dir")),
        h("code", { class: "agent-path" }, options.working_dir),
        h("p", { class: "agent-help" }, t("agent_working_dir_hint")));
      const auto = formOption("", t("agent_auto"));
      const agentField = h("div", { class: "agent-block" },
        h("label", { class: "agent-label", for: ids.agent }, t("agent_agent")),
        kit.selectControl(ids.agent, draft.agent, [auto].concat(options.agents.map((item) => formOption(item.id, item.name))), (value) => {
          draft.agent = value;
          setFormError("");
        }),
        options.agents.length ? null : h("p", { class: "agent-help" }, t("agent_no_agents")));
      const modelField = h("div", { class: "agent-block" },
        h("label", { class: "agent-label", for: ids.model }, t("agent_model")),
        kit.selectControl(ids.model, draft.model, [auto].concat(options.models.map((item) => formOption(item.key, item.name))), (value) => {
          draft.model = value;
          draft.variant = "";
          syncVariant();
          setFormError("");
        }),
        options.models.length ? null : h("p", { class: "agent-help" }, t("agent_no_models")));
      catalog.replaceChildren(workDir, agentField, modelField, variantBox);
      syncVariant();
    }

    async function loadOptions(refocus) {
      const ticket = ++optionsTicket;
      optionsStatus = "loading";
      optionsError = "";
      options = null;
      variantBox = null;
      renderCatalog();
      resetSubmit();
      let body;
      try {
        body = await call(store.screen, "run.options", {});
      } catch (error) {
        if (!alive || ticket !== optionsTicket) return;
        if (fatalError(error)) return;
        optionsStatus = "error";
        optionsError = error.message === "net" ? t("agent_err_net") : t("agent_options_error");
        renderCatalog();
        resetSubmit();
        return;
      }
      if (!alive || ticket !== optionsTicket) return;
      syncBody(body, false);
      if (body && body.ok === false) {
        optionsStatus = "error";
        optionsError = errorCode(body) === "off" ? t("agent_off") : t("agent_options_error");
        renderCatalog();
        resetSubmit();
        return;
      }
      if (!body || body.ok !== true || typeof body.available !== "boolean" || typeof body.working_dir !== "string" || !Array.isArray(body.agents) || !Array.isArray(body.models)) {
        optionsStatus = "error";
        optionsError = t("agent_options_error");
        renderCatalog();
        resetSubmit();
        return;
      }
      options = normalizeOptions(body);
      if (options.available && !options.working_dir) {
        optionsStatus = "error";
        optionsError = t("agent_unavailable");
        renderCatalog();
        resetSubmit();
        return;
      }
      if (options.available) reconcileDraft();
      optionsStatus = options.available ? "ready" : "unavailable";
      renderCatalog();
      resetSubmit();
      if (refocus && alive && optionsStatus === "ready") {
        const first = catalog.querySelector("select");
        if (first) focusEl(first);
      }
    }

    const closeBtn = h("button", { type: "button", class: "btn tap", onclick: () => closeSheet() }, t("close"));
    const submitBtn = h("button", { type: "submit", class: "btn primary tap agent-submit" }, t("agent_review"));
    const actions = h("div", { class: "btns" }, closeBtn, submitBtn);
    const form = h("form", {
      class: "agent-form",
      novalidate: true,
      onsubmit: (e) => {
        e.preventDefault();
        review();
      },
    }, taskBlock, effortBlock, catalog, errorBox, actions);

    const reviewReady = () => optionsStatus === "ready" && options && options.available === true && !!options.working_dir;
    function resetSubmit() {
      submitBtn.removeAttribute("aria-busy");
      submitBtn.replaceChildren(t("agent_review"));
      submitBtn.disabled = preparing || !reviewReady();
    }
    function setWorking(on) {
      form.querySelectorAll("textarea, select, .seg button, .agent-submit").forEach((el) => {
        el.disabled = on;
      });
      if (on) form.setAttribute("aria-busy", "true");
      else form.removeAttribute("aria-busy");
    }
    async function review() {
      if (preparing || !alive) return;
      if (!reviewReady()) {
        if (optionsStatus === "loading") return;
        setFormError(optionsStatus === "unavailable" ? t("agent_off") : t("agent_options_error"));
        return;
      }
      const task = input.value;
      if (!task.trim()) {
        setFormError(t("agent_empty_task"));
        focusEl(input);
        return;
      }
      if (task.length > AGENT_LIMIT) {
        setFormError(t("agent_too_long"));
        focusEl(input);
        return;
      }
      const effort = draft.effort;
      const agent = draft.agent;
      const modelBase = draft.model;
      const modelChoice = modelBase ? options.models.find((item) => item.key === modelBase) : null;
      const variant = modelBase && modelChoice && modelChoice.variants.includes(draft.variant) ? draft.variant : "";
      const model = modelBase ? (variant ? modelBase + "/" + variant : modelBase) : "";
      preparing = true;
      setFormError("");
      setWorking(true);
      submitBtn.replaceChildren(kit.spinner(), t("agent_reviewing"));
      submitBtn.setAttribute("aria-busy", "true");
      let body;
      try {
        body = await call(store.screen, "run.prepare", { task, effort, agent, model });
      } catch (error) {
        if (!alive) return;
        preparing = false;
        setWorking(false);
        resetSubmit();
        if (fatalError(error)) return;
        setFormError(error.message === "net" ? t("agent_err_net") : t("agent_prepare_error"));
        return;
      }
      if (!alive) return;
      syncBody(body, false);
      if (!body || body.ok !== true) {
        preparing = false;
        setWorking(false);
        resetSubmit();
        if (body && body.ok === false) setFormError(prepareErrorText(errorCode(body), t));
        else setFormError(t("agent_no_preview"));
        return;
      }
      const preview = validPreview(body);
      if (!preview) {
        preparing = false;
        setWorking(false);
        resetSubmit();
        setFormError(t("agent_no_preview"));
        return;
      }
      openTaskConfirm(preview, options);
    }

    sheets.open(t("agent_new_title"), form, () => {
      alive = false;
      optionsTicket++;
    });
    loadOptions(false);
    setTimeout(() => {
      if (alive) focusEl(input);
    }, 60);
  };
}
