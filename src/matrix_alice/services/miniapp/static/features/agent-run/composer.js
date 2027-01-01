import { focusEl } from "../../shared/ui/dom.js";
import {
  AGENT_LIMIT,
  normalizeOptions,
  normalizeBrowse,
  validPreview,
  errorCode,
  prepareErrorText,
  browseErrorText,
  emptyAgentDraft,
} from "./model.js";

const formOption = (value, label) => ({ value, label });
const BROWSE_DELAY_MS = 180;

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
    const draft = store.agentDraft || (store.agentDraft = emptyAgentDraft());
    if (typeof draft.task !== "string") draft.task = "";
    if (draft.task.length > AGENT_LIMIT) draft.task = draft.task.slice(0, AGENT_LIMIT);
    if (typeof draft.target !== "string" || !draft.target) draft.target = "server";
    if (typeof draft.working_dir !== "string") draft.working_dir = "";
    if (typeof draft.agent !== "string") draft.agent = "";
    if (typeof draft.model !== "string") draft.model = "";
    if (typeof draft.effort !== "string") draft.effort = "";
    if ("variant" in draft) delete draft.variant;

    const seq = ++agentSeq;
    const ids = {
      task: "agent-task-" + seq,
      count: "agent-count-" + seq,
      hint: "agent-hint-" + seq,
      target: "agent-target-" + seq,
      targetHelp: "agent-target-help-" + seq,
      dir: "agent-dir-" + seq,
      dirHelp: "agent-dir-help-" + seq,
      effort: "agent-effort-" + seq,
      agent: "agent-agent-" + seq,
      model: "agent-model-" + seq,
    };
    let alive = true, options = null, optionsStatus = "loading", optionsError = "";
    let optionsTicket = 0, preparing = false;
    let targetSelect = null, targetNote = null, dirInput = null, dirPreview = null;
    let agentSelect = null, modelSelect = null, effortBox = null;
    let effortButtons = [], effortChoices = [];
    let browseTimer = null, browseSeq = 0, browseStatus = "idle", browseData = null, browseError = "";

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

    const taskBlock = h("div", { class: "agent-block" },
      h("div", { class: "between" },
        h("label", { class: "agent-label", for: ids.task }, t("agent_task_label")),
        count),
      h("div", { class: "agent-area" }, input),
      h("p", { class: "agent-help", id: ids.hint }, t("agent_task_hint")));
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

    function clearBrowseTimer() {
      if (browseTimer !== null) {
        clearTimeout(browseTimer);
        browseTimer = null;
      }
    }

    function currentTarget() {
      if (!options || !Array.isArray(options.targets)) return null;
      return options.targets.find((item) => item.id === draft.target) || null;
    }

    function selectedModel() {
      if (!options) return null;
      if (draft.model) return options.models.find((item) => item.key === draft.model) || null;
      return options.auto_model || null;
    }

    function activeVariants() {
      const model = selectedModel();
      return model && Array.isArray(model.variants) ? model.variants : [];
    }

    function reconcileDraft() {
      if (!options) return;
      const targets = options.targets || [];
      if (!targets.some((item) => item.id === draft.target)) {
        const fallback = targets.find((item) => item.id === "server") || targets[0] || null;
        draft.target = fallback ? fallback.id : "";
        draft.working_dir = fallback ? (fallback.working_dir || "") : "";
      }
      const target = currentTarget();
      if (!draft.working_dir && target && target.working_dir) draft.working_dir = target.working_dir;
      if (draft.agent && !options.agents.some((item) => item.id === draft.agent)) draft.agent = "";
      if (draft.model && !options.models.some((item) => item.key === draft.model)) {
        draft.model = "";
        draft.effort = "";
      }
      const variants = activeVariants();
      if (draft.effort && !variants.includes(draft.effort)) draft.effort = "";
    }

    function targetOptionLabel(item) {
      if (item.id === "server") return t("agent_target_server");
      return item.online ? item.name : t("agent_target_offline_name", { name: item.name });
    }

    function updateTargetNote() {
      if (!targetNote) return;
      const target = currentTarget();
      const offline = !!(target && target.id !== "server" && target.online === false);
      targetNote.className = "agent-help" + (offline ? " agent-target-offline" : "");
      targetNote.textContent = offline ? t("agent_target_offline_hint") : t("agent_target_hint");
      if (dirInput) {
        dirInput.placeholder = target && target.working_dir
          ? target.working_dir
          : t("agent_working_dir_ph");
      }
    }

    function renderBrowse() {
      if (!dirPreview) return;
      if (browseStatus === "loading") {
        dirPreview.replaceChildren(kit.loading(t("browse_loading")));
        return;
      }
      if (browseStatus === "error") {
        dirPreview.replaceChildren(h("div", { class: "callout warn agent-browse-note", role: "status" },
          icon("alert"),
          h("div", null,
            h("p", null, browseError || t("browse_failed")),
            kit.smallButton(t("agent_retry"), () => scheduleBrowse(0), false))));
        return;
      }
      if (browseStatus !== "ready" || !browseData) {
        dirPreview.replaceChildren();
        return;
      }
      const data = browseData;
      const folderButton = (item, showPath) => h("button", {
        type: "button",
        class: "agent-dir-item tap",
        "aria-label": t("browse_folder_aria", { path: item.path }),
        title: item.path,
        onclick: () => pickFolder(item.path),
      },
        icon("folder"),
        h("span", { class: "agent-dir-main" },
          h("span", { class: "agent-dir-name" }, item.name),
          showPath ? h("code", { class: "agent-dir-path" }, item.path) : null));

      if (!data.exists) {
        const kids = [
          h("p", {
            class: "agent-help agent-browse-note",
          }, data.suggestions.length
            ? t("browse_missing", { path: data.path, directory: data.directory })
            : t("browse_missing_none", { path: data.path })),
        ];
        if (data.suggestions.length) {
          kids.push(h("div", {
            class: "agent-dir-list",
            role: "group",
            "aria-label": t("browse_suggestions_label"),
          }, data.suggestions.map((item) => folderButton(item, true))));
        }
        dirPreview.replaceChildren(h("div", { class: "agent-browse-block" }, kids));
        return;
      }
      if (!data.entries.length) {
        dirPreview.replaceChildren(h("div", { class: "agent-browse-block" },
          h("p", { class: "agent-help" }, t("browse_empty"))));
        return;
      }
      dirPreview.replaceChildren(h("div", { class: "agent-browse-block" },
        h("div", { class: "agent-label agent-browse-label" }, t("browse_entries_label")),
        h("div", {
          class: "agent-dir-list",
          role: "group",
          "aria-label": t("browse_entries_label"),
        }, data.entries.map((item) => folderButton(item, false)))));
    }

    function pickFolder(path) {
      if (!dirInput || !alive) return;
      dirInput.value = path;
      draft.working_dir = path;
      setFormError("");
      haptic("pick");
      resetSubmit();
      scheduleBrowse(0);
    }

    async function browseNow() {
      if (!alive || optionsStatus !== "ready" || !options || options.available !== true) return;
      clearBrowseTimer();
      const target = currentTarget();
      if (!target || !dirInput) return;
      const path = dirInput.value.trim();
      if (!path && !target.working_dir) {
        browseSeq++;
        browseStatus = "idle";
        browseData = null;
        browseError = "";
        renderBrowse();
        return;
      }
      const ticket = ++browseSeq;
      browseStatus = "loading";
      browseData = null;
      browseError = "";
      renderBrowse();
      let body;
      try {
        body = await call(store.screen, "run.browse", { target: target.id, path });
      } catch (error) {
        if (!alive || ticket !== browseSeq) return;
        if (fatalError(error)) return;
        browseStatus = "error";
        browseError = error.message === "net" ? t("agent_err_net") : t("browse_failed");
        renderBrowse();
        return;
      }
      if (!alive || ticket !== browseSeq) return;
      syncBody(body, false);
      if (!currentTarget() || currentTarget().id !== target.id) return;
      if (body && body.ok === true) {
        const preview = normalizeBrowse(body, target.id);
        if (preview) {
          browseStatus = "ready";
          browseData = preview;
          browseError = "";
        } else {
          browseStatus = "error";
          browseError = t("browse_failed");
        }
        renderBrowse();
        return;
      }
      browseStatus = "error";
      browseError = body && body.ok === false
        ? browseErrorText(errorCode(body), t)
        : t("browse_failed");
      renderBrowse();
    }

    function scheduleBrowse(delay) {
      if (!alive || optionsStatus !== "ready" || !options || !dirInput) return;
      clearBrowseTimer();
      const target = currentTarget();
      const path = dirInput.value.trim();
      if (!target || (!path && !target.working_dir)) {
        browseSeq++;
        browseStatus = "idle";
        browseData = null;
        browseError = "";
        renderBrowse();
        return;
      }
      if (delay <= 0) {
        browseNow();
        return;
      }
      browseSeq++;
      browseStatus = "loading";
      browseData = null;
      browseError = "";
      renderBrowse();
      browseTimer = setTimeout(() => {
        browseTimer = null;
        browseNow();
      }, delay);
    }

    function onTargetChange(value) {
      if (!options || !options.targets.some((item) => item.id === value)) return;
      if (draft.target === value) return;
      draft.target = value;
      const target = currentTarget();
      draft.working_dir = target ? (target.working_dir || "") : "";
      if (dirInput) dirInput.value = draft.working_dir;
      updateTargetNote();
      setFormError("");
      haptic("pick");
      resetSubmit();
      scheduleBrowse(0);
    }

    function setEffort(value) {
      if (value && !activeVariants().includes(value)) return;
      draft.effort = value;
      effortButtons.forEach((button, index) => {
        const on = effortChoices[index].value === value;
        button.setAttribute("aria-checked", on ? "true" : "false");
        button.classList.toggle("on", on);
        button.tabIndex = on ? 0 : -1;
      });
      haptic("pick");
      setFormError("");
    }

    function renderEffort() {
      if (!effortBox || !options) return;
      effortButtons = [];
      effortChoices = [];
      const variants = activeVariants();
      const model = selectedModel();
      const label = h("div", { class: "agent-label", id: ids.effort }, t("agent_effort"));
      if (!variants.length) {
        draft.effort = "";
        effortBox.replaceChildren(label, h("p", { class: "agent-help" }, t("agent_effort_none")));
        return;
      }
      if (draft.effort && !variants.includes(draft.effort)) draft.effort = "";
      const autoDefault = !draft.model && model && typeof model.default_variant === "string"
        ? model.default_variant
        : "";
      const defaultLabel = autoDefault && variants.includes(autoDefault)
        ? t("agent_effort_default_named", { value: autoDefault })
        : t("agent_model_default");
      effortChoices = [formOption("", defaultLabel)]
        .concat(variants.map((value) => formOption(value, value)));
      effortButtons = effortChoices.map((choice, index) => {
        const on = draft.effort === choice.value;
        return h("button", {
          type: "button",
          role: "radio",
          class: "choice-item" + (on ? " on" : ""),
          "aria-checked": on ? "true" : "false",
          tabindex: on ? "0" : "-1",
          onclick: () => setEffort(choice.value),
          onkeydown: (e) => {
            if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
            e.preventDefault();
            const step = e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 1;
            const next = (index + step + effortChoices.length) % effortChoices.length;
            setEffort(effortChoices[next].value);
            focusEl(effortButtons[next]);
          },
        }, choice.label);
      });
      effortBox.replaceChildren(
        label,
        h("div", {
          class: "choice-grid agent-effort-grid",
          role: "radiogroup",
          "aria-labelledby": ids.effort,
        }, effortButtons),
        h("p", { class: "agent-help" }, t("agent_effort_hint")),
      );
    }

    function renderCatalog() {
      targetSelect = null;
      targetNote = null;
      dirInput = null;
      dirPreview = null;
      agentSelect = null;
      modelSelect = null;
      effortBox = null;
      effortButtons = [];
      effortChoices = [];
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
      if (!options || !options.available) return;

      const targetLabel = h("label", { class: "agent-label", for: ids.target }, t("agent_target"));
      targetSelect = kit.selectControl(
        ids.target,
        draft.target,
        options.targets.map((item) => formOption(item.id, targetOptionLabel(item))),
        (value) => onTargetChange(value),
      );
      targetNote = h("p", {
        class: "agent-help",
        id: ids.targetHelp,
      }, t("agent_target_hint"));
      const targetBlock = h("div", { class: "agent-block" },
        targetLabel, targetSelect, targetNote);

      dirInput = h("input", {
        id: ids.dir,
        class: "agent-dir-input",
        type: "text",
        placeholder: currentTarget() && currentTarget().working_dir
          ? currentTarget().working_dir
          : t("agent_working_dir_ph"),
        autocomplete: "off",
        autocapitalize: "off",
        spellcheck: "false",
        "aria-describedby": ids.dirHelp,
      });
      dirInput.value = draft.working_dir;
      dirInput.addEventListener("input", () => {
        draft.working_dir = dirInput.value;
        setFormError("");
        resetSubmit();
        scheduleBrowse(BROWSE_DELAY_MS);
      });
      dirInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          scheduleBrowse(0);
        }
      });
      dirPreview = h("div", { class: "agent-browse", "aria-live": "polite" });
      const dirBlock = h("div", { class: "agent-block" },
        h("label", { class: "agent-label", for: ids.dir }, t("agent_working_dir")),
        h("div", { class: "agent-dir-field" }, icon("folder"), dirInput),
        h("p", { class: "agent-help", id: ids.dirHelp }, t("agent_working_dir_hint")),
        dirPreview);

      const auto = formOption("", t("agent_auto"));
      agentSelect = kit.selectControl(
        ids.agent,
        draft.agent,
        [auto].concat(options.agents.map((item) => formOption(item.id, item.name))),
        (value) => {
          draft.agent = value;
          setFormError("");
        },
      );
      const agentField = h("div", { class: "agent-block" },
        h("label", { class: "agent-label", for: ids.agent }, t("agent_agent")),
        agentSelect,
        options.agents.length ? null : h("p", { class: "agent-help" }, t("agent_no_agents")));

      modelSelect = kit.selectControl(
        ids.model,
        draft.model,
        [auto].concat(options.models.map((item) => formOption(item.key, item.name))),
        (value) => {
          draft.model = value;
          draft.effort = "";
          renderEffort();
          setFormError("");
        },
      );
      const modelField = h("div", { class: "agent-block" },
        h("label", { class: "agent-label", for: ids.model }, t("agent_model")),
        modelSelect,
        options.models.length ? null : h("p", { class: "agent-help" }, t("agent_no_models")));

      effortBox = h("div", { class: "agent-block" });
      catalog.replaceChildren(targetBlock, dirBlock, agentField, modelField, effortBox);
      updateTargetNote();
      renderEffort();
      renderBrowse();
    }

    async function loadOptions(refocus) {
      const ticket = ++optionsTicket;
      clearBrowseTimer();
      browseSeq++;
      optionsStatus = "loading";
      optionsError = "";
      options = null;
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
      if (
        !body || body.ok !== true ||
        typeof body.available !== "boolean" ||
        typeof body.working_dir !== "string" ||
        !Array.isArray(body.agents) ||
        !Array.isArray(body.models) ||
        !Array.isArray(body.targets) ||
        !(body.auto_model === null || (typeof body.auto_model === "object" && !Array.isArray(body.auto_model)))
      ) {
        optionsStatus = "error";
        optionsError = t("agent_options_error");
        renderCatalog();
        resetSubmit();
        return;
      }
      options = normalizeOptions(body);
      if (options.available && !options.targets.length) {
        optionsStatus = "error";
        optionsError = t("agent_options_error");
        renderCatalog();
        resetSubmit();
        return;
      }
      if (options.available) reconcileDraft();
      optionsStatus = options.available ? "ready" : "unavailable";
      renderCatalog();
      resetSubmit();
      if (optionsStatus === "ready") scheduleBrowse(0);
      if (refocus && alive && optionsStatus === "ready") {
        const first = catalog.querySelector("select");
        if (first) focusEl(first);
      }
    }

    function reviewReady() {
      if (optionsStatus !== "ready" || !options || options.available !== true) return false;
      const target = currentTarget();
      if (!target) return false;
      const typed = dirInput ? dirInput.value.trim() : draft.working_dir.trim();
      return !!(typed || target.working_dir);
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
    }, taskBlock, catalog, errorBox, actions);

    function resetSubmit() {
      submitBtn.removeAttribute("aria-busy");
      submitBtn.replaceChildren(t("agent_review"));
      submitBtn.disabled = preparing || !reviewReady();
    }
    function setWorking(on) {
      form.querySelectorAll("textarea, select, input, .agent-dir-item, .agent-effort-grid button, .agent-submit").forEach((el) => {
        el.disabled = on;
      });
      if (on) form.setAttribute("aria-busy", "true");
      else form.removeAttribute("aria-busy");
    }
    async function review() {
      if (preparing || !alive) return;
      if (!reviewReady()) {
        if (optionsStatus === "loading") return;
        if (optionsStatus === "unavailable") setFormError(t("agent_off"));
        else if (optionsStatus === "error") setFormError(optionsError || t("agent_options_error"));
        else if (!currentTarget()) setFormError(t("agent_invalid_target"));
        else setFormError(t("agent_invalid_working_dir"));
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
      const target = currentTarget();
      if (!target) {
        setFormError(t("agent_invalid_target"));
        return;
      }
      const workingDir = (dirInput ? dirInput.value : draft.working_dir).trim();
      if (workingDir && !workingDir.startsWith("/")) {
        setFormError(t("agent_invalid_working_dir"));
        if (dirInput) focusEl(dirInput);
        return;
      }
      if (!workingDir && !target.working_dir) {
        setFormError(t("agent_invalid_working_dir"));
        if (dirInput) focusEl(dirInput);
        return;
      }
      const variants = activeVariants();
      const effort = draft.effort && variants.includes(draft.effort) ? draft.effort : "";
      const agent = options.agents.some((item) => item.id === draft.agent) ? draft.agent : "";
      const modelBase = options.models.some((item) => item.key === draft.model) ? draft.model : "";
      preparing = true;
      setFormError("");
      setWorking(true);
      submitBtn.replaceChildren(kit.spinner(), t("agent_reviewing"));
      submitBtn.setAttribute("aria-busy", "true");
      let body;
      try {
        body = await call(store.screen, "run.prepare", {
          task,
          effort,
          agent,
          model: modelBase,
          target: target.id,
          working_dir: workingDir,
        });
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
      browseSeq++;
      clearBrowseTimer();
    });
    loadOptions(false);
    setTimeout(() => {
      if (alive) focusEl(input);
    }, 60);
  };
}
