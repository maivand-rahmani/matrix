export function createMorePage({ t, h, show, telegram, kit }) {
  return function renderMore(d) {
    return [
      kit.head(t("tab_more"), t("more_sub")),
      h("section", { class: "card flush" },
        kit.linkRow("server", d.server.problems.length ? "red" : "green", t("server"),
          d.server.problems.length ? d.server.problems.map((p) => t("p_" + p)).join(", ") : d.server.known ? t("ok_title") : t("no_data"),
          () => show("server")),
        kit.linkRow("memory", "violet", t("memory"), t("facts", { n: d.memory }), () => show("memory")),
        kit.linkRow("settings", "gray", t("settings"), null, () => show("settings"))),
      h("section", { class: "card flush" },
        kit.linkRow("chat", "blue", t("chat"), null, () => telegram.close())),
    ];
  };
}
