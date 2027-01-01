import { h } from "../../shared/ui/dom.js";
import { icon } from "../../shared/ui/icons.js";

export function createTabBar({ root, tabs, t, onPick }) {
  return {
    render({ current, language }) {
      let thumb = root.querySelector(".thumb");
      if (!thumb || root.dataset.lang !== language) {
        thumb = h("span", { class: "thumb" });
        root.dataset.lang = language;
        root.replaceChildren(thumb, ...tabs.map((name) => h("button", {
          type: "button",
          "data-tab": name,
          onclick: () => onPick(name),
        }, icon(name), t("tab_" + name))));
      }
      thumb.style.transform = "translateX(" + tabs.indexOf(current) * 100 + "%)";
      root.querySelectorAll("button").forEach((b) => {
        const on = b.dataset.tab === current;
        b.classList.toggle("on", on);
        if (on) b.setAttribute("aria-current", "page");
        else b.removeAttribute("aria-current");
      });
    },
  };
}
