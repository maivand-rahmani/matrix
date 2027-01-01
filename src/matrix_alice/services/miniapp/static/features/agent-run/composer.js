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

const PROVIDER_LABELS = {
  "opencode-go": "OpenCode Go",
  openai: "OpenAI",
  opencode: "OpenCode",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
  chatgpt: "ChatGPT",
  ollama: "Ollama",
  lmstudio: "LM Studio",
};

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
      targetHelp: "agent-target-help-" + seq,
      dir: "agent-dir-" + seq,
      dirHelp: "agent-dir-help-" + seq,
      effort: "agent-effort-" + seq,
    };
    let alive = true, options = null, optionsStatus = "loading", optionsError = "";
    let optionsTicket = 0, preparing = false;
    let targetNote = null, dirInput = null, dirPreview = null, effortBox = null;
    let effortButtons = [], effortChoices = [];
    let pickerKind = "", pickerQuery = "", pickerSearchInput = null;
    let formErrorText = "";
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
      formErrorText = text ? String(text) : "";
      if (!formErrorText) {
        errorBox.replaceChildren();
      } else {
        errorBox.replaceChildren(icon("alert"), h("p", { class: "pre" }, formErrorText));
      }
      errorBox.hidden = !!pickerKind || !formErrorText;
    }

    function syncPickerChrome() {
      const active = !!pickerKind;
      taskBlock.hidden = active;
      actions.hidden = active;
      errorBox.hidden = active || !formErrorText;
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

    function providerLabel(provider) {
      return PROVIDER_LABELS[provider] || provider || t("agents_group_other");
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

    function pickRow(label, value, sub, onclick) {
      return h("button", {
        type: "button",
        class: "pick-row tap agent-pick",
        onclick: () => {
          if (preparing) return;
          haptic();
          onclick();
        },
      },
        h("span", { class: "pick-main" },
          h("span", { class: "pick-label" }, label),
          h("span", { class: "pick-value" }, value),
          sub ? h("span", { class: "pick-sub" }, sub) : null),
        h("span", { class: "pick-chev" }, icon("chevron")));
    }

    function pickerItems() {
      if (pickerKind === "target") {
        const items = options.targets.map((item) => ({
          value: item.id,
          name: targetOptionLabel(item),
          sub: item.id === "server" ? t("agent_target_server_sub") : (item.working_dir || ""),
          group: "",
        }));
        for (const name of options.outdated_nodes || []) {
          items.push({
            value: "",
            name,
            sub: t("agent_target_needs_update"),
            disabled: true,
            group: "",
          });
        }
        return items;
      }
      if (pickerKind === "agent") {
        const items = [{
          value: "",
          name: t("agent_auto"),
          sub: t("agent_pick_auto_sub"),
          group: "",
        }];
        for (const item of options.agents) {
          items.push({
            value: item.id,
            name: item.name,
            sub: item.name !== item.id ? item.id : "",
            group: "",
          });
        }
        return items;
      }
      const items = [{
        value: "",
        name: t("agent_auto"),
        sub: options.auto_model
          ? t("agent_model_auto_resolved", { name: options.auto_model.name, key: options.auto_model.key })
          : t("agent_pick_auto_sub"),
        group: "",
      }];
      return items.concat(
        options.models
          .slice()
          .sort((a, b) => {
            const ga = providerLabel(a.key.split("/")[0] || "");
            const gb = providerLabel(b.key.split("/")[0] || "");
            return ga.localeCompare(gb) || a.name.localeCompare(b.name);
          })
          .map((item) => ({
            value: item.key,
            name: item.name,
            sub: item.key + (item.variants.length ? " · " + item.variants.join(" / ") : ""),
            group: providerLabel(item.key.split("/")[0] || ""),
          })),
      );
    }

    function renderPicker() {
      const items = pickerItems();
      const searchable = items.length > 8;
      const search = h("input", {
        type: "search",
        placeholder: t("picker_search"),
        autocomplete: "off",
        enterkeyhint: "done",
      });
      search.value = pickerQuery;
      const searchBox = h("div", { class: "field picker-search" }, search);
      searchBox.hidden = !searchable;
      const list = h("div");
      const paint = () => {
        const needle = pickerQuery.trim().toLowerCase();
        const found = !needle ? items : items.filter((item) =>
          [item.name, item.value, item.sub, item.group]
            .filter(Boolean)
            .join(" ")
            .toLowerCase()
            .includes(needle));
        if (!found.length) {
          list.replaceChildren(h("div", { class: "picker-empty" }, t("picker_empty")));
          return;
        }
        const groups = [], byGroup = new Map();
        found.forEach((item) => {
          const name = item.group || "";
          if (!byGroup.has(name)) {
            byGroup.set(name, []);
            groups.push(name);
          }
          byGroup.get(name).push(item);
        });
        list.replaceChildren(...groups.map((group) => h("div", { class: "picker-group" },
          group ? h("div", { class: "picker-group-label" }, group) : null,
          h("div", { class: "picker-list" }, byGroup.get(group).map((item) => {
            const selected = pickerKind === "target"
              ? item.value === draft.target
              : pickerKind === "agent"
                ? item.value === draft.agent
                : item.value === draft.model;
            const on = !item.disabled && selected;
            return h("button", {
              type: "button",
              class: "picker-item" + (on ? " on" : ""),
              disabled: !!item.disabled,
              "aria-disabled": item.disabled ? "true" : null,
              "aria-pressed": item.disabled ? null : (on ? "true" : "false"),
              onclick: () => {
                if (item.disabled) return;
                haptic("pick");
                applyPickerChoice(item.value);
              },
            },
              h("span", { class: "picker-main" },
                h("span", { class: "picker-name" }, item.name),
                item.sub ? h("span", { class: "picker-key" }, item.sub) : null),
              item.disabled ? null : h("span", { class: "picker-check" }, icon("check")));
          })))));
      };
      search.addEventListener("input", () => {
        pickerQuery = search.value;
        paint();
      });
      paint();
      pickerSearchInput = searchable ? search : null;
      const title = pickerKind === "target"
        ? t("agent_target")
        : pickerKind === "agent"
          ? t("agents_pick_agent")
          : t("agents_pick_model");
      const note = pickerKind === "target"
        ? t("agent_target_hint")
        : pickerKind === "agent"
          ? t("agent_pick_agent_note")
          : t("agent_pick_model_note");
      catalog.replaceChildren(
        h("div", { class: "between agent-picker-head" },
          h("div", { class: "agent-label" }, title),
          kit.smallButton(t("picker_back"), closePicker, false)),
        h("p", { class: "picker-sheet-note" }, note),
        searchBox,
        list,
      );
    }

    function openPicker(kind) {
      if (preparing || !options || pickerKind) return;
      clearBrowseTimer();
      pickerKind = kind;
      pickerQuery = "";
      syncPickerChrome();
      renderCatalog();
      const box = typeof form.closest === "function" ? form.closest(".sheet") : null;
      if (box) box.scrollTop = 0;
      if (pickerSearchInput) {
        const field = pickerSearchInput;
        setTimeout(() => {
          if (alive && pickerKind && pickerSearchInput === field) focusEl(field);
        }, 60);
      }
    }

    function closePicker() {
      if (!pickerKind) return;
      const resumeBrowse = browseStatus === "loading" && !browseData;
      pickerKind = "";
      pickerQuery = "";
      syncPickerChrome();
      renderCatalog();
      resetSubmit();
      if (resumeBrowse) scheduleBrowse(0);
    }

    function applyPickerChoice(value) {
      const kind = pickerKind;
      const resumeBrowse = browseStatus === "loading" && !browseData;
      let targetChanged = false;
      if (kind === "target") {
        if (!options || !options.targets.some((item) => item.id === value)) return;
        if (draft.target !== value) {
          draft.target = value;
          const target = currentTarget();
          draft.working_dir = target ? (target.working_dir || "") : "";
          browseSeq++;
          browseStatus = "idle";
          browseData = null;
          browseError = "";
          targetChanged = true;
        }
        setFormError("");
      } else if (kind === "agent") {
        if (value && !options.agents.some((item) => item.id === value)) return;
        draft.agent = value;
        setFormError("");
      } else if (kind === "model") {
        if (value && !options.models.some((item) => item.key === value)) return;
        draft.model = value;
        draft.effort = "";
        setFormError("");
      }
      pickerKind = "";
      pickerQuery = "";
      syncPickerChrome();
      renderCatalog();
      resetSubmit();
      if (targetChanged || resumeBrowse) scheduleBrowse(0);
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

    function outdatedWarning() {
      const names = options && Array.isArray(options.outdated_nodes) ? options.outdated_nodes : [];
      if (!names.length) return null;
      return h("div", { class: "callout warn agent-target-outdated", role: "status" },
        icon("alert"),
        h("p", null, t("agent_target_outdated_nodes", { names: names.join(", ") })));
    }

    function renderCatalog() {
      targetNote = null;
      dirInput = null;
      dirPreview = null;
      effortBox = null;
      effortButtons = [];
      effortChoices = [];
      pickerSearchInput = null;
      syncPickerChrome();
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
      if (pickerKind) {
        renderPicker();
        return;
      }

      const target = currentTarget();
      const targetRow = pickRow(
        t("agent_target"),
        target ? targetOptionLabel(target) : "",
        "",
        () => openPicker("target"),
      );
      targetNote = h("p", {
        class: "agent-help",
        id: ids.targetHelp,
      }, t("agent_target_hint"));
      const targetBlock = h("div", { class: "agent-block" },
        targetRow, targetNote, outdatedWarning());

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

      const chosenAgent = draft.agent
        ? options.agents.find((item) => item.id === draft.agent) || null
        : null;
      const agentValue = chosenAgent ? chosenAgent.name : t("agent_auto");
      const agentSub = chosenAgent
        ? (chosenAgent.name !== chosenAgent.id ? chosenAgent.id : "")
        : t("agent_pick_auto_sub");
      const agentRow = pickRow(t("agent_agent"), agentValue, agentSub, () => openPicker("agent"));
      const agentField = h("div", { class: "agent-block" },
        agentRow,
        options.agents.length ? null : h("p", { class: "agent-help" }, t("agent_no_agents")));

      const explicitModel = draft.model
        ? options.models.find((item) => item.key === draft.model) || null
        : null;
      let modelValue = t("agent_auto");
      let modelSub = options.auto_model
        ? t("agent_model_auto_resolved", { name: options.auto_model.name, key: options.auto_model.key })
        : t("agent_pick_auto_sub");
      if (draft.model) {
        modelValue = explicitModel ? explicitModel.name : draft.model;
        modelSub = draft.model + (
          explicitModel && explicitModel.variants.length
            ? " · " + explicitModel.variants.join(" / ")
            : ""
        );
      }
      const modelRow = pickRow(t("agent_model"), modelValue, modelSub, () => openPicker("model"));
      const modelField = h("div", { class: "agent-block" },
        modelRow,
        options.models.length
          ? h("p", { class: "agent-help" }, t("agent_model_list_hint", { n: options.models.length }))
          : h("p", { class: "agent-help" }, t("agent_no_models")));

      effortBox = h("div", { class: "agent-block" });
      catalog.replaceChildren(targetBlock, dirBlock, agentField, modelField, effortBox);
      updateTargetNote();
      renderEffort();
      renderBrowse();
      syncPickerChrome();
    }

    async function loadOptions(refocus) {
      const ticket = ++optionsTicket;
      clearBrowseTimer();
      browseSeq++;
      pickerKind = "";
      pickerQuery = "";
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
        !(body.auto_model === null || (typeof body.auto_model === "object" && !Array.isArray(body.auto_model))) ||
        (body.outdated_nodes !== undefined && !Array.isArray(body.outdated_nodes))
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
        const first = catalog.querySelector(".pick-row");
        if (first) focusEl(first);
      }
    }

    function reviewReady() {
      if (pickerKind) return false;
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
      form.querySelectorAll("textarea, select, input, .agent-dir-item, .agent-effort-grid button, .pick-row, .agent-submit").forEach((el) => {
        el.disabled = on;
      });
      if (on) form.setAttribute("aria-busy", "true");
      else form.removeAttribute("aria-busy");
    }
    async function review() {
      if (preparing || !alive || pickerKind) return;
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
