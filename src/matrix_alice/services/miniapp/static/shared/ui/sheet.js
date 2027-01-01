import { h } from "./dom.js";

const FOCUSABLE = 'button:not([disabled]):not([tabindex="-1"]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function createSheets({ layer, document: doc, t, onChange = () => {} }) {
  let sheetOpen = null;
  let sheetSeq = 0;

  const focusables = (box) => [...box.querySelectorAll(FOCUSABLE)].filter((el) => el.getClientRects().length > 0);

  function close(now) {
    const open = sheetOpen;
    if (!open) return;
    if (!now && open.canClose && !open.canClose()) return;
    sheetOpen = null;
    if (now) {
      open.nodes.forEach((n) => n.remove());
    } else {
      open.nodes.forEach((n) => n.classList.add("closing"));
      setTimeout(() => open.nodes.forEach((n) => n.remove()), 210);
    }
    if (
      open.previous &&
      open.previous !== doc.body &&
      doc.contains(open.previous) &&
      typeof open.previous.focus === "function" &&
      !open.previous.disabled
    ) {
      try {
        open.previous.focus({ preventScroll: true });
      } catch (_) {
        open.previous.focus();
      }
    }
    if (open.done) open.done();
    onChange();
  }

  function open(title, content, done, canClose) {
    close(true);
    const previous = doc.activeElement;
    const shade = h("div", { class: "shade", onclick: () => close() });
    const grab = h("div", { class: "grab" });
    const titleId = title ? "sheet-title-" + (++sheetSeq) : "";
    const box = h("div", {
      class: "sheet",
      role: "dialog",
      "aria-modal": "true",
      tabindex: "-1",
      ...(title ? { "aria-labelledby": titleId } : { "aria-label": t("sheet_label") }),
    }, grab, title ? h("h3", { id: titleId }, title) : null, content);
    let from = null;
    box.addEventListener("touchstart", (e) => {
      from = box.scrollTop <= 0 && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) ? e.touches[0].clientY : null;
    }, { passive: true });
    box.addEventListener("touchmove", (e) => {
      if (from === null) return;
      const dy = Math.max(0, e.touches[0].clientY - from);
      box.classList.add("drag");
      box.style.transform = "translate(-50%," + dy + "px)";
    }, { passive: true });
    box.addEventListener("touchend", (e) => {
      if (from === null) return;
      const dy = e.changedTouches[0].clientY - from;
      from = null;
      if (dy > 90) close();
      else box.style.transform = "";
    });
    layer.append(shade, box);
    sheetOpen = { nodes: [shade, box], done, box, previous, canClose };
    onChange();
    try {
      box.focus({ preventScroll: true });
    } catch (_) {
      box.focus();
    }
    return box;
  }

  doc.addEventListener("keydown", (event) => {
    const open = sheetOpen;
    if (!open) return;
    if (event.key === "Escape") {
      if (event.defaultPrevented) return;
      event.preventDefault();
      close();
      return;
    }
    if (event.key !== "Tab") return;
    const box = open.box, items = focusables(box), active = doc.activeElement;
    if (!items.length) {
      event.preventDefault();
      box.focus();
      return;
    }
    if (active === box) {
      event.preventDefault();
      (event.shiftKey ? items[items.length - 1] : items[0]).focus();
    } else if (event.shiftKey && (active === items[0] || !box.contains(active))) {
      event.preventDefault();
      items[items.length - 1].focus();
    } else if (!event.shiftKey && (active === items[items.length - 1] || !box.contains(active))) {
      event.preventDefault();
      items[0].focus();
    }
  });

  return {
    open,
    close,
    isOpen: () => !!sheetOpen,
  };
}
