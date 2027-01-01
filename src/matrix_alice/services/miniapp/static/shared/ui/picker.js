import { h, focusEl } from "./dom.js";
import { icon } from "./icons.js";

/* A searchable choice sheet used by the model and rule editors. */
export function openChoicePicker({
  sheets,
  kit,
  t,
  title,
  items,
  selected = "",
  selectedMany = [],
  multiple = false,
  onPick,
  onDone,
  onCancel = null,
  note = "",
  emptyText = "",
}) {
  let chosen = multiple ? [...selectedMany] : [];
  const sorted = Array.isArray(items) ? items.slice() : [];
  const search = h("input", {
    type: "search",
    placeholder: t("picker_search"),
    autocomplete: "off",
    enterkeyhint: "done",
  });
  const list = h("div");
  const searchBox = h("div", { class: "field picker-search" }, search);
  if (sorted.length <= 8) searchBox.hidden = true;

  const matches = () => {
    const needle = search.value.trim().toLowerCase();
    if (!needle) return sorted;
    return sorted.filter((item) =>
      [item.name, item.value, item.sub, item.group]
        .filter(Boolean)
        .join(" ")
        .toLowerCase()
        .includes(needle));
  };

  const paint = () => {
    const found = matches();
    if (!found.length) {
      list.replaceChildren(h("div", { class: "picker-empty" }, emptyText || t("picker_empty")));
      return;
    }
    const groups = [];
    const byGroup = new Map();
    found.forEach((item) => {
      const name = item.group || "";
      if (!byGroup.has(name)) {
        byGroup.set(name, []);
        groups.push(name);
      }
      byGroup.get(name).push(item);
    });
    const renders = groups.map((group) => {
      const rows = byGroup.get(group).map((item) => {
        const on = multiple ? chosen.includes(item.value) : item.value === selected;
        const row = h("button", {
          type: "button",
          class: "picker-item" + (on ? " on" : ""),
          "aria-pressed": multiple ? (on ? "true" : "false") : null,
          "aria-current": !multiple && on ? "true" : null,
          onclick: () => {
            if (multiple) {
              chosen = on ? chosen.filter((value) => value !== item.value) : [...chosen, item.value];
              paint();
              return;
            }
            onPick(item.value, item);
          },
        },
          h("span", { class: "picker-main" },
            h("span", { class: "picker-name" }, item.name || item.value),
            item.sub ? h("span", { class: "picker-key" }, item.sub) : null),
          h("span", { class: "picker-check" }, icon("check")));
        return row;
      });
      return h("div", { class: "picker-group" },
        group ? h("div", { class: "picker-group-label" }, group) : null,
        h("div", { class: "picker-list" }, rows));
    });
    list.replaceChildren(...renders);
  };

  search.addEventListener("input", paint);
  paint();

  const content = [
    note ? h("p", { class: "picker-sheet-note" }, note) : null,
    searchBox,
    list,
  ];
  if (multiple || onCancel) {
    const cancel = () => {
      if (onCancel) {
        sheets.close(true);
        onCancel();
      } else {
        sheets.close();
      }
    };
    content.push(h("div", { class: "btns picker-actions" },
      kit.button(t("cancel"), cancel),
      multiple
        ? kit.button(t("done"), () => {
          sheets.close(true);
          onDone(chosen);
        }, "primary")
        : null));
  }
  const box = sheets.open(title, content);
  if (!searchBox.hidden) setTimeout(() => focusEl(search), 60);
  return box;
}
