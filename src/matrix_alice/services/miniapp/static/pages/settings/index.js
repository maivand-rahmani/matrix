const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

export function createSettingsPage({
  t,
  h,
  icon,
  haptic,
  state,
  draw,
  run,
  show,
  addSheet,
  call,
  toast,
  sheets,
  confirm,
  kit,
}) {
  return function renderSettings(d) {
    const rawCall = async (verb, args) => {
      try {
        const body = await call(state.screen, verb, args || {});
        if (body && body.ok === false) {
          haptic("bad");
          toast(body.text || t(body.say || "failed"));
        }
        return body || { ok: false };
      } catch (error) {
        haptic("bad");
        const message = error && error.message;
        if (["auth", "expired", "owner"].includes(message)) toast(t("err_" + message));
        else toast(message === "net" ? t("err_net") : t("err_failed"));
        return { ok: false };
      }
    };
    const choose = (title, verb, block, prefix) => h("section", { class: "card" },
      h("h2", null, title),
      kit.segmented(block.options.map((o) => [o, t(prefix + o)]), block.value, (value) => run(verb, { value }, { quiet: true })));
    const toggleRow = (label, sub, on, onclick) => h("div", { class: "between", style: "margin-top:10px" },
      h("div", null,
        h("b", null, label),
        sub ? h("div", { class: "sub muted" }, sub) : null),
      h("button", {
        type: "button",
        class: "switch" + (on ? " on" : ""),
        role: "switch",
        "aria-checked": on ? "true" : "false",
        "aria-label": label,
        onclick: () => {
          haptic("medium");
          onclick();
        },
      }));
    const openQuietSheet = (verb, start, end) => {
      const startInput = h("input", { type: "text", placeholder: "23:00", maxlength: 5, autocomplete: "off" });
      const endInput = h("input", { type: "text", placeholder: "08:00", maxlength: 5, autocomplete: "off" });
      startInput.value = start || "";
      endInput.value = end || "";
      const save = async () => {
        const a = startInput.value.trim(), b = endInput.value.trim();
        if ((a && !HHMM.test(a)) || (b && !HHMM.test(b)) || (!!a !== !!b)) {
          (!HHMM.test(a) ? startInput : endInput).focus();
          return;
        }
        const args = verb === "notify.quiet" ? { start: a, end: b } : { key: "quiet_hours", start: a, end: b };
        const body = await run(verb, args);
        if (body.ok) sheets.close(true);
      };
      sheets.open(t("quiet_hours"), [
        h("p", { class: "muted" }, t("quiet_hours_hint")),
        h("div", { class: "agent-form" },
          h("div", { class: "agent-block" },
            h("div", { class: "agent-label" }, t("quiet_from")), startInput),
          h("div", { class: "agent-block" },
            h("div", { class: "agent-label" }, t("quiet_to")), endInput)),
        h("div", { class: "btns" },
          kit.button(t("cancel"), () => sheets.close()),
          kit.button(t("save"), save, "primary")),
      ]);
    };
    const openLinkSheet = async () => {
      const body = await rawCall("profile.link", {});
      if (!body.ok) return;
      const input = h("input", {
        type: "text",
        placeholder: t("profile_code_ph"),
        maxlength: 40,
        autocomplete: "off",
        enterkeyhint: "done",
      });
      const submit = async () => {
        const code = input.value.trim();
        if (!code) {
          input.focus();
          return;
        }
        const linked = await run("profile.link", { code });
        if (linked.ok) sheets.close(true);
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") submit();
      });
      sheets.open(t("profile_link_title"), [
        h("p", null, t("profile_link_intro")),
        body.code ? h("div", { class: "code", style: "margin-top:8px" }, body.code) : null,
        body.url ? h("p", { class: "muted pre", style: "margin-top:8px" }, body.url) : null,
        h("div", { class: "field", style: "margin-top:10px" }, input),
        h("div", { class: "btns" },
          kit.button(t("cancel"), () => sheets.close()),
          kit.button(t("profile_link_action"), submit, "primary")),
      ]);
      setTimeout(() => input.focus(), 60);
    };

    const settingValue = (item) => {
      if (item.value) return item.value;
      if (["agent", "agent_model", "direct_model"].includes(item.key)) return t("agents_auto_value");
      return t("setting_empty");
    };
    const settingsBlock = d.settings && d.settings.available
      ? h("section", { class: "card" },
        h("h2", null, t("effective_settings")),
        (d.settings.items || []).map((item) => h("div", { class: "info-row" },
          h("div", { class: "between" },
            h("b", null, t("setting_" + item.key)),
            h("span", { class: "pill " + (item.inherited ? "gray" : "blue") },
              t(item.inherited ? "inherit_pill" : "own_pill"))),
          h("code", { class: "agent-id" }, settingValue(item)),
          h("div", { class: "sub muted" }, t("settings_source_line", { source: item.source })))))
      : null;

    const notifications = d.notifications || { available: false };
    const notificationsBlock = notifications.available
      ? h("section", { class: "card" },
        h("h2", null, t("notifications")),
        toggleRow(t("notifications_enabled"), notifications.muted_until
          ? t("muted_until", { when: notifications.muted_until })
          : t("notifications_enabled_sub"), notifications.enabled,
          () => run("notify.set", { enabled: !notifications.enabled })),
        h("div", { class: "between", style: "margin-top:10px" },
          h("div", null,
            h("b", null, t("quiet_hours")),
            h("div", { class: "sub muted" },
              notifications.quiet_start && notifications.quiet_end
                ? notifications.quiet_start + "–" + notifications.quiet_end
                : t("quiet_hours_off"))),
          kit.smallButton(t("change"), () => openQuietSheet("notify.quiet", notifications.quiet_start, notifications.quiet_end), false)))
      : d.notifications ? h("section", { class: "card" },
        h("h2", null, t("notifications")),
        h("p", { class: "muted" }, t("notifications_off"))) : null;

    const prefs = d.preferences || { available: false };
    const preferencesBlock = prefs.available
      ? h("section", { class: "card" },
        h("h2", null, t("preferences")),
        h("div", { class: "agent-label" }, t("pref_response_style")),
        kit.segmented([["short", t("style_short")], ["normal", t("style_normal")], ["detailed", t("style_detailed")]],
          prefs.response_style || "normal",
          (value) => run("pref.set", { key: "response_style", value }, { quiet: true })),
        toggleRow(t("pref_avoid_tech"), null, prefs.avoid_tech,
          () => run("pref.set", { key: "avoid_tech", value: !prefs.avoid_tech })),
        toggleRow(t("pref_prefer_telegram"), null, prefs.prefer_telegram,
          () => run("pref.set", { key: "prefer_telegram", value: !prefs.prefer_telegram })),
        toggleRow(t("pref_quiet"), null, prefs.quiet,
          () => run("pref.set", { key: "quiet", value: !prefs.quiet })),
        h("div", { class: "between", style: "margin-top:10px" },
          h("div", null,
            h("b", null, t("quiet_hours")),
            h("div", { class: "sub muted" },
              prefs.quiet_start && prefs.quiet_end
                ? prefs.quiet_start + "–" + prefs.quiet_end
                : t("quiet_hours_off"))),
          kit.smallButton(t("change"), () => openQuietSheet("pref.set", prefs.quiet_start, prefs.quiet_end), false)),
        h("div", { class: "between", style: "margin-top:10px" },
          h("div", null,
            h("b", null, t("pref_timezone")),
            h("div", { class: "sub muted" }, prefs.timezone || t("timezone_default"))),
          kit.smallButton(t("change"), () => {
            const input = h("input", { type: "text", placeholder: "Europe/Moscow", maxlength: 80, autocomplete: "off" });
            input.value = prefs.timezone || "";
            const save = async () => {
              const body = await run("pref.set", { key: "timezone", value: input.value.trim() });
              if (body.ok) sheets.close(true);
            };
            sheets.open(t("pref_timezone"), [
              h("p", { class: "muted" }, t("timezone_hint")),
              h("div", { class: "field", style: "margin-top:10px" }, input),
              h("div", { class: "btns" },
                kit.button(t("cancel"), () => sheets.close()),
                kit.button(t("save"), save, "primary")),
            ]);
            setTimeout(() => input.focus(), 60);
          }, false)))
      : d.preferences ? h("section", { class: "card" },
        h("h2", null, t("preferences")),
        h("p", { class: "muted" }, t("preferences_off"))) : null;

    const profile = d.profile;
    const profileBlock = profile
      ? h("section", { class: "card" },
        h("h2", null, t("profile")),
        h("div", { class: "info-row" },
          h("div", { class: "between" },
            h("b", null, profile.user_id || "—"),
            h("span", { class: "pill " + (profile.linked ? "green" : "gray") },
              t(profile.linked ? "profile_linked_state" : "profile_not_linked"))),
          h("div", { class: "sub muted" }, t("profile_identity_line", {
            canonical: profile.canonical_id || "—",
            role: profile.role || "—",
          })),
          h("div", { class: "sub muted" }, t("profile_surface_line", {
            surface: profile.surface || "—",
            timezone: profile.timezone || "—",
          })),
          h("div", { class: "sub muted" }, t("profile_chat_line", { chat: profile.chat_id || "—" })),
          profile.channels && profile.channels.length
            ? h("div", { class: "sub muted" }, t("profile_channels_line", { list: profile.channels.join(", ") }))
            : null,
          profile.description ? h("div", { class: "sub pre" }, profile.description) : null,
          !profile.identity_available
            ? h("p", { class: "muted", style: "margin-top:8px" }, t("profile_identity_off"))
            : h("div", { class: "btns", style: "margin-top:10px" },
              profile.linked
                ? kit.smallButton(t("profile_unlink"), async () => {
                  if (await confirm(t("sure_unlink"), t("profile_unlink"))) {
                    run("profile.unlink", {});
                  }
                }, false)
                : kit.smallButton(t("profile_link"), openLinkSheet, true))))
      : null;

    const integrations = Array.isArray(d.integrations) ? d.integrations : [];
    const integrationsBlock = integrations.length
      ? h("section", { class: "card" },
        h("h2", null, t("integrations")),
        h("div", { class: "info-list" }, integrations.map((item) => h("div", { class: "between integration-row" },
          h("span", null, t("int_" + item.id)),
          h("span", { class: "pill " + (item.ready ? "green" : "gray") },
            t(item.ready ? "integration_ready" : "integration_off"))))))
      : null;

    const segment = ["general", "behavior", "profile"].includes(state.settingsSegment)
      ? state.settingsSegment
      : "general";
    const general = [
      d.voice ? choose(t("voice"), "settings.voice", d.voice, "voice_") : null,
      choose(t("style"), "settings.style", d.style, "style_"),
      d.weather ? h("section", { class: "card flush" },
        kit.linkRow("pin", "blue", t("city"), d.city || "?", () => addSheet("city"))) : null,
      h("section", { class: "card" },
        h("h2", null, t("keyboard")),
        h("div", { class: "btns" },
          kit.button(t("hide"), () => run("settings.keyboard", { value: "off" })),
          kit.button(t("show"), () => run("settings.keyboard", { value: "on" })))),
      h("section", { class: "card" }, kit.button(t("new_chat"), () => run("settings.new"), "wide primary")),
      settingsBlock,
    ];
    const behavior = [notificationsBlock, preferencesBlock];
    const profileTab = [
      profileBlock,
      integrationsBlock,
      h("section", { class: "card flush" },
        kit.linkRow("memory", "violet", t("memory"), null, () => show("memory"))),
    ];
    const body = segment === "general" ? general : segment === "behavior" ? behavior : profileTab;
    return [
      kit.head(t("settings")),
      kit.segmented([
        ["general", t("settings_seg_general")],
        ["behavior", t("settings_seg_behavior")],
        ["profile", t("settings_seg_profile")],
      ], segment, (value) => {
        state.settingsSegment = value;
        draw("");
      }),
      ...body,
    ];
  };
}
