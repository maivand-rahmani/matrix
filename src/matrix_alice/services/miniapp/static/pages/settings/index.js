export function createSettingsPage({ t, h, run, addSheet, kit }) {
  return function renderSettings(d) {
    const choose = (title, verb, block, prefix) => h("section", { class: "card" },
      h("h2", null, title),
      kit.segmented(block.options.map((o) => [o, t(prefix + o)]), block.value, (value) => run(verb, { value }, { quiet: true })));
    return [
      kit.head(t("settings")),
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
    ];
  };
}
