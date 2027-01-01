import { h } from "./dom.js";
import { icon } from "./icons.js";
import { svg } from "./svg.js";
import { weatherArt, skyClass } from "./weather-art.js";

export function createUiKit({ t, haptic }) {
  const button = (label, onclick, cls, extra) => h("button", {
    type: "button",
    class: "btn tap " + (cls || ""),
    onclick: (e) => {
      haptic();
      onclick(e);
    },
    ...(extra || {}),
  }, label);

  const smallButton = (label, onclick, primary) => h("button", {
    type: "button",
    class: "btn small tap" + (primary ? " primary" : ""),
    onclick: () => {
      haptic();
      onclick();
    },
  }, label);

  const tile = (name, color) => h("span", { class: "tile c-" + color }, icon(name));

  const empty = (name, color, title, sub, action) => h("div", { class: "empty" },
    h("div", { class: "art c-" + color }, icon(name)),
    h("b", null, title),
    sub,
    action ? h("div", null, action) : null);

  const head = (title, sub, action) => h("header", { class: "head" },
    h("div", null, sub ? h("p", null, sub) : null, h("h1", null, title)),
    action || null);

  const refreshButton = (onRefresh) => h("button", {
    type: "button",
    class: "round tap",
    "aria-label": t("retry_load"),
    onclick: async (e) => {
      haptic();
      const b = e.currentTarget;
      b.classList.add("spin");
      await onRefresh();
      b.classList.remove("spin");
    },
  }, icon("refresh"));

  const swipeRow = (row, onDelete) => {
    const behind = h("button", {
      type: "button",
      class: "behind",
      "aria-label": t("remove"),
      onclick: () => {
        haptic("medium");
        onDelete();
      },
    }, icon("trash"));
    const box = h("div", { class: "swipe" }, behind, row);
    let x = null, y = 0, open = false, moved = false;
    row.addEventListener("touchstart", (e) => {
      x = e.touches[0].clientX;
      y = e.touches[0].clientY;
      moved = false;
    }, { passive: true });
    row.addEventListener("touchmove", (e) => {
      if (x === null) return;
      const dx = e.touches[0].clientX - x;
      if (!moved && Math.abs(e.touches[0].clientY - y) > Math.abs(dx)) {
        x = null;
        return;
      }
      if (Math.abs(dx) < 8 && !moved) return;
      moved = true;
      box.classList.add("drag");
      row.style.transform = "translateX(" + Math.max(-110, Math.min(0, dx + (open ? -82 : 0))) + "px)";
    }, { passive: true });
    row.addEventListener("touchend", (e) => {
      if (x === null || !moved) {
        x = null;
        return;
      }
      open = e.changedTouches[0].clientX - x + (open ? -82 : 0) < -44;
      if (open) haptic("pick");
      box.classList.remove("drag");
      row.style.transform = open ? "translateX(-82px)" : "";
      x = null;
    });
    row.addEventListener("click", (e) => {
      if (moved) {
        e.stopPropagation();
        e.preventDefault();
        moved = false;
      }
    }, true);
    return box;
  };

  const collapse = (el) => new Promise((resolve) => {
    el.style.height = el.offsetHeight + "px";
    el.offsetHeight;
    el.classList.add("gone");
    setTimeout(resolve, 280);
  });

  const ring = (percent, label, color, size) => {
    const r = 27, length = 2 * Math.PI * r;
    const el = svg('<circle class="track" cx="32" cy="32" r="27"/><circle class="value" cx="32" cy="32" r="27" stroke="' + color + '" stroke-dasharray="' + length + '" stroke-dashoffset="' + length + '"/>', "0 0 64 64");
    el.setAttribute("width", size);
    el.setAttribute("height", size);
    const value = el.querySelector(".value");
    requestAnimationFrame(() => requestAnimationFrame(() => value.setAttribute("stroke-dashoffset", length * (1 - Math.max(0, Math.min(100, percent)) / 100))));
    return h("div", { class: "ring" }, el, h("span", null, label));
  };

  const hoursStrip = (hours) => h("div", { class: "glass" }, hours.map((item, i) =>
    h("div", { class: "hour" },
      i === 0 ? t("now") : item.at.slice(0, 5),
      weatherArt(item.sky, item.night),
      h("b", null, item.temp + "°"))));

  const segmented = (options, current, onPick, counts) => {
    const thumb = h("span", {
      class: "thumb",
      style: "width:calc((100% - 6px) / " + options.length + ");transform:translateX(" + Math.max(0, options.findIndex((o) => o[0] === current)) * 100 + "%)",
    });
    const buttons = options.map(([value, label], i) => h("button", {
      type: "button",
      role: "tab",
      "aria-selected": value === current ? "true" : "false",
      onclick: () => {
        haptic("pick");
        thumb.style.transform = "translateX(" + i * 100 + "%)";
        buttons.forEach((button, index) => button.setAttribute("aria-selected", index === i ? "true" : "false"));
        setTimeout(() => onPick(value), 140);
      },
    }, label, counts && counts[value] ? h("em", null, counts[value]) : null));
    return h("div", { class: "seg", role: "tablist" }, thumb, buttons);
  };

  const selectControl = (id, value, choices, onchange) => {
    const select = h("select", {
      class: "select",
      id,
      onchange: (e) => onchange(e.target.value),
    }, choices.map((choice) => h("option", { value: choice.value }, choice.label)));
    select.value = value;
    if (select.value !== value) select.value = "";
    return h("div", { class: "select-wrap" }, select, icon("chevron"));
  };

  const linkRow = (glyph, color, title, sub, onclick, right) => h("button", {
    type: "button",
    class: "row",
    onclick: () => {
      haptic();
      onclick();
    },
  }, tile(glyph, color),
    h("div", { class: "main" },
      h("div", { class: "title" }, title),
      sub ? h("div", { class: "sub" }, sub) : null),
    right || null,
    h("span", { class: "chev" }, icon("chevron")));

  const spinner = () => h("span", { class: "spinner", "aria-hidden": "true" });
  const loading = (text) => h("div", { class: "agent-loading", role: "status" }, spinner(), h("span", null, text));

  return {
    button,
    smallButton,
    tile,
    empty,
    head,
    refreshButton,
    swipeRow,
    collapse,
    ring,
    hoursStrip,
    skyClass,
    segmented,
    selectControl,
    linkRow,
    spinner,
    loading,
  };
}
