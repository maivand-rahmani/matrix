import { h } from "./dom.js";

export function createConfirm({ sheets, t, button }) {
  return function confirmSheet(question, label, detail) {
    return new Promise((resolve) => {
      let answer = false;
      sheets.open(question, [
        detail ? h("p", { class: "pre muted" }, detail) : null,
        h("div", { class: "btns" },
          button(t("cancel"), () => sheets.close()),
          button(label, () => {
            answer = true;
            sheets.close();
          }, "danger")),
      ], () => resolve(answer));
    });
  };
}
