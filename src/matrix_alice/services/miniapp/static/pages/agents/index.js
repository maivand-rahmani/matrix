const EFFORTS = ["", "none", "minimal", "low", "medium", "high", "xhigh", "max"];
const BILLINGS = ["subscription", "paid", "local", "free"];
const SCOPES = ["chat", "channel", "user"];

export function createAgentsPage({
  t,
  h,
  icon,
  haptic,
  state,
  run,
  load,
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
  const displayValue = (key, value) => {
    if (value) return value;
    if (["agent", "agent_model", "direct_model"].includes(key)) return t("agents_auto_value");
    return t("setting_empty");
  };
  const executorLabel = (value) => {
    if (value === "opencode") return t("executor_opencode");
    if (String(value).startsWith("node:")) return t("executor_node", { name: String(value).slice(5) });
    if (String(value).startsWith("ext:")) return t("executor_ext", { name: String(value).slice(4) });
    return value;
  };

  return function renderAgents(d) {
    const oc = d.opencode || { available: false, agents: [], models: [], agents_error: false, models_error: false };
    const st = d.settings || { available: false, items: [], scopes: SCOPES, effect: "next_use" };
    const roles = Array.isArray(d.roles) ? d.roles : [];
    const providers = Array.isArray(d.providers) ? d.providers : [];
    const limits = Array.isArray(d.limits) ? d.limits : [];
    const autonomy = d.autonomy || { level: "", levels: [], available: false };
    const executorOptions = Array.isArray(d.executor_options) && d.executor_options.length
      ? d.executor_options
      : ["opencode"];

    const openSettingSheet = (item) => {
      const scopes = Array.isArray(st.scopes) && st.scopes.length ? st.scopes : SCOPES;
      const scopeControl = kit.selectControl(
        "agent-setting-scope-" + item.key,
        scopes.includes("chat") ? "chat" : scopes[0],
        scopes.map((scope) => ({ value: scope, label: t("scope_" + scope) })),
        () => {},
      );
      const valueInput = h("input", {
        type: "text",
        placeholder: item.global || (item.key === "agent" && oc.agents[0] ? oc.agents[0].id : "")
          || (oc.models[0] ? oc.models[0].key : t("setting_empty")),
        maxlength: 200,
        autocomplete: "off",
      });
      valueInput.value = item.scopes.chat || "";
      const scopeSelect = () => scopeControl.querySelector("select");
      scopeSelect().addEventListener("change", () => {
        const scope = scopeSelect().value;
        valueInput.value = (item.scopes && item.scopes[scope]) || "";
        haptic("pick");
      });
      const save = async () => {
        const value = valueInput.value.trim();
        if (!value) {
          valueInput.focus();
          return;
        }
        const body = await run("agents.set", {
          key: item.key,
          value,
          scope: scopeSelect().value || "chat",
        });
        if (body.ok) sheets.close(true);
      };
      const reset = async () => {
        const scope = scopeSelect().value || "chat";
        if (await confirm(t("sure_setting_reset"), t("reset"), t("scope_" + scope))) {
          const body = await run("agents.reset", { key: item.key, scope });
          if (body.ok) sheets.close(true);
        }
      };
      sheets.open(t("agents_setting_title", { name: t("setting_" + item.key) }), [
        h("p", { class: "muted pre" },
          t("agents_source_line", { source: item.source, global: item.global || t("setting_empty") })),
        h("div", { class: "agent-form" },
          h("div", { class: "agent-block" },
            h("div", { class: "agent-label" }, t("agents_scope")),
            scopeControl),
          h("div", { class: "agent-block" },
            h("div", { class: "agent-label" }, t("agents_value")),
            valueInput),
          h("p", { class: "agent-help" }, t("agents_value_hint"))),
        h("div", { class: "btns" },
          kit.button(t("close"), () => sheets.close()),
          item.scopes && (item.scopes.chat || item.scopes.channel || item.scopes.user)
            ? kit.button(t("reset"), reset, "danger")
            : null,
          kit.button(t("save"), save, "primary")),
      ]);
      setTimeout(() => valueInput.focus(), 60);
    };

    const openRoleSheet = (role) => {
      const own = role.own || {};
      const modelInput = h("input", {
        type: "text",
        placeholder: role.model || "provider/model",
        maxlength: 200,
        autocomplete: "off",
      });
      modelInput.value = own.model || "";
      const effortControl = kit.selectControl(
        "role-effort-" + role.role,
        EFFORTS.includes(own.effort || "") ? (own.effort || "") : "",
        EFFORTS.map((value) => ({ value, label: value ? value : t("agents_inherit") })),
        () => {},
      );
      const fallbackInput = h("input", {
        type: "text",
        placeholder: (role.fallback || []).join(", ") || t("agents_fallback_ph"),
        maxlength: 500,
        autocomplete: "off",
      });
      const maxTokens = h("input", {
        type: "number",
        min: "1",
        max: "2000000",
        step: "1",
        placeholder: t("agents_max_tokens_ph"),
      });
      maxTokens.value = own.max_tokens ? String(own.max_tokens) : "";
      const field = (label, control) => h("div", { class: "agent-block" },
        h("div", { class: "agent-label" }, label), control);
      const save = async () => {
        const args = {
          role: role.role,
          effort: effortControl.querySelector("select").value || "",
        };
        const fallback = fallbackInput.value.trim();
        if (fallback) args.fallback = fallback;
        const model = modelInput.value.trim();
        if (model) args.model = model;
        const rawTokens = maxTokens.value.trim();
        if (rawTokens) {
          const number = Number(rawTokens);
          if (!Number.isFinite(number) || number <= 0) {
            maxTokens.focus();
            return;
          }
          args.max_tokens = Math.floor(number);
        }
        const body = await run("matrix.role.set", args);
        if (body.ok) sheets.close(true);
      };
      sheets.open(t("agents_role_title", { name: roleTitle(role) }), [
        h("p", { class: "muted pre" },
          t("agents_effective_line", {
            model: role.model || t("agents_auto_value"),
            effort: role.effort || "—",
            fallback: (role.fallback || []).join(", ") || "—",
          })),
        h("div", { class: "agent-form" },
          field(t("agent_model"), modelInput),
          field(t("agents_effort"), effortControl),
          field(t("agents_fallback"), fallbackInput),
          h("p", { class: "agent-help" }, t("agents_fallback_hint")),
          field(t("agents_max_tokens"), maxTokens)),
        h("div", { class: "btns" },
          kit.button(t("close"), () => sheets.close()),
          kit.button(t("save"), save, "primary")),
      ]);
      setTimeout(() => modelInput.focus(), 60);
    };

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
        h("div", { class: "field" }, input),
        h("div", { class: "btns" },
          kit.button(t("close"), () => sheets.close()),
          kit.button(t("save"), save, "primary")),
      ]);
      setTimeout(() => input.focus(), 60);
    };

    const catalogBlock = !oc.available
      ? h("section", { class: "card" },
        h("h2", null, t("agents_opencode")),
        h("p", { class: "muted" }, t("agents_opencode_off")))
      : h("section", { class: "card" },
        h("h2", null, t("agents_opencode")),
        oc.agents_error ? h("p", { class: "muted" }, t("agents_catalog_error")) : null,
        oc.agents && oc.agents.length
          ? h("div", { class: "info-list" }, oc.agents.map((agent) => h("div", { class: "info-row" },
            h("div", { class: "main" },
              h("b", null, agent.name || agent.id),
              h("code", { class: "agent-id" }, agent.id),
              agent.description ? h("div", { class: "sub muted pre" }, agent.description) : null))))
          : (!oc.agents_error ? h("p", { class: "muted" }, t("agents_no_agents")) : null),
        h("div", { class: "section" }, t("agents_models")),
        oc.models_error ? h("p", { class: "muted" }, t("agents_catalog_error")) : null,
        oc.models && oc.models.length
          ? h("div", { class: "info-list" }, oc.models.map((model) => h("div", { class: "info-row" },
            h("div", { class: "main" },
              h("b", null, model.name || model.key),
              h("code", { class: "agent-id" }, model.key),
              model.variants && model.variants.length
                ? h("div", { class: "sub muted" }, t("agents_variants", { list: model.variants.join(", ") }))
                : null))))
          : (!oc.models_error ? h("p", { class: "muted" }, t("agents_no_models")) : null));

    const settingsBlock = !st.available
      ? h("section", { class: "card" },
        h("h2", null, t("agents_settings")),
        h("p", { class: "muted" }, t("agents_settings_off")))
      : h("section", { class: "card" },
        h("h2", null, t("agents_settings")),
        h("p", { class: "muted" }, t("agents_surface", { surface: st.surface || "—" })),
        h("div", { class: "callout " + (st.effect === "after_current" ? "warn" : "info"), style: "margin-bottom:10px" },
          icon("alert"),
          h("p", null, t("agents_effect_" + (st.effect || "next_use")))),
        h("div", { class: "info-list" }, (st.items || []).map((item) => h("div", { class: "info-row" },
          h("div", { class: "between" },
            h("b", null, t("setting_" + item.key)),
            h("span", { class: "pill " + (item.inherited ? "gray" : "blue") },
              t(item.inherited ? "inherit_pill" : "own_pill"))),
          h("code", { class: "agent-id" }, displayValue(item.key, item.value)),
          h("div", { class: "sub muted" },
            t("agents_source_line", { source: item.source, global: item.global || t("setting_empty") })),
          h("div", { class: "sub muted" },
            t("agents_scopes_line", {
              chat: (item.scopes && item.scopes.chat) || "—",
              channel: (item.scopes && item.scopes.channel) || "—",
              user: (item.scopes && item.scopes.user) || "—",
            })),
          h("div", { class: "btns", style: "margin-top:8px" },
            kit.smallButton(t("change"), () => openSettingSheet(item), false))))));

    const rolesBlock = !d.management
      ? h("section", { class: "card" },
        h("h2", null, t("agents_matrix")),
        h("p", { class: "muted" }, t("agents_management_off")))
      : h("div", null,
        h("div", { class: "section" }, t("agents_roles")),
        roles.length
          ? roles.map((role) => h("section", { class: "card" },
            h("div", { class: "between" },
              h("div", null,
                h("b", null, roleTitle(role)),
                h("code", { class: "agent-id", style: "margin-left:6px" }, role.role)),
              h("span", { class: "pill " + (role.ready ? "green" : "gray") },
                t(role.ready ? "agents_ready" : "agents_not_ready"))),
            h("div", { class: "sub muted pre", style: "margin-top:8px" },
              t("agents_effective_line", {
                model: role.model || t("agents_auto_value"),
                effort: role.effort || "—",
                fallback: (role.fallback || []).join(", ") || "—",
              })),
            role.own && Object.keys(role.own).length
              ? h("code", { class: "agent-id", style: "margin-top:8px;display:inline-block" },
                t("agents_own_line", {
                  model: role.own.model || "—",
                  effort: role.own.effort || "—",
                  max_tokens: role.own.max_tokens || "—",
                }))
              : null,
            h("div", { class: "btns", style: "margin-top:10px" },
              kit.smallButton(t("edit"), () => openRoleSheet(role), false),
              kit.smallButton(t("reset"), async () => {
                if (await confirm(t("sure_role_reset"), t("reset"), roleTitle(role))) {
                  run("matrix.role.reset", { role: role.role });
                }
              }, false))))
          : h("section", { class: "card" }, h("p", { class: "muted" }, t("agents_no_roles"))),

        h("div", { class: "section" }, t("agents_providers")),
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
                h("b", null, provider.id),
                h("div", { class: "sub muted" },
                  t("agents_provider_line", {
                    kind: provider.kind || "—",
                    models: provider.models || 0,
                    billing: t("billing_" + (provider.billing || "paid")),
                  }))),
              h("span", { class: "pill " + (provider.enabled && provider.ready ? "green" : "gray") },
                t(provider.enabled ? (provider.ready ? "agents_ready" : "agents_not_ready") : "agents_off"))),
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
              h("div", { class: "agent-label" }, t("agents_billing")),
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

        h("div", { class: "section" }, t("agents_autonomy")),
        h("section", { class: "card" },
          autonomy.available
            ? [
              h("div", { class: "agent-label" }, t("agents_level")),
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

        h("div", { class: "section" }, t("agents_limits")),
        limits.length
          ? limits.map((limit) => h("div", { class: "card" },
            h("div", { class: "between" },
              h("div", null,
                h("b", null, t("limit_" + limit.name)),
                h("div", { class: "sub muted" }, t("agents_default_line", {
                  value: limit.default === undefined ? "—" : String(limit.default),
                }))),
              h("div", { class: "between" },
                limit.changed ? h("span", { class: "pill orange" }, t("agents_changed")) : null,
                h("span", { class: "stat", style: "font-size:18px" }, String(limit.value)))),
            h("div", { style: "margin-top:8px" }, kit.smallButton(t("change"), () => openLimitSheet(limit), false))))
          : h("section", { class: "card" }, h("p", { class: "muted" }, t("agents_no_limits"))),

        h("div", { class: "section" }, t("agents_executor")),
        h("section", { class: "card" },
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
          h("p", { class: "muted", style: "margin-top:8px" }, t("agents_executor_hint"))));

    return [
      kit.head(t("tab_agents"), t("agents_sub"), kit.refreshButton(() => load(state.screen))),
      !d.available ? h("section", { class: "card" }, h("p", { class: "muted" }, t("agents_off"))) : null,
      catalogBlock,
      settingsBlock,
      rolesBlock,
    ];
  };
}
