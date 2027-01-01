import { h } from "./dom.js";

export function createToast(box) {
  let toastTimer = 0;

  return function toast(text, action, label) {
    box.replaceChildren(
      h("span", null, text),
      action ? h("button", {
        type: "button",
        onclick: () => {
          box.classList.remove("show");
          action();
        },
      }, label) : "",
    );
    box.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.remove("show"), action ? 4500 : 2400);
  };
}
