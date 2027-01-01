import { openChoicePicker } from "../../shared/ui/picker.js";

const EFFORTS = ["", "none", "minimal", "low", "medium", "high", "xhigh", "max"];
const BILLINGS = ["subscription", "paid", "local", "free"];
const SCOPES = ["chat", "channel", "user"];
const TOKEN_PRESETS = [2048, 4096, 8192, 16384, 32768, 65536, 128000];
const MAIN_ROLES = ["dialogue", "tools", "reasoning", "planning", "autonomy", "research", "summary"];
const EXTRA_ROLES = ["watch", "triage", "memory", "agent", "vision", "stt", "tts"];

export function createAgentsPage({
  t,
  h,
  icon,
  haptic,
  state,
  run,
  load,
  draw,
  call,
  toast,
  sheets,
  confirm,
  kit,
  locale,
}) {
  const lang = () => (typeof locale === "function" ? locale() : "ru-RU");
  const roleTitle = (role) => {
    if (String(lang()).startsWith("en")) return role.title_en || role.role;
    return role.title_ru || role.role;
  };
  const modeLabel = (mode) => {
    if (mode === "primary") return t("agents_mode_primary");
    if (mode === "subagent") return t("agents_mode_subagent");
    return "";
  };
  const executorLabel = (value) => {
    if (value === "opencode") return t("executor_opencode");
    if (String(value).startsWith("node:")) return t("executor_node", { name: String(value).slice(5) });
    if (String(value).startsWith("ext:")) return t("executor_ext", { name: String(value).slice(4) });
    return value;
  };

  return function renderAgents(d) {
    const oc = d.opencode || { available: false, agents: [], models: [], agents_error: false, models_error: false };
    const directModels = Array.isArray(d.direct_models) ? d.direct_models : [];
    const st = d.settings || { available: false, items: [], scopes: SCOPES, effect: "next_use" };
    const roles = Array.isArray(d.roles) ? d.roles : [];
    const providers = Array.isArray(d.providers) ? d.providers : [];
    const limits = Array.isArray(d.limits) ? d.limits : [];
    const autonomy = d.autonomy || { level: "", levels: [], available: false };
    const executorOptions = Array.isArray(d.executor_options) && d.executor_options.length
      ? d.executor_options
      : ["opencode"];
    const segment = ["models", "providers", "automation"].includes(state.agentsSegment)
      ? state.agentsSegment
      : "models";

    const providerLabel = (provider) => {
      if (provider === "opencode-go") return "OpenCode Go";
      if (provider === "openai") return "OpenAI";
      if (provider === "opencode") return "OpenCode";
      if (provider === "anthropic") return "Anthropic";
      if (provider === "openrouter") return "OpenRouter";
      if (provider === "chatgpt") return "ChatGPT";
      if (provider === "ollama") return "Ollama";
      if (provider === "lmstudio") return "LM Studio";
      return provider || t("agents_group_other");
    };

    const roleModels = () => {
      const items = [];
      const seen = new Set();
      (oc.models || []).forEach((model) => {
        if (!model || !model.key || seen.has(model.key)) return;
        seen.add(model.key);
        const provider = model.provider || String(model.key).split("/")[0] || "";
        items.push({
          value: model.key,
          name: model.name || model.key,
          sub: model.key + (model.variants && model.variants.length ? " · " + model.variants.join(" / ") : ""),
          variants: model.variants || [],
          group: providerLabel(provider),
        });
      });
      directModels.forEach((model) => {
        const key = String(model.key || model.id || "");
        if (!key) return;
        const provider = model.provider || "opencode-go";
        const value = key.startsWith(provider + "/") ? key : `${provider}/${key}`;
        if (seen.has(value)) return;
        seen.add(value);
        items.push({
          value,
          name: model.name || key,
          sub: value + (model.variants && model.variants.length ? " · " + model.variants.join(" / ") : ""),
          variants: model.variants || [],
          group: providerLabel(provider),
        });
      });
      return items.sort((a, b) => a.group.localeCompare(b.group) || a.name.localeCompare(b.name));
    };

    const opencodeModelItems = () => (oc.models || []).map((model) => ({
      value: model.key,
      name: model.name || model.key,
      sub: model.key + (model.variants && model.variants.length ? " · " + model.variants.join(" / ") : ""),
      variants: model.variants || [],
      group: providerLabel(model.provider || String(model.key).split("/")[0]),
    })).sort((a, b) => a.group.localeCompare(b.group) || a.name.localeCompare(b.name));

    const directModelItems = () => {
      const source = directModels.length
        ? directModels
        : (oc.models || []).filter((m) => m.provider === "opencode-go").map((m) => ({
          key: String(m.key).split("/").slice(1).join("/") || m.key,
          name: m.name,
          provider: "opencode-go",
          variants: m.variants || [],
        }));
      const seen = new Set();
      return source.map((model) => {
        const provider = model.provider || "opencode-go";
        const raw = String(model.key || model.id || "");
        const value = raw.startsWith(provider + "/") ? raw.slice(provider.length + 1) : raw;
        return {
          value,
          name: model.name || value,
          sub: value + (model.variants && model.variants.length ? " · " + model.variants.join(" / ") : ""),
          variants: model.variants || [],
          group: providerLabel(provider),
        };
      }).filter((item) => {
        if (!item.value || seen.has(item.value)) return false;
        seen.add(item.value);
        return true;
      }).sort((a, b) => a.name.localeCompare(b.name));
    };

    const agentItems = () => {
      const primary = [];
      const extra = [];
      (oc.agents || []).forEach((agent) => {
        const item = {
          value: agent.id,
          name: agent.name || agent.id,
          sub: agent.id + (agent.mode ? " · " + (modeLabel(agent.mode) || agent.mode) : ""),
          group: agent.mode === "subagent" ? t("agents_group_subagents") : t("agents_group_primary"),
        };
        (agent.mode === "subagent" ? extra : primary).push(item);
      });
      return [...primary.sort((a, b) => a.name.localeCompare(b.name)), ...extra.sort((a, b) => a.name.localeCompare(b.name))];
    };

    const modelName = (key, allItems) => {
      const list = allItems || roleModels();
      let found = list.find((item) => item.value === key || (item.value && key && key.startsWith(item.value + "/")));
      if (!found && key && !String(key).includes("/")) {
        found = list.find((item) => item.value.endsWith("/" + key));
      }
      if (!found) return key || t("agents_auto_value");
      const suffix = key.startsWith(found.value + "/") ? key.slice(found.value.length + 1) : "";
      return found.name + (suffix ? " · " + suffix : "");
    };

    const modelChoicesFor = (items, values) => {
      const out = items.slice();
      const seen = new Set(out.map((item) => item.value));
      (values || []).forEach((value) => {
        if (!value || seen.has(value)) return;
        seen.add(value);
        out.push({
          value,
          name: value,
          sub: t("agents_current_value"),
          group: t("agents_group_current"),
        });
      });
      return out;
    };

    const pickRow = (label, value, sub, onclick, extra) => h("button", {
      type: "button",
      class: "pick-row tap",
      onclick: () => {
        haptic();
        onclick();
      },
    },
      h("span", { class: "pick-main" },
        h("span", { class: "pick-label" }, label),
        h("span", { class: "pick-value" }, value),
        sub ? h("span", { class: "pick-sub" }, sub) : null),
      extra || null,
      h("span", { class: "pick-chev" }, icon("chevron")));

    const choiceGrid = (options, current, onPick) => {
      const buttons = options.map((value) => h("button", {
        type: "button",
        class: "choice-item" + (value === current ? " on" : ""),
        "aria-pressed": value === current ? "true" : "false",
        onclick: () => {
          haptic("pick");
          buttons.forEach((button, index) => {
            const on = options[index] === value;
            button.classList.toggle("on", on);
            button.setAttribute("aria-pressed", on ? "true" : "false");
          });
          onPick(value);
        },
      }, value === "" ? t("agents_inherit") : value, value === "" ? h("small", null, t("agents_default_short")) : null));
      return h("div", { class: "choice-grid" }, buttons);
    };

    const variantsForModel = (items, value) => {
      const found = items.find((item) => item.value === value);
      return found && Array.isArray(found.variants) ? found.variants : [];
    };

    /* ---- role editor ---- */
    const rolesExpanded = !!state.agentsRolesExpanded;

    const showRoleSheet = (role, draft) => {
      const own = role.own || {};
      const parent = roles.find((item) => item.role === role.parent);
      const parentName = parent ? roleTitle(parent) : role.parent;
      const modelValue = draft.model
        ? modelName(draft.model)
        : t("agents_inherit_model", { model: modelName(role.model) || t("agents_auto_value") });
      const modelSub = draft.model
        ? draft.model
        : (role.parent ? t("agents_role_inherits", { parent: parentName }) : t("agents_role_default"));
      const fallbackValue = draft.fallback === null
        ? t("agents_inherit_fallback", { list: (role.fallback || []).map((item) => modelName(item)).join(", ") || "—" })
        : (draft.fallback.length ? draft.fallback.map((item) => modelName(item)).join(", ") : t("agents_no_fallback"));
      const fallbackSub = draft.fallback === null
        ? t("agents_role_inherits", { parent: parentName || t("agents_role_default") })
        : t("agents_fallback_count", { n: draft.fallback.length });
      const effectiveModelKey = draft.model || role.model || "";
      const variants = variantsForModel(roleModels(), effectiveModelKey);
      const effortOptions = EFFORTS.slice();
      variants.forEach((value) => {
        if (value && !effortOptions.includes(value)) effortOptions.push(value);
      });

      const pickModel = () => {
        const items = modelChoicesFor(roleModels(), [draft.model || role.model]);
        openChoicePicker({
          sheets, kit, t,
          title: t("agents_pick_model"),
          note: t("agents_pick_model_note"),
          items: [
            {
              value: "",
              name: t("agents_inherit"),
              sub: role.parent ? t("agents_role_inherits", { parent: parentName }) : t("agents_role_default"),
              group: t("agents_group_state"),
            },
            ...items,
          ],
          selected: draft.model,
          onPick: (value) => {
            draft.model = value;
            showRoleSheet(role, draft);
          },
          onCancel: () => showRoleSheet(role, draft),
        });
      };

      const pickFallback = () => {
        const items = modelChoicesFor(roleModels(), [...(draft.fallback || []), ...(role.fallback || [])]);
        openChoicePicker({
          sheets, kit, t,
          title: t("agents_pick_fallback"),
          note: t("agents_pick_fallback_note"),
          items,
          multiple: true,
          selectedMany: Array.isArray(draft.fallback) ? draft.fallback : [],
          onDone: (chosen) => {
            draft.fallback = chosen;
            showRoleSheet(role, draft);
          },
          onCancel: () => showRoleSheet(role, draft),
        });
      };

      const pickTokens = () => {
        const items = [
          { value: 0, name: t("agents_inherit"), sub: t("agents_tokens_inherit"), group: t("agents_group_state") },
          ...TOKEN_PRESETS.map((value) => ({
            value,
            name: t("agents_tokens_value", { n: value }),
            group: t("agents_pick_tokens"),
          })),
        ];
        if (draft.max_tokens && !TOKEN_PRESETS.includes(draft.max_tokens)) {
          items.push({
            value: draft.max_tokens,
            name: t("agents_tokens_value", { n: draft.max_tokens }),
            sub: t("agents_current_value"),
            group: t("agents_group_current"),
          });
        }
        openChoicePicker({
          sheets, kit, t,
          title: t("agents_pick_tokens"),
          note: t("agents_pick_tokens_note"),
          items,
          selected: draft.max_tokens,
          onPick: (value) => {
            draft.max_tokens = Number(value) || 0;
            showRoleSheet(role, draft);
          },
          onCancel: () => showRoleSheet(role, draft),
        });
      };

      const save = async () => {
        const args = { role: role.role };
        const origModel = own.model || "";
        if (draft.model !== origModel) args.model = draft.model;
        const origEffort = own.effort || "";
        if (draft.effort !== origEffort) args.effort = draft.effort;
        const origFallback = Array.isArray(role.own_fallback) ? role.own_fallback : [];
        const nextFallback = draft.fallback || [];
        if (nextFallback.join("\n") !== origFallback.join("\n") || (origFallback.length && !nextFallback.length)) {
          args.fallback = nextFallback;
        }
        const origTokens = Number(own.max_tokens || 0);
        if (Number(draft.max_tokens || 0) !== origTokens) args.max_tokens = Number(draft.max_tokens || 0);
        if (Object.keys(args).length === 1) {
          sheets.close(true);
          return;
        }
        const body = await run("matrix.role.set", args);
        if (body.ok) sheets.close(true);
      };

      const reset = async () => {
        if (await confirm(t("sure_role_reset"), t("reset"), roleTitle(role))) {
          const body = await run("matrix.role.reset", { role: role.role });
          if (body.ok) sheets.close(true);
        }
      };

      const ownKeys = Object.keys(own || {}).length > 0 || (role.own_fallback || []).length > 0;
      sheets.open(t("agents_role_title", { name: roleTitle(role) }), [
        h("p", { class: "kv-line" }, t("agents_effective_line", {
          model: modelName(role.model) || t("agents_auto_value"),
          effort: role.effort || "—",
          fallback: (role.fallback || []).map((item) => modelName(item)).join(", ") || "—",
        })),
        h("div", { class: "section", style: "padding-left:0" }, t("agents_model_rules")),
        pickRow(t("agent_model"), modelValue, modelSub, pickModel),
        h("div", { class: "agent-block" },
          h("div", { class: "between" },
            h("span", { class: "pick-label" }, t("agents_effort")),
            h("span", { class: "pick-sub" }, role.effort ? t("agents_effective_short", { value: role.effort }) : "")),
          choiceGrid(effortOptions, draft.effort, (value) => { draft.effort = value; })),
        pickRow(t("agents_fallback"), fallbackValue, fallbackSub, pickFallback),
        pickRow(t("agents_max_tokens"), draft.max_tokens ? t("agents_tokens_value", { n: draft.max_tokens }) : t("agents_tokens_inherit"), t("agents_max_tokens_hint"), pickTokens),
        h("div", { class: "btns" },
          kit.button(t("close"), () => sheets.close()),
          ownKeys ? kit.button(t("reset"), reset, "danger") : null,
          kit.button(t("save"), save, "primary")),
      ]);
    };

    const openRoleSheet = (role) => {
      showRoleSheet(role, {
        model: (role.own && role.own.model) || "",
        effort: (role.own && role.own.effort) || "",
        fallback: Array.isArray(role.own_fallback) && role.own_fallback.length ? [...role.own_fallback] : null,
        max_tokens: Number((role.own && role.own.max_tokens) || 0),
      });
    };

    /* ---- per-scope agent / model setting editor ---- */
    const parseAgentModel = (value, items) => {
      const text = String(value || "");
      const found = items
        .slice()
        .sort((a, b) => b.value.length - a.value.length)
        .find((item) => text === item.value || text.startsWith(item.value + "/"));
      if (found) return { base: found.value, extra: text === found.value ? "" : text.slice(found.value.length + 1) };
      return { base: text, extra: "" };
    };

    const parseDirect = (value, items) => {
      const text = String(value || "");
      const found = items
        .slice()
        .sort((a, b) => b.value.length - a.value.length)
        .find((item) => text === item.value || text.startsWith(item.value + "/"));
      if (found) return { base: found.value, extra: text === found.value ? "" : text.slice(found.value.length + 1) };
      const slash = text.indexOf("/");
      return slash >= 0 ? { base: text.slice(0, slash), extra: text.slice(slash + 1) } : { base: text, extra: "" };
    };

    const showSettingSheet = (item, opts) => {
      const scope = (opts && opts.scope) || "chat";
      const scopes = Array.isArray(st.scopes) && st.scopes.length ? st.scopes : SCOPES;
      const value = opts && opts.value !== undefined ? opts.value : ((item.scopes && item.scopes[scope]) || "");
      const global = item.global || "";
      const setValue = (next) => showSettingSheet(item, { scope, value: next });
      const scopeControl = kit.selectControl(
        "agent-setting-scope-" + item.key,
        scope,
        scopes.map((option) => ({ value: option, label: t("scope_" + option) })),
        (next) => {
          haptic("pick");
          showSettingSheet(item, { scope: next });
        },
      );

      let control;
      if (item.key === "agent") {
        const items = agentItems();
        const current = items.find((entry) => entry.value === value);
        control = pickRow(
          t("agents_value"),
          current ? current.name : (value || t("agents_not_chosen")),
          current ? current.sub : (global ? t("agents_global_default", { value: global }) : t("agents_pick_agent_note")),
          () => openChoicePicker({
            sheets, kit, t,
            title: t("agents_pick_agent"),
            note: t("agents_pick_agent_note"),
            items: modelChoicesFor(items, [value, global]),
            selected: value,
            onPick: (picked) => setValue(picked),
            onCancel: () => showSettingSheet(item, { scope, value }),
          }),
        );
      } else if (item.key === "agent_model") {
        const items = opencodeModelItems();
        const parsed = parseAgentModel(value, items);
        const current = items.find((entry) => entry.value === parsed.base);
        const variants = variantsForModel(items, parsed.base);
        control = [
          pickRow(
            t("agents_value"),
            current ? current.name + (parsed.extra ? " · " + parsed.extra : "") : (parsed.base || t("agents_not_chosen")),
            current ? current.sub : (global ? t("agents_global_default", { value: global }) : t("agents_pick_model_note")),
            () => openChoicePicker({
              sheets, kit, t,
              title: t("agents_pick_model"),
              note: t("agents_pick_model_note"),
              items: modelChoicesFor(items, [parsed.base, global]),
              selected: parsed.base,
              onPick: (picked) => setValue(picked),
              onCancel: () => showSettingSheet(item, { scope, value }),
            }),
          ),
          variants.length
            ? h("div", { class: "agent-block" },
              h("div", { class: "pick-label" }, t("agent_variant")),
              choiceGrid([""].concat(variants), parsed.extra, (variant) => {
                if (!parsed.base) {
                  haptic("bad");
                  toast(t("agents_pick_first"));
                  return;
                }
                setValue(parsed.base + (variant ? "/" + variant : ""));
              }))
            : null,
        ];
      } else {
        const items = directModelItems();
        const parsed = parseDirect(value, items);
        const current = items.find((entry) => entry.value === parsed.base);
        const variants = variantsForModel(items, parsed.base);
        const efforts = EFFORTS.filter((effort) => effort !== "");
        variants.forEach((variant) => {
          if (variant && !efforts.includes(variant)) efforts.push(variant);
        });
        control = [
          pickRow(
            t("agents_value"),
            current ? current.name + (parsed.extra ? " · " + parsed.extra : "") : (parsed.base || t("agents_not_chosen")),
            current ? current.sub : (global ? t("agents_global_default", { value: global }) : t("agents_pick_direct_note")),
            () => openChoicePicker({
              sheets, kit, t,
              title: t("agents_pick_direct"),
              note: t("agents_pick_direct_note"),
              items: modelChoicesFor(items, [parsed.base, String(global).split("/")[0]]),
              selected: parsed.base,
              onPick: (picked) => setValue(picked),
              onCancel: () => showSettingSheet(item, { scope, value }),
            }),
          ),
          h("div", { class: "agent-block" },
            h("div", { class: "pick-label" }, t("agents_effort")),
            choiceGrid([""].concat(efforts), parsed.extra, (effort) => {
              if (!parsed.base) {
                haptic("bad");
                toast(t("agents_pick_first"));
                return;
              }
              setValue(parsed.base + (effort ? "/" + effort : ""));
            })),
        ];
      }

      const save = async () => {
        if (!value) {
          haptic("bad");
          toast(t("agents_pick_first"));
          return;
        }
        const body = await run("agents.set", { key: item.key, value, scope });
        if (body.ok) sheets.close(true);
      };
      const reset = async () => {
        if (await confirm(t("sure_setting_reset"), t("reset"), t("scope_" + scope))) {
          const body = await run("agents.reset", { key: item.key, scope });
          if (body.ok) sheets.close(true);
        }
      };
      const hasScoped = item.scopes && (item.scopes.chat || item.scopes.channel || item.scopes.user);
      sheets.open(t("agents_setting_title", { name: t("setting_" + item.key) }), [
        h("p", { class: "kv-line" }, t("agents_source_line", {
          source: item.source,
          global: global || t("setting_empty"),
        })),
        h("div", { class: "agent-form" },
          h("div", { class: "agent-block" },
            h("div", { class: "pick-label" }, t("agents_scope")),
            scopeControl),
          h("div", { class: "agent-block" }, control),
          h("p", { class: "agent-help" }, t("agents_scope_hint"))),
        h("div", { class: "btns" },
          kit.button(t("close"), () => sheets.close()),
          hasScoped ? kit.button(t("reset"), reset, "danger") : null,
          kit.button(t("save"), save, "primary")),
      ]);
    };

    const summaryValue = (item) => {
      if (!item.value) return t("agents_auto_value");
      if (item.key === "agent") {
        const found = agentItems().find((entry) => entry.value === item.value);
        return found ? found.name : item.value;
      }
      if (item.key === "agent_model") {
        const items = opencodeModelItems();
        const parsed = parseAgentModel(item.value, items);
        const found = items.find((entry) => entry.value === parsed.base);
        return found ? found.name + (parsed.extra ? " · " + parsed.extra : "") : item.value;
      }
      const items = directModelItems();
      const parsed = parseDirect(item.value, items);
      const found = items.find((entry) => entry.value === parsed.base);
      return found ? found.name + (parsed.extra ? " · " + parsed.extra : "") : item.value;
    };

    const settingsCard = !st.available
      ? h("section", { class: "card" },
        h("h2", null, t("agents_settings")),
        h("p", { class: "muted" }, t("agents_settings_off")))
      : h("section", { class: "card" },
        h("h2", null, t("agents_work_config")),
        h("div", { class: "callout " + (st.effect === "after_current" ? "warn" : "info"), style: "margin-bottom:10px" },
          icon("alert"),
          h("p", null, t("agents_effect_" + (st.effect || "next_use")))),
        (st.items || []).map((item) => pickRow(
          t("setting_" + item.key),
          summaryValue(item),
          t("agents_source_line", { source: item.source, global: item.global || t("setting_empty") }),
          () => showSettingSheet(item),
          h("span", { class: "pill " + (item.inherited ? "gray" : "blue") },
            t(item.inherited ? "inherit_pill" : "own_pill")),
        )));

    const rolesCard = !d.management
      ? h("section", { class: "card" },
        h("h2", null, t("agents_matrix")),
        h("p", { class: "muted" }, t("agents_management_off")))
      : (() => {
        const main = roles.filter((role) => MAIN_ROLES.includes(role.role));
        const extra = roles.filter((role) => !MAIN_ROLES.includes(role.role) && EXTRA_ROLES.includes(role.role));
        const other = roles.filter((role) => !MAIN_ROLES.includes(role.role) && !EXTRA_ROLES.includes(role.role));
        const secondary = [...extra, ...other];
        const row = (role) => h("button", {
          type: "button",
          class: "role-row tap",
          onclick: () => {
            haptic();
            openRoleSheet(role);
          },
        },
          h("span", { class: "role-main" },
            h("span", { class: "role-name" },
              h("span", { class: "dot" + (role.ready ? " ready" : "") }),
              roleTitle(role)),
            h("span", { class: "role-meta" },
              h("span", null, modelName(role.model)),
              role.effort ? h("span", { class: "agent-id" }, role.effort) : null)),
          h("span", { class: "role-chev" }, icon("chevron")));
        const shown = rolesExpanded ? [...main, ...secondary] : main;
        return h("section", { class: "card" },
          h("div", { class: "between", style: "margin-bottom:10px" },
            h("h2", { style: "margin-bottom:0" }, t("agents_roles")),
            h("span", { class: "pill gray" }, t("agents_roles_count", { n: roles.length }))),
          roles.length
            ? [
              shown.map(row),
              secondary.length
                ? h("div", { class: "btns", style: "margin-top:10px" },
                  kit.smallButton(
                    rolesExpanded
                      ? t("agents_roles_less")
                      : t("agents_roles_more", { n: secondary.length }),
                    () => {
                      state.agentsRolesExpanded = !rolesExpanded;
                      draw("");
                    },
                    false,
                  ))
                : null,
            ]
            : h("p", { class: "muted" }, t("agents_no_roles")));
      })();

    const catalogCard = h("section", { class: "card" },
      h("h2", null, t("agents_catalog")),
      oc.available
        ? [
          h("div", { class: "catalog-summary" },
            h("div", { class: "catalog-stat" + (oc.agents_error ? " bad" : "") },
              h("span", null, t("agents_catalog_agents")),
              h("b", null, oc.agents_error ? "—" : String((oc.agents || []).length))),
            h("div", { class: "catalog-stat" + (oc.models_error ? " bad" : "") },
              h("span", null, t("agents_catalog_models")),
              h("b", null, oc.models_error && !directModels.length ? "—" : String(roleModels().length)))),
          oc.agents_error || oc.models_error ? h("p", { class: "muted", style: "margin-top:8px" }, t("agents_catalog_error")) : null,
          h("p", { class: "muted", style: "margin-top:8px" }, t("agents_catalog_summary")),
        ]
        : h("p", { class: "muted" }, t("agents_opencode_off")));

    const modelsSegment = [
      settingsCard,
      rolesCard,
      catalogCard,
    ];

    const providersSegment = [
      h("section", { class: "card" },
        h("div", { class: "between" },
          h("div", null,
            h("b", null, t("agents_paid")),
            h("div", { class: "sub muted" }, t("agents_paid_sub"))),
          h("button", {
            type: "button",
            class: "switch" + (d.paid_fallback ? " on" : ""),
            role: "switch",
            "aria-checked": d.paid_fallback ? "true" : "false",
            "aria-label": t("agents_paid"),
            onclick: async () => {
              haptic("medium");
              if (await confirm(t("sure_paid"), t("enable"), t("agents_paid_sub"))) {
                run("matrix.paid", { enabled: !d.paid_fallback });
              }
            },
          }))),
      providers.length
        ? providers.map((provider) => h("section", { class: "card" },
          h("div", { class: "between" },
            h("div", null,
              h("b", null, providerLabel(provider.id)),
              h("div", { class: "sub muted" }, t("agents_provider_line", {
                kind: provider.kind || "—",
                models: provider.models || 0,
                billing: t("billing_" + (provider.billing || "paid")),
              }))),
            h("span", { class: "pill " + (provider.enabled && provider.ready ? "green" : "gray") },
              t(provider.enabled ? (provider.ready ? "agents_ready" : "agents_not_ready") : "agents_provider_off"))),
          h("div", { class: "between", style: "margin-top:10px" },
            h("div", null,
              h("div", { class: "sub muted" }, provider.has_key ? t("agents_key_set") : t("agents_key_server"))),
            h("button", {
              type: "button",
              class: "switch" + (provider.enabled ? " on" : ""),
              role: "switch",
              "aria-checked": provider.enabled ? "true" : "false",
              "aria-label": provider.id,
              onclick: async () => {
                haptic("medium");
                if (await confirm(t("sure_provider"), t("change"), provider.id)) {
                  run("matrix.provider.toggle", { id: provider.id, enabled: !provider.enabled });
                }
              },
            })),
          h("div", { class: "agent-block", style: "margin-top:10px" },
            h("div", { class: "pick-label" }, t("agents_billing")),
            kit.selectControl(
              "provider-billing-" + provider.id,
              provider.billing || "paid",
              BILLINGS.map((value) => ({ value, label: t("billing_" + value) })),
              async (value) => {
                if (value === provider.billing) return;
                if (await confirm(t("sure_billing"), t("change"), provider.id)) {
                  run("matrix.provider.billing", { id: provider.id, billing: value });
                }
              },
            ))))
        : h("section", { class: "card" }, h("p", { class: "muted" }, t("agents_no_providers"))),
    ];

    const automationSegment = !d.management
      ? h("section", { class: "card" }, h("p", { class: "muted" }, t("agents_management_off")))
      : [
        h("section", { class: "card" },
          h("h2", null, t("agents_autonomy")),
          autonomy.available
            ? [
              h("div", { class: "pick-label" }, t("agents_level")),
              kit.segmented(
                (autonomy.levels || []).map((level) => [level, t("autonomy_" + level)]),
                autonomy.level,
                async (level) => {
                  if (level === autonomy.level) return;
                  if (await confirm(t("sure_autonomy"), t("change"), t("autonomy_" + level))) {
                    run("autonomy.level", { level });
                  }
                },
              ),
              h("p", { class: "muted", style: "margin-top:8px" }, t("agents_autonomy_hint")),
            ]
            : h("p", { class: "muted" }, t("agents_management_off"))),
        h("section", { class: "card" },
          h("h2", null, t("agents_limits")),
          limits.length
            ? limits.map((limit) => h("div", { class: "pick-row" },
              h("div", { class: "pick-main" },
                h("span", { class: "pick-label" }, t("limit_" + limit.name)),
                h("span", { class: "pick-value" }, String(limit.value)),
                h("span", { class: "pick-sub" }, t("agents_default_line", {
                  value: limit.default === undefined ? "—" : String(limit.default),
                }))),
              limit.changed ? h("span", { class: "pill orange" }, t("agents_changed")) : null,
              kit.smallButton(t("change"), () => openLimitSheet(limit), false)))
            : h("p", { class: "muted" }, t("agents_no_limits"))),
        h("section", { class: "card" },
          h("h2", null, t("agents_executor")),
          kit.selectControl(
            "autonomy-executor",
            executorOptions.includes(d.executor) ? d.executor : executorOptions[0],
            executorOptions.map((value) => ({ value, label: executorLabel(value) })),
            async (value) => {
              if (value === d.executor) return;
              if (await confirm(t("sure_executor"), t("change"), executorLabel(value))) {
                run("autonomy.executor", { value });
              }
            },
          ),
          h("p", { class: "muted", style: "margin-top:8px" }, t("agents_executor_hint"))),
      ];

    const openLimitSheet = (limit) => {
      const input = h("input", {
        type: "number",
        min: "0",
        step: "any",
        inputmode: "decimal",
      });
      input.value = limit.value === undefined || limit.value === null ? "" : String(limit.value);
      const save = async () => {
        const raw = input.value.trim();
        if (!raw) {
          input.focus();
          return;
        }
        const number = Number(raw);
        const value = Number.isFinite(number) ? number : raw;
        const body = await run("autonomy.limit", { name: limit.name, value });
        if (body.ok) sheets.close(true);
      };
      sheets.open(t("agents_limit_title", { name: t("limit_" + limit.name) }), [
        h("p", { class: "muted" }, t("agents_default_line", {
          value: limit.default === undefined ? "—" : String(limit.default),
        })),
        h("div", { class: "field", style: "margin-top:12px" }, input),
        h("div", { class: "btns" },
          kit.button(t("close"), () => sheets.close()),
          kit.button(t("save"), save, "primary")),
      ]);
      setTimeout(() => input.focus(), 60);
    };

    return [
      kit.head(t("tab_agents"), t("agents_sub"), kit.refreshButton(() => load(state.screen))),
      !d.available ? h("section", { class: "card" }, h("p", { class: "muted" }, t("agents_off"))) : null,
      kit.segmented([
        ["models", t("agents_seg_models")],
        ["providers", t("agents_seg_providers")],
        ["automation", t("agents_seg_automation")],
      ], segment, (value) => {
        state.agentsSegment = value;
        draw("");
      }),
      ...(segment === "models" ? modelsSegment : segment === "providers" ? providersSegment : automationSegment),
    ];
  };
}
