export function createSystemPage({
  t,
  h,
  icon,
  haptic,
  state,
  load,
  draw,
  run,
  show,
  call,
  toast,
  sheets,
  confirm,
  kit,
}) {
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

  return function renderSystem(d) {
    const segment = ["overview", "usage", "journal", "devices"].includes(state.systemSegment)
      ? state.systemSegment
      : "overview";
    const health = d.health || {};
    const problems = Array.isArray(health.problems) ? health.problems : [];
    const known = !!health.known;
    const bad = problems.length > 0;
    const color = (value, limit) => (value >= limit ? "var(--danger)" : value >= limit - 15 ? "var(--orange)" : "var(--green)");
    const gauge = (label, value, limit) => value === null || value === undefined ? null : h("div", { class: "card" },
      kit.ring(value, value + "%", color(value, limit), 96),
      h("div", { class: "muted" }, label));
    const fact = (label, value) => value === null || value === undefined ? null : h("div", { class: "card" },
      h("h2", null, label),
      h("div", { class: "stat" }, value));
    const watch = health.watch || { available: false };
    const healthBlock = [
      h("div", { class: "hero " + (bad ? "sk-bad" : known ? "sk-ok" : "sk-cloud") },
        h("div", { class: "title" }, !known ? t("no_data") : bad ? t("bad_title") : t("ok_title")),
        bad ? h("div", { class: "small", style: "margin-top:4px" }, problems.map((p) => t("p_" + p)).join(", ")) : null,
        health.uptime ? h("div", { class: "small", style: "margin-top:4px" }, t("up", { t: health.uptime })) : null),
      h("div", { class: "gauges" }, gauge(t("disk"), health.disk, 85), gauge(t("ram"), health.memory, 90)),
      h("div", { class: "grid2" },
        fact(t("load"), health.load === null || health.load === undefined ? null : Number(health.load).toFixed(2)),
        fact(t("units"), health.failed_units),
        fact(t("cert"), health.cert === null || health.cert === undefined ? null : health.cert + " " + t("days"))),
      h("section", { class: "card" },
        h("div", { class: "between" },
          h("div", null,
            h("b", null, t("watch")),
            h("div", { class: "muted" }, !watch.available ? t("watch_off") : (watch.paused ? t("watch_paused") : t("watch_on")) + (watch.last ? " · " + t("watch_last", { t: watch.last }) : ""))),
          watch.available ? h("button", {
            type: "button",
            class: "switch" + (watch.paused ? "" : " on"),
            role: "switch",
            "aria-checked": watch.paused ? "false" : "true",
            "aria-label": t("watch"),
            onclick: (e) => {
              haptic("medium");
              e.currentTarget.classList.toggle("on");
              run(watch.paused ? "watch.resume" : "watch.pause", {}, { quiet: true });
            },
          }) : null),
        watch.problems && watch.problems.length
          ? watch.problems.map((text) => h("div", { class: "pill red", style: "margin-top:8px;white-space:normal" }, text))
          : null,
        watch.available ? h("div", { style: "margin-top:12px" }, kit.button(t("watch_now"), () => run("watch.now"), "wide")) : null),
      h("div", { style: "margin-bottom:12px" }, kit.button(t("server_details"), () => show("server"), "wide")),
    ];

    const speaker = d.speaker || { ready: false, rejected: false };
    const speakerBlock = h("section", { class: "card" },
      h("div", { class: "between" },
        h("div", null,
          h("b", null, t("station")),
          h("div", { class: "sub muted" }, speaker.ready ? t("speaker_ready") : t("speaker_off"))),
        h("span", { class: "pill " + (speaker.ready ? "green" : "gray") }, speaker.ready ? t("speaker_ready") : t("speaker_off"))),
      speaker.rejected ? h("div", { class: "callout warn", style: "margin-top:10px" }, icon("alert"),
        h("p", null, t("attention_speaker_sub"))) : null,
      h("div", { style: "margin-top:10px" }, kit.button(t("speaker_open"), () => show("speaker"), "wide")));

    const usage = d.usage || { days: 7, rows: [], totals: {} };
    const usageRows = Array.isArray(usage.rows) ? usage.rows : [];
    const totals = usage.totals || {};
    const usageBlock = h("section", { class: "card" },
      h("h2", null, t("usage_title", { days: usage.days || 7 })),
      usageRows.length
        ? h("div", { class: "info-list" }, usageRows.map((row) => h("div", { class: "info-row" },
          h("b", null, row.model || row.provider || "—"),
          h("div", { class: "sub muted" }, [
            row.provider,
            row.role,
            t("usage_calls", { n: row.calls || 0 }),
            (row.errors || 0) ? t("usage_errors", { n: row.errors }) : "",
          ].filter(Boolean).join(" · ")),
          h("div", { class: "sub muted" }, t("usage_tokens", {
            input: row.input_tokens || 0,
            output: row.output_tokens || 0,
          })),
          row.cost_usd === null || row.cost_usd === undefined
            ? null
            : h("div", { class: "sub muted" }, t("usage_cost", {
              cost: String(row.cost_usd),
              estimated: row.estimated ? " " + t("usage_estimated") : "",
            })))))
        : h("p", { class: "muted" }, t("usage_empty")),
      h("p", { class: "muted", style: "margin-top:10px" }, t("usage_totals", {
        tokens: totals.background_tokens || 0,
        cost: totals.cost_usd === undefined ? 0 : totals.cost_usd,
      })));

    const events = Array.isArray(d.events) ? d.events : [];
    const eventsBlock = h("section", { class: "card" },
      h("h2", null, t("events_title")),
      events.length
        ? h("div", { class: "info-list" }, events.map((event) => h("div", { class: "info-row" },
          h("div", { class: "between" },
            h("b", null, event.type || "—"),
            h("span", { class: "muted" }, event.when || "")),
          h("div", { class: "sub muted" }, [event.source, event.status].filter(Boolean).join(" · ")),
          event.subject ? h("div", { class: "sub pre" }, event.subject) : null,
          event.outcome ? h("div", { class: "sub muted pre" }, event.outcome) : null)))
        : h("p", { class: "muted" }, t("events_empty")));

    const audit = Array.isArray(d.audit) ? d.audit : [];
    const auditBlock = h("section", { class: "card" },
      h("h2", null, t("audit_title")),
      audit.length
        ? h("div", { class: "info-list" }, audit.map((row) => h("div", { class: "info-row" },
          h("div", { class: "between" },
            h("b", null, row.action || "—"),
            h("span", { class: "muted" }, row.when || "")),
          h("div", { class: "sub muted" }, [row.channel, row.decision, row.risk].filter(Boolean).join(" · ")),
          row.summary ? h("div", { class: "sub pre" }, row.summary) : null)))
        : h("p", { class: "muted" }, t("audit_empty")));

    const nodes = d.nodes || { available: false, items: [], jobs: [] };
    const nodeItems = Array.isArray(nodes.items) ? nodes.items : [];
    const nodeJobs = Array.isArray(nodes.jobs) ? nodes.jobs : [];
    const pairDevice = async () => {
      const body = await rawCall("nodes.pair", {});
      if (!body.ok) return;
      sheets.open(t("node_pair_title"), [
        h("p", null, t("node_pair_code")),
        h("div", { class: "code" }, body.code || ""),
        body.server ? h("p", { class: "muted pre", style: "margin-top:8px" }, body.server) : null,
        h("p", { class: "muted", style: "margin-top:8px" }, t("node_pair_hint")),
        h("div", { class: "btns" }, kit.button(t("close"), () => sheets.close())),
      ]);
    };
    const nodeRows = nodeItems.map((node) => {
      const status = String(node.status || "offline");
      const tone = status === "online" ? "green" : status === "pending" ? "orange" : "gray";
      const capabilities = Array.from(new Set([...(node.capabilities || []), ...(node.allowed || [])]));
      const allowed = Array.isArray(node.allowed) ? node.allowed : [];
      const actions = [];
      if (status === "pending") {
        actions.push(kit.smallButton(t("node_approve"), async () => {
          if (await confirm(t("sure_node_approve"), t("node_approve"), node.name)) {
            run("nodes.approve", { name: node.name });
          }
        }, true));
      }
      if (capabilities.length) {
        actions.push(h("div", { class: "node-caps" }, capabilities.map((capability) => {
          const on = allowed.includes(capability);
          return h("button", {
            type: "button",
            class: "chip tap" + (on ? " on" : ""),
            "aria-label": t(on ? "node_deny_aria" : "node_allow_aria", { capability }),
            onclick: async () => {
              haptic("pick");
              if (on) {
                if (await confirm(t("sure_node_deny"), t("node_deny"), capability)) {
                  run("nodes.deny", { name: node.name, capability });
                }
              } else {
                run("nodes.allow", { name: node.name, capability });
              }
            },
          }, capability);
        })));
      }
      if (status !== "pending") {
        actions.push(kit.smallButton(t("node_remove"), async () => {
          if (await confirm(t("sure_node_remove"), t("node_remove"), node.name)) {
            run("nodes.remove", { name: node.name });
          }
        }, false));
      }
      return h("div", { class: "info-row" },
        h("div", { class: "between" },
          h("b", null, node.name),
          h("span", { class: "pill " + tone },
            ["online", "offline", "pending"].includes(status) ? t("node_status_" + status) : status)),
        h("div", { class: "sub muted" }, node.platform || "—"),
        h("div", { class: "sub muted" }, t("node_capabilities", {
          list: (node.capabilities || []).join(", ") || "—",
        })),
        h("div", { class: "sub muted" }, t("node_usable", {
          list: (node.usable || []).join(", ") || "—",
        })),
        actions.length ? h("div", { class: "btns", style: "margin-top:8px" }, actions) : null);
    });
    const jobRows = nodeJobs.map((job) => {
      const active = ["queued", "sent"].includes(String(job.status || ""));
      return h("div", { class: "info-row" },
        h("div", { class: "between" },
          h("b", null, "#" + job.id + " " + (job.capability || "")),
          h("span", { class: "pill gray" }, job.status || "")),
        h("div", { class: "sub muted" }, job.node || ""),
        job.result ? h("div", { class: "sub pre" }, job.result) : null,
        active ? h("div", { style: "margin-top:8px" }, kit.smallButton(t("node_cancel"), async () => {
          if (await confirm(t("sure_node_cancel"), t("node_cancel"))) {
            run("nodes.cancel", { id: job.id });
          }
        }, false)) : null);
    });
    const nodesBlock = h("section", { class: "card" },
      h("div", { class: "between" },
        h("h2", { style: "margin-bottom:0" }, t("nodes_title")),
        nodes.available ? kit.smallButton(t("node_pair"), pairDevice, false) : null),
      !nodes.available
        ? h("p", { class: "muted", style: "margin-top:8px" }, t("nodes_off"))
        : [
          nodeRows.length
            ? h("div", { class: "info-list", style: "margin-top:8px" }, nodeRows)
            : h("p", { class: "muted", style: "margin-top:8px" }, t("nodes_empty")),
          jobRows.length ? [
            h("div", { class: "section", style: "padding-left:0" }, t("nodes_jobs")),
            h("div", { class: "info-list" }, jobRows),
          ] : null,
        ]);

    const extensions = d.extensions || { available: false, items: [] };
    const extItems = Array.isArray(extensions.items) ? extensions.items : [];
    const openConsent = (item) => {
      sheets.open(t("ext_enable_title", { name: item.name || item.id }), [
        h("div", { class: "agent-label" }, t("ext_permissions")),
        h("div", { class: "code" }, item.permissions || t("ext_permissions_none")),
        item.provides && item.provides.length
          ? h("p", { class: "muted", style: "margin-top:8px" }, t("ext_provides", { list: item.provides.join(", ") }))
          : null,
        item.fingerprint
          ? h("p", { class: "muted", style: "margin-top:8px" }, t("ext_fingerprint", { value: item.fingerprint }))
          : null,
        h("p", { class: "muted", style: "margin-top:8px" }, t("ext_enable_note")),
        h("div", { class: "btns" },
          kit.button(t("cancel"), () => sheets.close()),
          kit.button(t("enable"), async () => {
            const body = await run("ext.enable", { id: item.id, fingerprint: item.fingerprint });
            if (body.ok) sheets.close(true);
          }, "primary")),
      ]);
    };
    const checkExtension = async (item) => {
      const body = await rawCall("ext.check", { id: item.id });
      if (!body.ok) return;
      sheets.open(t("ext_check_title", { name: item.name || item.id }), [
        h("div", { class: "code" }, body.result || ""),
        h("div", { class: "btns" }, kit.button(t("close"), () => sheets.close())),
      ]);
    };
    const extRows = extItems.map((item) => {
      const status = String(item.status || "off");
      const tone = status === "on" ? "green" : status === "changed" ? "orange" : status === "broken" ? "red" : "gray";
      return h("div", { class: "info-row" },
        h("div", { class: "between" },
          h("b", null, item.name || item.id),
          h("span", { class: "pill " + tone }, t("ext_status_" + status))),
        h("div", { class: "sub muted" }, [item.id, item.version].filter(Boolean).join(" · ")),
        item.problem ? h("div", { class: "sub pre" }, item.problem) : null,
        item.provides && item.provides.length
          ? h("div", { class: "sub muted" }, t("ext_provides", { list: item.provides.join(", ") }))
          : null,
        h("div", { class: "btns", style: "margin-top:8px" },
          (status === "off" || status === "changed")
            ? kit.smallButton(t("enable"), () => openConsent(item), true)
            : null,
          status === "on"
            ? kit.smallButton(t("disable"), async () => {
              if (await confirm(t("sure_ext_disable"), t("disable"), item.name || item.id)) {
                run("ext.disable", { id: item.id });
              }
            }, false)
            : null,
          status !== "broken"
            ? kit.smallButton(t("ext_check"), () => checkExtension(item), false)
            : null));
    });
    const extensionsBlock = h("section", { class: "card" },
      h("h2", null, t("extensions_title")),
      !extensions.available
        ? h("p", { class: "muted" }, t("extensions_off"))
        : extRows.length
          ? h("div", { class: "info-list" }, extRows)
          : h("p", { class: "muted" }, t("extensions_empty")));

    const body = segment === "overview"
      ? [...healthBlock, speakerBlock]
      : segment === "usage"
        ? [usageBlock]
        : segment === "journal"
          ? [eventsBlock, auditBlock]
          : [nodesBlock, extensionsBlock];

    return [
      kit.head(t("tab_system"), t("system_sub"), kit.refreshButton(() => load(state.screen))),
      kit.segmented([
        ["overview", t("system_seg_overview")],
        ["usage", t("system_seg_usage")],
        ["journal", t("system_seg_journal")],
        ["devices", t("system_seg_devices")],
      ], segment, (value) => {
        state.systemSegment = value;
        draw("");
      }),
      ...body,
    ];
  };
}
