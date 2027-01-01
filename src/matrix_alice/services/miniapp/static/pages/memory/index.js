export function createMemoryPage({
  t,
  h,
  haptic,
  state,
  run,
  addSheet,
  sheets,
  confirm,
  kit,
}) {
  return function renderMemory(d) {
    const list = h("div");
    const fill = () => {
      const needle = state.filter.trim().toLowerCase();
      const facts = d.facts.filter((f) => !needle || f.text.toLowerCase().includes(needle));
      list.replaceChildren(facts.length
        ? h("section", { class: "card flush" }, facts.map((fact) => {
          const forget = async () => {
            if (await confirm(t("sure_forget"), t("forget"), fact.text)) run("memory.delete", { id: fact.id }, { quiet: true });
          };
          return kit.swipeRow(h("button", {
            type: "button",
            class: "row",
            onclick: () => {
              haptic();
              sheets.open(null, [
                h("p", { class: "pre" }, fact.text),
                h("div", { class: "btns" },
                  kit.button(t("close"), () => sheets.close()),
                  kit.button(t("forget"), () => {
                    sheets.close(true);
                    forget();
                  }, "danger")),
              ]);
            },
          }, kit.tile("memory", "violet"), h("div", { class: "main" }, h("div", { class: "title" }, fact.text))), forget);
        }))
        : h("section", { class: "card" }, d.facts.length
          ? kit.empty("memory", "gray", t("nothing_found"), "")
          : kit.empty("memory", "violet", t("empty_memory"), t("empty_memory_sub"),
            d.available ? kit.button(t("add_fact"), () => addSheet("fact"), "primary") : null)));
    };
    const search = h("input", {
      type: "search",
      placeholder: t("memory_search"),
      oninput: (e) => {
        state.filter = e.target.value;
        fill();
      },
    });
    search.value = state.filter;
    fill();
    return [
      kit.head(t("memory"), t("facts", { n: d.facts.length })),
      d.facts.length > 5 ? h("div", { class: "field", style: "margin-bottom:12px" }, search) : null,
      list,
    ];
  };
}
