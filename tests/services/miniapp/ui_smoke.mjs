/* Tiny dependency-free DOM for smoke-testing the Mini App script. */
class Node {
  constructor(type) { this.nodeType = type; this.parentNode = null; this.children = []; }
}
class TextNode extends Node {
  constructor(text) { super(3); this._text = String(text); }
  get textContent() { return this._text; }
  set textContent(value) { this._text = String(value); }
}
class Element extends Node {
  constructor(tag) {
    super(1);
    this.tagName = String(tag).toUpperCase();
    this.attrs = {};
    this.style = { setProperty(k, v) { this[k] = v; } };
    this.dataset = {};
    this.listeners = new Map();
    this._className = "";
    this._text = null;
    this._value = undefined;
    this.children = [];
  }
  get id() { return this.attrs.id || ""; }
  get className() { return this._className; }
  set className(value) { this._className = String(value); }
  get classList() {
    const self = this;
    const list = () => self._className.split(/\s+/).filter(Boolean);
    return {
      add(...names) { names.forEach((n) => { if (!list().includes(n)) self._className = list().concat(n).join(" "); }); },
      remove(...names) { self._className = list().filter((n) => !names.includes(n)).join(" "); },
      toggle(name, force) {
        const has = list().includes(name);
        const on = force === undefined ? !has : !!force;
        if (on && !has) self._className = list().concat(name).join(" ");
        if (!on && has) self._className = list().filter((n) => n !== name).join(" ");
        return on;
      },
      contains(name) { return list().includes(name); },
    };
  }
  get hidden() { return Object.prototype.hasOwnProperty.call(this.attrs, "hidden"); }
  set hidden(value) { if (value) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  get disabled() { return Object.prototype.hasOwnProperty.call(this.attrs, "disabled"); }
  set disabled(value) { if (value) this.attrs.disabled = ""; else delete this.attrs.disabled; }
  get tabIndex() { return Number(this.attrs.tabindex ?? -1); }
  set tabIndex(value) { this.attrs.tabindex = String(value); }
  get type() { return this.attrs.type || (this.tagName === "BUTTON" ? "submit" : ""); }
  get value() {
    if (this.tagName === "OPTION") return this.attrs.value !== undefined ? this.attrs.value : this.textContent;
    if (this.tagName === "SELECT") {
      if (this._value !== undefined) return this._value;
      const first = this.children.find((c) => c.tagName === "OPTION");
      return first ? first.value : "";
    }
    return this._value === undefined ? "" : this._value;
  }
  set value(next) {
    const text = String(next);
    if (this.tagName === "SELECT") {
      const options = this.children.filter((c) => c.tagName === "OPTION");
      this._value = options.some((o) => o.value === text) ? text : (options.some((o) => o.value === "") ? "" : (options[0] ? options[0].value : ""));
      return;
    }
    this._value = text;
  }
  get textContent() {
    if (this._text !== null) return this._text;
    return this.children.map((c) => c.textContent).join("");
  }
  set textContent(value) {
    this._text = String(value);
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
  }
  get firstChild() { return this.children[0] || null; }
  set innerHTML(value) {
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
    this._text = null;
    const raw = String(value);
    const el = new Element(raw.includes("<svg") ? "svg" : "div");
    el._raw = raw;
    if (raw.includes("<svg")) {
      for (const match of raw.matchAll(/<(circle|path|rect|g)\b([^>]*)>/g)) {
        const child = new Element(match[1]);
        for (const attr of match[2].matchAll(/([a-zA-Z_:][-a-zA-Z0-9_:.]*)="([^"]*)"/g)) {
          child.setAttribute(attr[1], attr[2]);
        }
        el.append(child);
      }
    }
    this.append(el);
  }
  get innerHTML() { return this._raw || ""; }
  setAttribute(name, value) {
    this.attrs[String(name)] = value === true ? "" : String(value);
    if (name === "class") this._className = String(value);
    if (String(name).startsWith("data-")) {
      const key = String(name).slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[key] = String(value);
    }
  }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; }
  removeAttribute(name) { delete this.attrs[name]; }
  append(...nodes) {
    for (const node of nodes) {
      const child = node && node.nodeType ? node : new TextNode(node);
      if (child.parentNode) {
        const siblings = child.parentNode.children;
        const at = siblings.indexOf(child);
        if (at >= 0) siblings.splice(at, 1);
      }
      child.parentNode = this;
      this.children.push(child);
    }
    this._text = null;
  }
  appendChild(node) { this.append(node); return node; }
  replaceChildren(...nodes) {
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
    this._text = null;
    this.append(...nodes.filter((n) => n !== null && n !== undefined));
  }
  remove() {
    if (!this.parentNode) return;
    const siblings = this.parentNode.children;
    const at = siblings.indexOf(this);
    if (at >= 0) siblings.splice(at, 1);
    this.parentNode = null;
  }
  contains(other) {
    let node = other;
    while (node) { if (node === this) return true; node = node.parentNode; }
    return false;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, event) {
    const ev = Object.assign({
      type, target: this, currentTarget: this, defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
    }, event || {});
    for (const fn of [...(this.listeners.get(type) || [])]) fn(ev);
    return ev;
  }
  click() {
    if (this.disabled) return;
    const ev = this.dispatch("click", { target: this });
    if (!ev.defaultPrevented && this.tagName === "BUTTON" && this.type === "submit") {
      let form = this.parentNode;
      while (form && form.tagName !== "FORM") form = form.parentNode;
      if (form) form.dispatch("submit", { target: form });
    }
  }
  focus() { if (this.disabled) return; doc._active = this; }
  getClientRects() { return this.tagName === "OPTION" ? [] : [{ x: 0, y: 0, width: 1, height: 1 }]; }
  querySelectorAll(selector) { return queryAll(this, selector); }
  querySelector(selector) { return queryAll(this, selector)[0] || null; }
  closest(selector) {
    let node = this;
    while (node && node.nodeType === 1) {
      if (matchesGroup(node, selector)) return node;
      node = node.parentNode;
    }
    return null;
  }
}
function matchesSimple(el, part) {
  let rest = part;
  const tag = rest.match(/^[a-zA-Z0-9-]+/);
  if (tag) {
    if (el.tagName !== tag[0].toUpperCase()) return false;
    rest = rest.slice(tag[0].length);
  }
  if (rest.includes("[")) return false;
  for (const m of rest.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
    if (!el.className.split(/\s+/).includes(m[1])) return false;
  }
  const id = rest.match(/#([a-zA-Z0-9_-]+)/);
  if (id && el.id !== id[1]) return false;
  return true;
}
function matchesGroup(el, selector) {
  return selector.split(",").map((s) => s.trim()).filter(Boolean).some((part) => {
    const bits = part.split(/\s+/);
    if (!matchesSimple(el, bits[bits.length - 1])) return false;
    let node = el.parentNode;
    for (let i = bits.length - 2; i >= 0; i--) {
      while (node && node.nodeType === 1 && !matchesSimple(node, bits[i])) node = node.parentNode;
      if (!node || node.nodeType !== 1) return false;
      node = node.parentNode;
    }
    return true;
  });
}
function queryAll(root, selector) {
  const out = [];
  const walk = (node) => {
    for (const child of node.children || []) {
      if (child.nodeType === 1) {
        if (matchesGroup(child, selector)) out.push(child);
        walk(child);
      }
    }
  };
  walk(root);
  return out;
}
const docListeners = new Map();
const doc = {
  _active: null,
  createElement(tag) { return new Element(tag); },
  createTextNode(text) { return new TextNode(text); },
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  dispatch(type, event) {
    const ev = Object.assign({
      type, target: doc, currentTarget: doc, defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {},
    }, event || {});
    for (const fn of [...(docListeners.get(type) || [])]) fn(ev);
    return ev;
  },
  getElementById(id) {
    const all = [];
    const walk = (node) => {
      for (const child of node.children || []) {
        if (child.nodeType === 1) { all.push(child); walk(child); }
      }
    };
    walk(doc.documentElement);
    return all.find((el) => el.id === id) || null;
  },
  contains(node) {
    let at = node;
    while (at) { if (at === doc.documentElement) return true; at = at.parentNode; }
    return false;
  },
};
Object.defineProperty(doc, "activeElement", { get() { return doc._active || doc.body; } });
const html = new Element("html");
const body = new Element("body");
html.append(body);
doc.documentElement = html;
doc.body = body;
for (const [tag, id] of [["main", "view"], ["button", "fab"], ["nav", "tabs"], ["div", "layer"], ["div", "toast"]]) {
  const el = new Element(tag);
  el.setAttribute("id", id);
  if (id === "fab") el.hidden = true;
  body.append(el);
}

/* Fetch stub with per-verb queues and flat MiniApp._run responses. */
const requests = [];
const queues = new Map();
function clone(value) { return JSON.parse(JSON.stringify(value)); }
const fallbackData = () => ({
  tasks: [], done: [], reminders: [], goals: null,
  work: { sessions: [], running: [], failed: [], done: [] },
});
let screenData = fallbackData();
function enqueue(verb, ...items) {
  if (!queues.has(verb)) queues.set(verb, []);
  queues.get(verb).push(...items);
}
async function fakeFetch(url, options) {
  const request = JSON.parse(options.body);
  requests.push(request);
  if (!request.verb) {
    return { ok: true, json: async () => ({ screen: request.screen || "today", lang: "en", name: "M", data: clone(screenData) }) };
  }
  const queue = queues.get(request.verb) || [];
  if (!queue.length) throw new Error("no stub for " + request.verb);
  let item = queue.shift();
  if (typeof item === "function") item = await item(request);
  if (item instanceof Error) throw item;
  const state = { screen: request.screen || "plan", lang: "en", name: "M", data: clone(screenData) };
  const response = Object.assign(state, item);
  return { ok: true, json: async () => response };
}

const tg = {
  initData: "test-init",
  initDataUnsafe: { user: { language_code: "en", first_name: "M" } },
  colorScheme: "light",
  ready() {}, expand() {}, onEvent() {}, close() {},
  disableVerticalSwipes() {},
  HapticFeedback: { notificationOccurred() {}, selectionChanged() {}, impactOccurred() {} },
  isVersionAtLeast() { return true; },
  setHeaderColor() {}, setBackgroundColor() {}, setBottomBarColor() {},
  BackButton: { show() {}, hide() {}, onClick() {} },
};
globalThis.window = {
  Telegram: { WebApp: tg },
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  scrollTo() {}, scrollY: 0,
  location: { pathname: "/app", search: "?s=plan" },
};
globalThis.location = globalThis.window.location;
globalThis.document = doc;
globalThis.fetch = fakeFetch;
globalThis.requestAnimationFrame = (fn) => setTimeout(fn, 0);

const { createMiniApp } = await import(new URL("../../../src/matrix_alice/services/miniapp/static/app/create-app.js", import.meta.url));
const { validPreview, normalizeBrowse, parseModelKey, emptyAgentDraft } = await import(new URL("../../../src/matrix_alice/services/miniapp/static/features/agent-run/model.js", import.meta.url));
const app = createMiniApp({ window: globalThis.window, document: doc, fetchImpl: fakeFetch }).start();
const T = { store: app.state, draw: app.render, t: app.t, openTaskComposer: app.openTaskComposer, openRunPanel: app.openRunPanel, validPreview, normalizeBrowse, parseModelKey, emptyAgentDraft };

const tick = (ms = 10) => new Promise((resolve) => setTimeout(resolve, ms));
function assert(ok, message) { if (!ok) throw new Error("ASSERT: " + message); }
function allEls(root = doc.documentElement) {
  const out = [];
  const walk = (node) => { for (const c of node.children || []) { if (c.nodeType === 1) { out.push(c); walk(c); } } };
  walk(root);
  return out;
}
const textOf = (root) => (root ? root.textContent : "");
function view() { return doc.getElementById("view"); }
function layer() { return doc.getElementById("layer"); }
function sheetEl() { return layer().querySelector(".sheet"); }
function sheetText() { return textOf(sheetEl()); }
function layerButton(text) {
  const list = allEls(layer()).filter((el) => el.tagName === "BUTTON" && el.textContent.trim() === text);
  return list[list.length - 1] || null;
}
function pageButton(text) {
  const list = allEls(view()).filter((el) => el.tagName === "BUTTON" && el.textContent.trim() === text);
  return list[list.length - 1] || null;
}
function pageButtonContaining(text) {
  const list = allEls(view()).filter((el) => el.tagName === "BUTTON" && el.textContent.includes(text));
  return list[list.length - 1] || null;
}
function selectByPrefix(prefix) {
  const sheet = sheetEl();
  return sheet ? sheet.querySelectorAll("select").find((s) => s.id.startsWith(prefix)) || null : null;
}
function selectValues(select) {
  return select.children.filter((c) => c.tagName === "OPTION").map((o) => o.value);
}
function setSelect(prefix, value) {
  const select = selectByPrefix(prefix);
  assert(select, "select " + prefix + " present");
  select.value = value;
  select.dispatch("change");
}
function setPageSelect(prefix, value) {
  const select = view().querySelectorAll("select").find((s) => s.id.startsWith(prefix));
  assert(select, "page select " + prefix + " present");
  select.value = value;
  select.dispatch("change");
}
function clickSegment(label) {
  const btn = allEls(view()).find((el) => el.tagName === "BUTTON"
    && el.getAttribute("role") === "tab" && el.textContent.trim() === label);
  assert(btn, "segment tab " + label);
  btn.click();
}
function sheetPickRow(label) {
  const row = allEls(sheetEl()).find((el) => el.tagName === "BUTTON"
    && el.className.split(/\s+/).includes("pick-row")
    && el.querySelector(".pick-label")
    && el.querySelector(".pick-label").textContent === label);
  assert(row, "pick row " + label);
  return row;
}
function pagePickRow(label) {
  const row = allEls(view()).find((el) => el.tagName === "BUTTON"
    && el.className.split(/\s+/).includes("pick-row")
    && el.querySelector(".pick-label")
    && el.querySelector(".pick-label").textContent === label);
  assert(row, "page pick row " + label);
  return row;
}
function pickerItem(name) {
  const items = allEls(sheetEl()).filter((el) => el.tagName === "BUTTON"
    && el.className.split(/\s+/).includes("picker-item"));
  const exact = items.find((el) => {
    const label = el.querySelector(".picker-name");
    return label && label.textContent === name;
  });
  const item = exact || items.find((el) => el.textContent.includes(name));
  assert(item, "picker item " + name);
  return item;
}
function fillTask(text) {
  const ta = sheetEl().querySelector("textarea");
  assert(ta, "task textarea present");
  ta.value = text;
  ta.dispatch("input");
  return ta;
}
function factsMap() {
  const out = {};
  for (const fact of sheetEl().querySelectorAll(".agent-fact")) {
    const dt = fact.querySelector("dt");
    const dd = fact.querySelector("dd");
    out[textOf(dt)] = { text: textOf(dd), node: dd };
  }
  return out;
}
function countReq(verb) { return requests.filter((r) => r.verb === verb).length; }
function reqs(verb) { return requests.filter((r) => r.verb === verb); }
function lastReq(verb) { return reqs(verb).slice(-1)[0]; }
function sameJson(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
function keysExact(object, expected) {
  return sameJson(Object.keys(object || {}).sort(), [...expected].sort());
}

const AGENTS = [{ id: "build", name: "Builder" }, { id: "plan", name: "Planner" }];
const MODELS = [
  { key: "acme/fast", name: "Acme Fast", variants: [] },
  { key: "acme/think", name: "Acme Think", variants: ["fast", "max"] },
  { key: "acme/wide", name: "Acme Wide", variants: ["low", "high"] },
];
const TARGETS = [
  { id: "server", name: "server", online: true, working_dir: "/srv/work" },
  { id: "node:laptop", name: "laptop", online: true, working_dir: "/Users/me/work" },
  { id: "node:mac", name: "mac", online: false, working_dir: "/Users/me/offline" },
];
const AUTO_MODEL = {
  key: "acme/think", name: "Acme Think",
  variants: ["fast", "max"], default_variant: "max",
};
const optionsResponse = () => ({
  ok: true, available: true, working_dir: "/srv/work",
  agents: clone(AGENTS), models: clone(MODELS),
  targets: clone(TARGETS), auto_model: clone(AUTO_MODEL),
});
function previewResponse(overrides) {
  return Object.assign({
    ok: true, token: "tok", expires_at: 9999999999, task: "Task text",
    effort: "", agent: "", model: "", working_dir: "/srv/work",
    target: "server", target_name: "server", reason: "",
  }, overrides || {});
}
function browseResponse(overrides) {
  return Object.assign({
    ok: true, target: "server", path: "/srv/work", exists: true,
    directory: "/srv/work",
    entries: [
      { name: "app", path: "/srv/work/app" },
      { name: "docs", path: "/srv/work/docs" },
    ],
    suggestions: [],
  }, overrides || {});
}
function confirmSuccess(id, reused) {
  return { ok: true, run_id: id, reused: !!reused };
}
function runGetBody(id, status, extra) {
  return Object.assign({
    ok: true, id, status, result: "", error: "",
    result_truncated: false, error_truncated: false, retryable: false,
    can_cancel: false, cancel_requested: false,
  }, extra || {});
}
function resetAgentDraft() { T.store.agentDraft = T.emptyAgentDraft(); }
function dirInput() {
  const el = sheetEl();
  return el ? el.querySelector(".agent-dir-input") : null;
}
function browseText() {
  const el = sheetEl();
  const box = el ? el.querySelector(".agent-browse") : null;
  return textOf(box);
}
function effortRadios() {
  return allEls(sheetEl()).filter((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "radio");
}
function effortRadio(label) {
  return effortRadios().find((el) => el.textContent.trim() === label) || null;
}
function folderButton(path) {
  const label = T.t("browse_folder_aria", { path });
  return allEls(sheetEl().querySelector(".agent-browse")).find((el) =>
    el.tagName === "BUTTON" && el.getAttribute("aria-label") === label) || null;
}
function setDir(value, event, init) {
  const input = dirInput();
  assert(input, "directory input present");
  input.value = value;
  input.dispatch(event || "input", init || {});
  return input;
}
function selectOptions(select) {
  return select.children.filter((c) => c.tagName === "OPTION")
    .map((option) => [option.value, option.textContent]);
}
function chooseComposer(label, name) {
  sheetPickRow(label).click();
  pickerItem(name).click();
}
function pickerItemNames() {
  return allEls(sheetEl())
    .filter((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("picker-item"))
    .map((el) => el.querySelector(".picker-name").textContent);
}

async function openComposer(browse) {
  enqueue("run.options", optionsResponse());
  enqueue("run.browse", browse || browseResponse());
  const btn = pageButton("New agent task");
  assert(btn, "New agent task button on work page");
  btn.click();
  await tick(30);
  const sheet = sheetEl();
  assert(sheet && sheet.querySelector("textarea"), "composer sheet open");
  assert(sheetPickRow(T.t("agent_target")) && sheetPickRow(T.t("agent_agent")) && sheetPickRow(T.t("agent_model")), "composer catalog rendered");
  assert(sheet.querySelectorAll("select").length === 0, "composer uses tappable rows instead of native selects");
  assert(textOf(sheetPickRow(T.t("agent_model"))).includes(T.t("agent_model_auto_resolved", { name: AUTO_MODEL.name, key: AUTO_MODEL.key })), "model row resolves auto model name");
  assert(sheet.textContent.includes(T.t("agent_model_list_hint", { n: MODELS.length })), "model row shows available model count");
  const workDir = sheet.querySelector(".agent-dir-input");
  assert(workDir && workDir.value === "/srv/work", "composer shows selected working directory");
  assert(sheet.textContent.includes(T.t("agent_working_dir_hint")), "composer working directory hint shown");
  assert(sheet.textContent.includes(T.t("agent_target_hint")), "composer target hint shown");
  assert(browseText().includes("app") && browseText().includes("docs"), "initial directory preview rendered");
  assert(keysExact(lastReq("run.browse").args, ["target", "path"]), "initial browse sends exactly target/path");
  return sheet;
}
async function closeComposerWithButton() {
  const close = layerButton("Close");
  assert(close, "composer Close button");
  close.click();
  await tick(250);
  assert(!sheetEl(), "composer sheet closed");
}
async function closeRunPanel() {
  const shade = layer().querySelector(".shade");
  assert(shade, "sheet shade present");
  shade.click();
  await tick(250);
  assert(!sheetEl(), "sheet closed via shade");
}

await tick(40);
assert(T.store.screen === "plan", "boot screen is plan");
T.store.segment = "work";
T.draw("");
assert(textOf(view()).includes("Agent task"), "work launcher card rendered");
assert(pageButton("New agent task"), "New agent task button exists");

/* Small helper checks for strict model/preview/browse parsing. */
assert(T.parseModelKey("") && T.parseModelKey("").base === "" && T.parseModelKey("").variant === "", "empty model key parses as auto");
assert(T.parseModelKey("acme/think").base === "acme/think" && T.parseModelKey("acme/think").variant === "", "base model key parses");
assert(T.parseModelKey("acme/think/max").base === "acme/think" && T.parseModelKey("acme/think/max").variant === "max", "variant model key parses");
assert(T.parseModelKey("acme/think/max/extra") === null && T.parseModelKey("acme//max") === null, "malformed model keys rejected");
assert(T.validPreview({ token: "t", expires_at: 1, task: "x", effort: "", agent: "", model: "", working_dir: "/srv/work", target: "server", target_name: "server", reason: "" }), "valid preview accepted");
assert(T.validPreview({ token: "t", expires_at: "1", task: "x", effort: "", agent: "", model: "", working_dir: "/srv/work", target: "server", target_name: "server", reason: "" }) === null, "string expires_at rejected");
assert(T.validPreview({ token: "t", expires_at: 1, task: "x", effort: "", agent: "", model: "acme/think/max", working_dir: "/srv/work", target: "server", target_name: "server", reason: "" }) === null, "preview model must be base only");
assert(T.validPreview({ token: "t", expires_at: 1, task: "x", effort: "", agent: "", model: "", working_dir: "/srv/work", reason: "" }) === null, "preview without target rejected");
assert(T.validPreview({ token: "t", expires_at: 1, task: "x", effort: "", agent: "", model: "", working_dir: "relative", target: "server", target_name: "server", reason: "" }) === null, "relative preview working_dir rejected");
assert(T.normalizeBrowse(browseResponse(), "server"), "valid browse accepted");
assert(T.normalizeBrowse(browseResponse(), "node:laptop") === null, "browse target mismatch rejected");
assert(T.normalizeBrowse(browseResponse({ path: "relative" }), "server") === null, "relative browse path rejected");
assert(T.normalizeBrowse(Object.assign(browseResponse(), { ok: false }), "server") === null, "failed browse rejected");

/* ---------- 1. options loading, error, retry; dialog semantics ---------- */
let releaseOptions;
const optionsGate = new Promise((resolve) => { releaseOptions = resolve; });
enqueue("run.options", async () => { await optionsGate; return { ok: false, say: "off" }; });
pageButton("New agent task").click();
await tick(5);
assert(sheetText().includes(T.t("agent_loading_options")), "options loading state shown");
const firstSheet = sheetEl();
assert(firstSheet.getAttribute("role") === "dialog" && firstSheet.getAttribute("aria-modal") === "true", "composer dialog has role and aria-modal");
const titleEl = firstSheet.querySelector("h3");
assert(titleEl && firstSheet.getAttribute("aria-labelledby") === titleEl.id, "composer dialog labelled by its heading");
let loadingTask = sheetEl().querySelector("textarea");
loadingTask.value = "Keep me";
loadingTask.dispatch("input");
assert(layerButton("Review").disabled, "review disabled while catalog loads");
releaseOptions();
await tick(30);
assert(sheetText().includes(T.t("agent_off")), "options off message shown");
assert(layerButton("Try again"), "options retry offered");
assert(sheetEl().querySelector("textarea").value === "Keep me", "typed task kept across catalog error");
assert(countReq("run.browse") === 0, "no browse before options load");
const optionReqsBefore = countReq("run.options");
assert(reqs("run.options").every((r) => keysExact(r.args, [])), "run.options sends empty args");
enqueue("run.options", optionsResponse());
enqueue("run.browse", browseResponse());
layerButton("Try again").click();
await tick(30);
assert(countReq("run.options") === optionReqsBefore + 1, "options retry called once");
assert(sheetPickRow(T.t("agent_target")) && sheetPickRow(T.t("agent_agent")) && sheetPickRow(T.t("agent_model")), "catalog renders after retry");
assert(sheetEl().querySelectorAll("select").length === 0, "composer uses tappable rows instead of native selects");
assert(textOf(sheetPickRow(T.t("agent_target"))).includes(T.t("agent_target_server")), "server is the default target");
assert(textOf(sheetPickRow(T.t("agent_model"))).includes(T.t("agent_model_auto_resolved", { name: AUTO_MODEL.name, key: AUTO_MODEL.key })), "auto model name visible without opening picker");
assert(sheetText().includes(T.t("agent_model_list_hint", { n: MODELS.length })), "model count hint shown");
const optionsBeforePicker = countReq("run.options");
const browseBeforePicker = countReq("run.browse");
sheetPickRow(T.t("agent_target")).click();
await tick(5);
assert(pickerItemNames().join("|") ===
  [T.t("agent_target_server"), "laptop", T.t("agent_target_offline_name", { name: "mac" })].join("|"),
  "target picker labels mark offline nodes");
assert(pickerItem(T.t("agent_target_server")).getAttribute("aria-pressed") === "true", "current target marked");
assert(pickerItem("laptop").getAttribute("aria-pressed") === "false", "other target not marked");
assert(!dirInput(), "form fields hidden while picker open");
assert(sheetEl().querySelector("textarea").closest(".agent-block").hidden, "task block hidden while picker open");
layerButton(T.t("picker_back")).click();
await tick(5);
assert(sheetPickRow(T.t("agent_target")) && sheetEl().querySelector("textarea").value === "Keep me", "picker back restores composer with typed task");
assert(countReq("run.options") === optionsBeforePicker && countReq("run.browse") === browseBeforePicker, "inline picker keeps loaded options and browse");
sheetPickRow(T.t("agent_agent")).click();
await tick(5);
assert(pickerItemNames().join("|") === [T.t("agent_auto"), "Builder", "Planner"].join("|"), "agent picker lists Auto and live agents");
layerButton(T.t("picker_back")).click();
await tick(5);
sheetPickRow(T.t("agent_model")).click();
await tick(5);
assert(pickerItemNames().join("|") === [T.t("agent_auto"), "Acme Fast", "Acme Think", "Acme Wide"].join("|"), "model picker lists Auto and all live models");
assert(sheetEl().querySelector(".picker-search").hidden, "short picker hides search");
layerButton(T.t("picker_back")).click();
await tick(5);
assert(dirInput().value === "/srv/work", "composer shows target default directory in editable input");
assert(sheetText().includes(T.t("agent_working_dir_hint")) && sheetText().includes(T.t("agent_target_hint")), "directory and target help shown");
assert(browseText().includes("app") && browseText().includes("docs"), "folder preview shown after options retry");
assert(sameJson(lastReq("run.browse").args, { target: "server", path: "/srv/work" }), "initial browse uses server default directory");
assert(!textOf(view()).includes("progress"), "no fake progress on work page");
await closeComposerWithButton();
resetAgentDraft();

/* ---------- 1b. many models search and outdated node warning ---------- */
const bigModels = MODELS.concat([
  { key: "zeta/one", name: "Zeta One", variants: [] },
  { key: "zeta/two", name: "Zeta Two", variants: ["fast"] },
  { key: "zeta/three", name: "Zeta Three", variants: [] },
  { key: "zeta/four", name: "Zeta Four", variants: [] },
  { key: "zeta/five", name: "Zeta Five", variants: [] },
  { key: "zeta/six", name: "Zeta Six", variants: [] },
]);
enqueue("run.options", Object.assign(optionsResponse(), {
  models: bigModels,
  targets: [{ id: "server", name: "server", online: true, working_dir: "/srv/work" }],
  outdated_nodes: ["macbook-air-maivand-1"],
}));
enqueue("run.browse", browseResponse());
pageButton("New agent task").click();
await tick(30);
assert(sheetText().includes(T.t("agent_target_outdated_nodes", { names: "macbook-air-maivand-1" })), "outdated node warning shown");
assert(sheetText().includes(T.t("agent_model_list_hint", { n: bigModels.length })), "large model catalog count shown");
const optionsBeforeBigPicker = countReq("run.options");
sheetPickRow(T.t("agent_target")).click();
await tick(5);
const outdatedItem = pickerItem("macbook-air-maivand-1");
assert(outdatedItem.disabled, "outdated node shown disabled in target picker");
assert(outdatedItem.textContent.includes(T.t("agent_target_needs_update")), "outdated node explains update");
layerButton(T.t("picker_back")).click();
await tick(5);
sheetPickRow(T.t("agent_model")).click();
await tick(5);
const searchBox = sheetEl().querySelector(".picker-search");
assert(searchBox && !searchBox.hidden, "model picker shows search for many models");
const modelSearch = searchBox.querySelector("input");
modelSearch.value = "zeta";
modelSearch.dispatch("input");
await tick(5);
assert(sheetText().includes("Zeta One") && !sheetText().includes("Acme Fast"), "model search filters list");
pickerItem("Zeta One").click();
assert(T.store.agentDraft.model === "zeta/one", "searchable model picker updates draft");
assert(countReq("run.options") === optionsBeforeBigPicker, "picker selection does not refetch options");
assert(textOf(sheetPickRow(T.t("agent_model"))).includes("Zeta One"), "picked model shown on row");
await closeComposerWithButton();
resetAgentDraft();

/* ---------- 2. targets, live directory preview, effort variants, confirmation, timeout, retry, guard ---------- */
let sheet = await openComposer();
{
  const dir = dirInput();
  assert(dir && dir.value === "/srv/work", "server directory input ready");
  assert(sameJson(lastReq("run.browse").args, { target: "server", path: "/srv/work" }), "server browse request exact");

  /* Clicking a subfolder browses it immediately. */
  enqueue("run.browse", browseResponse({
    path: "/srv/work/docs", directory: "/srv/work/docs",
    entries: [{ name: "guide", path: "/srv/work/docs/guide" }],
  }));
  const docs = folderButton("/srv/work/docs");
  assert(docs, "folder entry button rendered");
  docs.click();
  await tick(30);
  assert(dir.value === "/srv/work/docs" && T.store.agentDraft.working_dir === "/srv/work/docs", "folder click fills directory");
  assert(sameJson(lastReq("run.browse").args, { target: "server", path: "/srv/work/docs" }), "folder click browses picked directory");
  assert(browseText().includes("guide"), "picked folder preview rendered");

  /* Typing is debounced, then missing paths offer prefix suggestions. */
  const browseBefore = countReq("run.browse");
  setDir("/srv/work/ap");
  await tick(40);
  assert(countReq("run.browse") === browseBefore, "browse waits for typing debounce");
  assert(browseText().includes(T.t("browse_loading")), "browse loading state shown");
  enqueue("run.browse", browseResponse({
    path: "/srv/work/ap", exists: false, directory: "/srv/work",
    entries: [
      { name: "app", path: "/srv/work/app" },
      { name: "docs", path: "/srv/work/docs" },
    ],
    suggestions: [{ name: "app", path: "/srv/work/app" }],
  }));
  await tick(200);
  assert(countReq("run.browse") === browseBefore + 1, "debounced browse called once");
  assert(sameJson(lastReq("run.browse").args, { target: "server", path: "/srv/work/ap" }), "typed path sent to browse");
  assert(browseText().includes(T.t("browse_missing", { path: "/srv/work/ap", directory: "/srv/work" })), "missing path explanation shown");
  const suggestion = folderButton("/srv/work/app");
  assert(suggestion, "matching folder suggestion rendered");

  /* Suggestion click fills path and browses immediately. */
  enqueue("run.browse", browseResponse({
    path: "/srv/work/app", directory: "/srv/work/app",
    entries: [{ name: "src", path: "/srv/work/app/src" }],
  }));
  suggestion.click();
  await tick(30);
  assert(dir.value === "/srv/work/app" && T.store.agentDraft.working_dir === "/srv/work/app", "suggestion fills directory");
  assert(sameJson(lastReq("run.browse").args, { target: "server", path: "/srv/work/app" }), "suggestion browses selected path");
  assert(browseText().includes("src"), "suggested folder preview rendered");

  /* A slower older browse response cannot overwrite a newer one. */
  let releaseOldBrowse;
  const oldBrowseGate = new Promise((resolve) => { releaseOldBrowse = resolve; });
  enqueue("run.browse", async () => {
    await oldBrowseGate;
    return browseResponse({
      path: "/srv/work/old", directory: "/srv/work",
      entries: [{ name: "old-only", path: "/srv/work/old-only" }],
    });
  });
  setDir("/srv/work/old");
  await tick(220);
  assert(browseText().includes(T.t("browse_loading")), "older browse still in flight");
  enqueue("run.browse", browseResponse({
    path: "/srv/work/new", directory: "/srv/work",
    entries: [{ name: "new-only", path: "/srv/work/new-only" }],
  }));
  setDir("/srv/work/new");
  await tick(220);
  assert(browseText().includes("new-only") && !browseText().includes("old-only"), "newer browse result shown");
  releaseOldBrowse();
  await tick(30);
  assert(browseText().includes("new-only") && !browseText().includes("old-only"), "stale browse response ignored");

  /* Selecting a node resets directory to node default and browses it. */
  enqueue("run.browse", browseResponse({
    target: "node:laptop", path: "/Users/me/work", directory: "/Users/me/work",
    entries: [{ name: "project", path: "/Users/me/work/project" }],
  }));
  chooseComposer(T.t("agent_target"), "laptop");
  await tick(30);
  assert(T.store.agentDraft.target === "node:laptop" && T.store.agentDraft.working_dir === "/Users/me/work", "node target resets directory");
  assert(dirInput().value === "/Users/me/work", "node directory input filled");
  assert(sameJson(lastReq("run.browse").args, { target: "node:laptop", path: "/Users/me/work" }), "node browse uses selected target");
  assert(browseText().includes("project"), "node directory preview rendered");

  /* Timeout error and manual retry while typing on a node. */
  enqueue("run.browse", { ok: false, say: "browse_timeout", code: "browse_timeout" });
  setDir("/Users/me/projects");
  await tick(220);
  assert(browseText().includes(T.t("browse_timeout")), "node browse timeout translated");
  enqueue("run.browse", browseResponse({
    target: "node:laptop", path: "/Users/me/projects", directory: "/Users/me/projects",
    entries: [{ name: "api", path: "/Users/me/projects/api" }],
  }));
  const browseRetry = allEls(sheetEl().querySelector(".agent-browse")).find((el) =>
    el.tagName === "BUTTON" && el.textContent.trim() === T.t("agent_retry"));
  assert(browseRetry, "browse retry offered");
  browseRetry.click();
  await tick(30);
  assert(sameJson(lastReq("run.browse").args, { target: "node:laptop", path: "/Users/me/projects" }), "browse retry reuses node target and typed path");
  assert(browseText().includes("api"), "node browse retry preview rendered");

  /* Generic browse failure is translated; Enter triggers an immediate browse. */
  enqueue("run.browse", { ok: false, say: "browse_failed", code: "browse_failed" });
  setDir("/Users/me/broken", "keydown", { key: "Enter" });
  await tick(30);
  assert(browseText().includes(T.t("browse_failed")), "browse_failed translated");

  /* Offline node is selectable, explains missing browse, keeps path editable. */
  enqueue("run.browse", { ok: false, say: "node_offline", code: "node_offline" });
  chooseComposer(T.t("agent_target"), T.t("agent_target_offline_name", { name: "mac" }));
  await tick(30);
  assert(T.store.agentDraft.target === "node:mac", "offline node selectable");
  assert(dirInput().value === "/Users/me/offline", "offline node resets to its directory");
  assert(sheetText().includes(T.t("agent_target_offline_hint")), "offline target warning shown");
  assert(browseText().includes(T.t("browse_node_offline")), "offline browse error explained");
  assert(!dirInput().disabled, "offline node directory remains editable");
  fillTask("offline queue task");
  assert(!layerButton("Review").disabled, "offline node can still prepare/queue");

  /* Switching back to server resets directory and preview again. */
  enqueue("run.browse", browseResponse());
  chooseComposer(T.t("agent_target"), T.t("agent_target_server"));
  await tick(30);
  assert(T.store.agentDraft.target === "server" && dirInput().value === "/srv/work", "server target resets directory");
  assert(sheetText().includes(T.t("agent_target_hint")), "server target hint restored");
  assert(browseText().includes("docs"), "server preview restored");
}
await closeComposerWithButton();
resetAgentDraft();

/* Confirmation round-trip, real effort variants, timeout, same-token retry, double-click guard. */
sheet = await openComposer();
const exactTask = "  First line\nSecond <b>line</b> & more  ";
const taskInput = fillTask(exactTask);
assert(taskInput.value === exactTask, "task text kept exactly in input");
assert(sheetText().includes(exactTask.length + " / 4000"), "character counter updates");
{
  const expectedAuto = [T.t("agent_effort_default_named", { value: "max" }), "fast", "max"];
  assert(effortRadios().map((el) => el.textContent.trim()).join("|") === expectedAuto.join("|"), "auto model shows real variants and default");
  const defaultRadio = effortRadio(T.t("agent_effort_default_named", { value: "max" }));
  assert(defaultRadio.getAttribute("aria-checked") === "true", "auto default effort checked");
  defaultRadio.dispatch("keydown", { key: "ArrowRight" });
  assert(T.store.agentDraft.effort === "fast", "arrow key switches real effort variant");
  assert(effortRadio("fast").getAttribute("aria-checked") === "true", "fast effort checked");
  effortRadio("max").click();
  assert(T.store.agentDraft.effort === "max", "variant click updates effort");

  chooseComposer(T.t("agent_agent"), "Builder");
  chooseComposer(T.t("agent_model"), "Acme Fast");
  assert(T.store.agentDraft.effort === "", "switching model clears old effort");
  assert(effortRadios().length === 0 && sheetText().includes(T.t("agent_effort_none")), "model without variants shows no effort choices");
  chooseComposer(T.t("agent_model"), "Acme Think");
  assert(effortRadios().map((el) => el.textContent.trim()).join("|") ===
    [T.t("agent_model_default"), "fast", "max"].join("|"), "explicit model shows its own variants");
  assert(T.store.agentDraft.effort === "", "model switch leaves default effort");
  effortRadio("max").click();
  assert(T.store.agentDraft.model === "acme/think" && T.store.agentDraft.effort === "max", "draft keeps base model and real effort");
}
const serverPreviewTask = "First line\nSecond <b>line</b> & more";
const serverReason = "Touches files outside the workspace.\nBe careful.";
const prepareBefore = countReq("run.prepare");
enqueue("run.prepare", previewResponse({
  token: "tok-1", task: serverPreviewTask, effort: "max", agent: "build",
  model: "acme/think", target: "server", target_name: "server",
  working_dir: "/srv/work", reason: serverReason,
}));
const reviewBtn = layerButton("Review");
assert(reviewBtn && !reviewBtn.disabled, "review enabled with catalog");
reviewBtn.click();
await tick(30);
assert(sheetText().includes(T.t("agent_confirm_title")), "confirmation opens");
assert(countReq("run.prepare") === prepareBefore + 1, "prepare called once");
const prepareReq = lastReq("run.prepare");
assert(keysExact(prepareReq.args, ["task", "effort", "agent", "model", "target", "working_dir"]), "prepare sends exact new contract keys");
assert(!Object.prototype.hasOwnProperty.call(prepareReq.args, "variant"), "prepare never sends a variant key");
assert(prepareReq.args.task === exactTask, "prepare sends exact task input");
assert(prepareReq.args.effort === "max" && prepareReq.args.agent === "build", "prepare sends real effort and agent");
assert(prepareReq.args.model === "acme/think", "prepare sends base model only");
assert(prepareReq.args.target === "server" && prepareReq.args.working_dir === "/srv/work", "prepare sends target and chosen directory");
const confirmSheet = sheetEl();
assert(confirmSheet.getAttribute("role") === "dialog" && confirmSheet.getAttribute("aria-modal") === "true", "confirmation dialog semantics");
const confirmTitle = confirmSheet.querySelector("h3");
assert(confirmTitle && confirmSheet.getAttribute("aria-labelledby") === confirmTitle.id, "confirmation labelled by heading");
assert(!confirmSheet.querySelector("textarea") && !confirmSheet.querySelector("select") && !confirmSheet.querySelector("input"), "confirmation is read-only");
assert(sheetText().includes(T.t("agent_warning_access")), "broad selected-machine access warning shown");
assert(confirmSheet.querySelector(".agent-text").textContent === serverPreviewTask, "confirmation shows exact server task with line breaks");
const riskP = confirmSheet.querySelector(".agent-risk p");
assert(riskP && riskP.textContent === serverReason, "exact server reason shown with line breaks");
assert(sheetText().includes(T.t("agent_risk")), "risk reason labelled");
let facts = factsMap();
assert(facts[T.t("agent_target")] && facts[T.t("agent_target")].text === T.t("agent_target_server"), "server target shown");
assert(facts[T.t("agent_working_dir")] && facts[T.t("agent_working_dir")].text === "/srv/work", "server working directory shown on confirmation");
assert(facts[T.t("agent_agent")].text.includes("Builder") && facts[T.t("agent_agent")].text.includes("build"), "friendly and canonical agent shown");
assert(facts[T.t("agent_model")].text.includes("Acme Think") && facts[T.t("agent_model")].text.includes("acme/think"), "friendly and canonical model shown");
assert(facts[T.t("agent_model")].node.querySelector("code.agent-id").textContent === "acme/think", "canonical base model shown without variant");
assert(facts[T.t("agent_effort")] && facts[T.t("agent_effort")].text === "max", "real effort variant shown");
assert(!facts[T.t("agent_variant")], "separate variant fact removed");

/* Confirmation timeout: ambiguous, same token, no auto prepare. */
enqueue("run.confirm", new Error("network timeout"));
layerButton("Start task").click();
await tick(30);
assert(countReq("run.prepare") === prepareBefore + 1, "no automatic prepare after timeout");
assert(countReq("run.confirm") === 1, "first confirmation request sent once");
assert(keysExact(lastReq("run.confirm").args, ["token"]), "confirmation sends only token");
assert(lastReq("run.confirm").args.token === "tok-1", "confirmation uses returned preview token");
assert(sheetText().includes(T.t("agent_uncertain")), "uncertain outcome explained");
assert(layerButton("Retry confirmation") && layerButton("Close"), "same-token retry and close offered");
assert(!layerButton("Edit task") && !layerButton("Start task"), "no edit/new start offered while uncertain");
assert(T.store.agentDraft.task === exactTask, "draft kept after timeout");

/* Retry keeps token; double-click guarded; sheet locked while in flight. */
let releaseConfirm;
const confirmGate = new Promise((resolve) => { releaseConfirm = resolve; });
enqueue("run.confirm", async () => {
  await confirmGate;
  return confirmSuccess(42, false);
});
const retryBtn = layerButton("Retry confirmation");
retryBtn.dispatch("click");
retryBtn.dispatch("click");
await tick(10);
assert(countReq("run.confirm") === 2, "double click sent only one retry");
assert(lastReq("run.confirm").args.token === "tok-1", "retry reused exact same token");
layer().querySelector(".shade").click();
doc.dispatch("keydown", { key: "Escape" });
await tick(5);
assert(!!sheetEl(), "confirmation cannot be dismissed while confirm is in flight");
releaseConfirm();
await tick(40);
assert(!sheetEl(), "sheet closed on confirmed success");
assert(textOf(doc.getElementById("toast")).includes(T.t("agent_started")), "success toast shown");
assert(allEls(doc.getElementById("toast")).some((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("run_view")), "toast View action present");
assert(sameJson(T.store.agentDraft, T.emptyAgentDraft()), "draft reset after success");
assert(countReq("run.prepare") === prepareBefore + 1, "still only one prepare for the launch");
assert(countReq("run.confirm") === 2, "no extra confirmation submitted");
resetAgentDraft();

/* ---------- 3. malformed preview fails closed; prepare error translations ---------- */
await openComposer();
fillTask("Draft task");
chooseComposer(T.t("agent_agent"), "Builder");
chooseComposer(T.t("agent_model"), "Acme Think");
effortRadio("max").click();
assert(T.store.agentDraft.target === "server" && T.store.agentDraft.working_dir === "/srv/work" &&
  T.store.agentDraft.effort === "max" && T.store.agentDraft.model === "acme/think" &&
  T.store.agentDraft.agent === "build", "draft set for preview validation tests");
const malformed = [
  ["missing token", (p) => { delete p.token; }],
  ["token wrong type", (p) => { p.token = 42; }],
  ["blank token", (p) => { p.token = "   "; }],
  ["missing expires_at", (p) => { delete p.expires_at; }],
  ["expires_at wrong type", (p) => { p.expires_at = "9999999999"; }],
  ["missing task", (p) => { delete p.task; }],
  ["task wrong type", (p) => { p.task = 42; }],
  ["effort wrong type", (p) => { p.effort = 7; }],
  ["missing agent", (p) => { delete p.agent; }],
  ["agent wrong type", (p) => { p.agent = null; }],
  ["missing model", (p) => { delete p.model; }],
  ["model wrong type", (p) => { p.model = ["acme/think"]; }],
  ["malformed model key", (p) => { p.model = "acme/think/max/extra"; }],
  ["model includes variant", (p) => { p.model = "acme/think/max"; }],
  ["missing reason", (p) => { delete p.reason; }],
  ["reason wrong type", (p) => { p.reason = null; }],
  ["missing working_dir", (p) => { delete p.working_dir; }],
  ["blank working_dir", (p) => { p.working_dir = "   "; }],
  ["relative working_dir", (p) => { p.working_dir = "relative/path"; }],
  ["working_dir wrong type", (p) => { p.working_dir = ["/srv/work"]; }],
  ["missing target", (p) => { delete p.target; }],
  ["target wrong type", (p) => { p.target = 7; }],
  ["blank target", (p) => { p.target = "   "; }],
  ["missing target_name", (p) => { delete p.target_name; }],
  ["blank target_name", (p) => { p.target_name = "   "; }],
  ["target_name wrong type", (p) => { p.target_name = null; }],
];
for (const [label, mutate] of malformed) {
  const response = previewResponse({
    token: "tok-bad", task: "Draft task", effort: "max", agent: "build",
    model: "acme/think", target: "server", target_name: "server", working_dir: "/srv/work",
  });
  mutate(response);
  const before = countReq("run.prepare");
  enqueue("run.prepare", response);
  const review = layerButton("Review");
  assert(review && !review.disabled, "review ready before " + label);
  review.click();
  await tick(30);
  assert(countReq("run.prepare") === before + 1, "prepare attempted for " + label);
  assert(!!sheetEl(), "composer remains open for " + label);
  assert(!sheetText().includes(T.t("agent_confirm_title")), "no confirmation offered for " + label);
  assert(!layerButton("Start task"), "start button absent for " + label);
  assert(sheetText().includes(T.t("agent_no_preview")), "fail-closed message shown for " + label);
  const ta = sheetEl().querySelector("textarea");
  assert(ta && ta.value === "Draft task", "task retained for " + label);
  assert(layerButton("Review") && !layerButton("Review").disabled, "review usable again after " + label);
}
assert(keysExact(lastReq("run.prepare").args, ["task", "effort", "agent", "model", "target", "working_dir"]), "prepare args still exact after malformed responses");
assert(lastReq("run.prepare").args.model === "acme/think" && lastReq("run.prepare").args.effort === "max", "draft base model and variant still sent separately after malformed responses");

const prepareErrors = [
  ["invalid_request", T.t("agent_invalid_request")],
  ["invalid_task", T.t("agent_invalid_task")],
  ["invalid_effort", T.t("agent_invalid_effort")],
  ["invalid_agent", T.t("agent_invalid_agent")],
  ["invalid_model", T.t("agent_invalid_model")],
  ["invalid_target", T.t("agent_invalid_target")],
  ["invalid_working_dir", T.t("agent_invalid_working_dir")],
  ["unavailable", T.t("agent_unavailable")],
  ["failed", T.t("agent_prepare_error")],
  ["stale", T.t("agent_prepare_stale")],
];
for (const [code, expected] of prepareErrors) {
  enqueue("run.prepare", { ok: false, say: code, code });
  layerButton("Review").click();
  await tick(30);
  assert(!sheetText().includes(T.t("agent_confirm_title")), "no confirmation for prepare code " + code);
  assert(sheetText().includes(expected), "translated prepare error for " + code);
  assert(sheetEl().querySelector("textarea").value === "Draft task", "draft kept for prepare code " + code);
  assert(layerButton("Review") && !layerButton("Review").disabled, "form usable after prepare code " + code);
}
enqueue("run.prepare", { ok: false, say: "invalid_model" });
layerButton("Review").click();
await tick(30);
assert(sheetText().includes(T.t("agent_invalid_model")), "say fallback works when code is absent");
await closeComposerWithButton();
resetAgentDraft();

/* ---------- 4. no draft fallback; confirmation_unknown; replay; unavailable uncertain; auto model ---------- */
await openComposer();
fillTask("Draft task");
chooseComposer(T.t("agent_agent"), "Builder");
chooseComposer(T.t("agent_model"), "Acme Think");
effortRadio("max").click();
const prepareBeforeNoFallback = countReq("run.prepare");
enqueue("run.prepare", previewResponse({
  token: "tok-server", expires_at: 1234.5, task: "Server\nexact task", effort: "",
  agent: "plan", model: "acme/fast", target: "node:laptop", target_name: "laptop",
  working_dir: "/srv/other", reason: "Server reason\nsecond line",
}));
layerButton("Review").click();
await tick(30);
const noFallbackReq = lastReq("run.prepare");
assert(noFallbackReq.args.model === "acme/think" && noFallbackReq.args.effort === "max" && noFallbackReq.args.agent === "build", "prepare used draft selections");
assert(noFallbackReq.args.target === "server" && noFallbackReq.args.working_dir === "/srv/work", "prepare used draft target and directory");
assert(sheetText().includes(T.t("agent_confirm_title")), "confirmation open for server-different preview");
assert(sheetEl().querySelector(".agent-text").textContent === "Server\nexact task", "preview task shown exactly, not draft");
assert(sheetEl().querySelector(".agent-risk p").textContent === "Server reason\nsecond line", "preview reason shown exactly, not draft");
facts = factsMap();
assert(facts[T.t("agent_target")].text === "laptop", "preview target node used, not draft server");
assert(facts[T.t("agent_working_dir")].text === "/srv/other", "preview working dir used, not draft");
assert(facts[T.t("agent_effort")].text === T.t("agent_model_default"), "preview default effort used, not draft variant");
assert(facts[T.t("agent_agent")].text.includes("Planner") && facts[T.t("agent_agent")].text.includes("plan"), "preview agent used with canonical id");
assert(facts[T.t("agent_model")].text.includes("Acme Fast") && facts[T.t("agent_model")].text.includes("acme/fast"), "preview model used with canonical id");
assert(!facts[T.t("agent_variant")], "no variant fact displayed");
const noFallbackText = sheetText();
assert(!noFallbackText.includes("Draft task") && !noFallbackText.includes("Builder") && !noFallbackText.includes("acme/think") && !noFallbackText.includes("max") && !noFallbackText.includes("/srv/work"), "no draft values leak into confirmation");

const confirmBeforeUnknown = countReq("run.confirm");
enqueue("run.confirm", { ok: false, say: "confirmation_unknown", code: "confirmation_unknown" });
layerButton("Start task").click();
await tick(30);
assert(countReq("run.confirm") === confirmBeforeUnknown + 1, "confirmation_unknown submitted once");
assert(lastReq("run.confirm").args.token === "tok-server", "confirmation_unknown used returned preview token");
assert(sheetText().includes(T.t("agent_uncertain")), "confirmation_unknown treated as uncertain");
assert(layerButton("Retry confirmation") && layerButton("Close"), "confirmation_unknown offers only retry and close");
assert(!layerButton("Edit task") && !layerButton("Start task"), "confirmation_unknown does not invite editing or a new start");
assert(countReq("run.prepare") === prepareBeforeNoFallback + 1, "no fresh preview created after confirmation_unknown");

enqueue("run.confirm", confirmSuccess(77, true));
layerButton("Retry confirmation").click();
await tick(30);
assert(countReq("run.confirm") === confirmBeforeUnknown + 2, "same-token replay submitted once");
assert(sameJson(lastReq("run.confirm").args, { token: "tok-server" }), "replay reused exact same token");
assert(countReq("run.prepare") === prepareBeforeNoFallback + 1, "replay created no new prepare");
assert(!sheetEl(), "reused confirmation success closes sheet");
assert(textOf(doc.getElementById("toast")).includes(T.t("agent_started")), "success toast shown for reused confirm");

/* Auto model uses its real variants/default; empty values display Auto. */
resetAgentDraft();
await openComposer();
chooseComposer(T.t("agent_model"), "Acme Think");
effortRadio("max").click();
assert(T.store.agentDraft.effort === "max", "variant chosen before resetting model");
chooseComposer(T.t("agent_model"), T.t("agent_auto"));
assert(T.store.agentDraft.model === "" && T.store.agentDraft.effort === "", "switching to auto model clears variant");
assert(effortRadios().map((el) => el.textContent.trim()).join("|") ===
  [T.t("agent_effort_default_named", { value: "max" }), "fast", "max"].join("|"), "auto model shows catalog variants again");
assert(effortRadio(T.t("agent_effort_default_named", { value: "max" })).getAttribute("aria-checked") === "true", "auto default selected after reset");
fillTask("Auto task");
const autoPrepareBefore = countReq("run.prepare");
enqueue("run.prepare", previewResponse({
  token: "tok-auto", task: "Auto task", target: "server", target_name: "server",
  working_dir: "/srv/work", effort: "", agent: "", model: "",
}));
layerButton("Review").click();
await tick(30);
const autoReq = lastReq("run.prepare");
assert(countReq("run.prepare") === autoPrepareBefore + 1, "auto prepare called once");
assert(keysExact(autoReq.args, ["task", "effort", "agent", "model", "target", "working_dir"]), "auto prepare args exact");
assert(autoReq.args.task === "Auto task" && autoReq.args.effort === "", "auto prepare sends empty effort for default");
assert(autoReq.args.agent === "" && autoReq.args.model === "", "auto prepare sends empty agent and model");
assert(autoReq.args.target === "server" && autoReq.args.working_dir === "/srv/work", "auto prepare sends target and directory");
facts = factsMap();
assert(facts[T.t("agent_target")].text === T.t("agent_target_server"), "server target fact shown for auto");
assert(facts[T.t("agent_working_dir")].text === "/srv/work", "working dir fact shown for auto");
assert(facts[T.t("agent_effort")].text === T.t("agent_model_default") && facts[T.t("agent_effort")].node.classList.contains("auto"), "empty effort labelled Default");
assert(facts[T.t("agent_agent")].text === T.t("agent_effective_auto") && facts[T.t("agent_agent")].node.classList.contains("auto"), "empty effective agent labelled Auto");
assert(facts[T.t("agent_model")].text === T.t("agent_effective_auto") && facts[T.t("agent_model")].node.classList.contains("auto"), "empty effective model labelled Auto");

const confirmBeforeUnavailable = countReq("run.confirm");
enqueue("run.confirm", { ok: false, say: "unavailable", code: "unavailable" });
layerButton("Start task").click();
await tick(30);
assert(countReq("run.confirm") === confirmBeforeUnavailable + 1, "unavailable confirm submitted once");
assert(lastReq("run.confirm").args.token === "tok-auto", "unavailable confirm kept preview token");
assert(sheetText().includes(T.t("agent_uncertain")), "unavailable during confirmation treated as uncertain");
assert(layerButton("Retry confirmation") && layerButton("Close") && !layerButton("Edit task"), "unavailable offers retry/close only");
assert(countReq("run.prepare") === autoPrepareBefore + 1, "unavailable created no fresh preview");
layerButton("Close").click();
await tick(250);
assert(!sheetEl(), "close leaves finite uncertain confirmation closed");
assert(countReq("run.prepare") === autoPrepareBefore + 1, "closing uncertain confirmation creates no prepare");

/* Auto model variant selection is sent as real effort while model stays empty. */
resetAgentDraft();
await openComposer();
effortRadio("fast").click();
assert(T.store.agentDraft.effort === "fast", "auto model variant selected");
fillTask("Auto variant");
enqueue("run.prepare", previewResponse({
  token: "tok-auto-variant", task: "Auto variant", effort: "fast",
  target: "server", target_name: "server", working_dir: "/srv/work",
  agent: "", model: "",
}));
layerButton("Review").click();
await tick(30);
const autoVariantReq = lastReq("run.prepare");
assert(autoVariantReq.args.effort === "fast" && autoVariantReq.args.model === "", "auto model variant sent as effort with base model");
assert(sheetText().includes(T.t("agent_confirm_title")), "auto variant confirmation opens");
facts = factsMap();
assert(facts[T.t("agent_effort")].text === "fast", "auto variant echoed on confirmation");
assert(facts[T.t("agent_model")].text === T.t("agent_effective_auto"), "auto model still shown as Auto");
layer().querySelector(".shade").click();
await tick(250);
assert(!sheetEl(), "auto variant confirmation closed via shade");
resetAgentDraft();

/* ---------- 5. definitive confirmation errors return to edit without auto prepare ---------- */
const definitive = [
  ["confirmation_expired", T.t("agent_preview_expired")],
  ["confirmation_changed", T.t("agent_confirm_changed")],
  ["confirmation_failed", T.t("agent_confirm_failed")],
  ["start_failed", T.t("agent_start_failed")],
];
for (const [code, expected] of definitive) {
  resetAgentDraft();
  await openComposer();
  const task = "Definitive " + code;
  fillTask(task);
  enqueue("run.prepare", previewResponse({ token: "tok-" + code, task }));
  layerButton("Review").click();
  await tick(30);
  assert(sheetText().includes(T.t("agent_confirm_title")), "confirmation open for " + code);
  const before = countReq("run.prepare");
  enqueue("run.confirm", { ok: false, say: code, code });
  layerButton("Start task").click();
  await tick(30);
  assert(lastReq("run.confirm").args.token === "tok-" + code, "confirmation used token for " + code);
  assert(sheetText().includes(expected), "definitive message shown for " + code);
  assert(layerButton("Edit task") && layerButton("Close"), "return-to-edit and close offered for " + code);
  assert(!layerButton("Retry confirmation") && !layerButton("Start task"), "no retry confirmation for " + code);
  assert(countReq("run.prepare") === before, "definitive failure makes no fresh preview for " + code);
  enqueue("run.options", optionsResponse());
  enqueue("run.browse", browseResponse());
  layerButton("Edit task").click();
  await tick(30);
  const ta = sheetEl().querySelector("textarea");
  assert(ta && ta.value === task, "return to edit preserves task for " + code);
  assert(sheetText().includes(T.t("agent_new_title")), "composer reopened for " + code);
  assert(countReq("run.prepare") === before, "return to edit does not auto prepare for " + code);
  await closeComposerWithButton();
}

/* ---------- 6. run panel, cancellation wording, legacy fallback, existing work controls ---------- */
const workData = {
  tasks: [], done: [], reminders: [], goals: null,
  work: {
    sessions: [{ title: "Live session" }],
    running: [
      { id: 77, title: "Agent job" },
      { id: 78, title: "Second job" },
      { id: 10, title: "No cancel job" },
      { id: 79, title: "Finished in run" },
      { id: 11, title: "Cancel asked job" },
    ],
    failed: [{ id: 80, title: "Broken job" }],
    done: [{ id: 81, title: "Finished job", ok: true }],
  },
};
screenData = clone(workData);
T.store.cache.plan = { data: clone(workData), json: JSON.stringify(screenData) };
T.store.segment = "work";
T.draw("");
const workText = textOf(view());
assert(workText.includes("Live session") && workText.includes(T.t("sessions")), "sessions still rendered");
assert(workText.includes("Broken job") && workText.includes("Finished job"), "failed and done jobs still rendered");
assert(pageButton("Stop everything") && pageButton("Retry") && pageButton("Dismiss"), "existing work controls preserved");
assert(!workText.includes(T.t("needs_attention")) && !view().querySelector(".unresolved-list"), "missing unresolved defaults to no section");
const runningRow = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "Agent job" }));
assert(!!runningRow, "running row is a labelled selectable button");

/* requested outcome + exact wording */
enqueue("run.get", runGetBody(77, "running", { can_cancel: true }));
runningRow.click();
await tick(30);
assert(sameJson(lastReq("run.get").args, { id: 77 }), "row selection calls run.get with job id");
assert(sheetText().includes(T.t("run_status_running")), "running status shown from flat run.get");
assert(layerButton("Request cancellation"), "cancel shown when can_cancel true");
assert(!sheetText().includes("%"), "no fabricated progress percentages");
assert(T.t("run_cancel_requested") === "Cancellation requested; remote work may still be running", "exact cancellation-requested wording exists");
enqueue("run.cancel", { ok: true, outcome: "requested" });
layerButton("Request cancellation").click();
await tick(30);
assert(sameJson(lastReq("run.cancel").args, { id: 77 }), "run.cancel sends run id");
assert(sheetText().includes("Cancellation requested; remote work may still be running"), "exact cancellation-requested message shown");
assert(!layerButton("Request cancellation") && !layerButton("Retry cancellation"), "no cancel button after request");
assert(!sheetText().toLowerCase().includes("stopped"), "does not claim remote work stopped");
await closeRunPanel();

/* interrupt_failed offers retry, then not_running */
enqueue("run.get", runGetBody(78, "running", { can_cancel: true }));
allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "Second job" })).click();
await tick(30);
enqueue("run.cancel", { ok: true, outcome: "interrupt_failed" });
layerButton("Request cancellation").click();
await tick(30);
assert(layerButton("Retry cancellation"), "interrupt_failed offers retry");
assert(sheetText().includes(T.t("run_cancel_failed")), "interrupt_failed explains remote work may still be running");
assert(!sheetText().includes("Cancellation requested; remote work may still be running"), "interrupt_failed does not claim request accepted");
enqueue("run.cancel", { ok: true, outcome: "not_running" });
layerButton("Retry cancellation").click();
await tick(30);
assert(sheetText().includes(T.t("run_not_running")), "cautious not_running outcome shown");
assert(T.t("run_not_running") === "No controllable live task is available here; its remote state may be unknown.", "not_running copy does not assert stopped state");
assert(!sheetText().includes("The task is not running anymore."), "old not_running wording removed");
assert(!sheetText().toLowerCase().includes("stopped") && !sheetText().includes(T.t("run_still_running")), "not_running does not claim work stopped or still running");
assert(!layerButton("Retry cancellation") && !layerButton("Request cancellation"), "no cancel controls after not_running");
await closeRunPanel();

/* can_cancel false hides cancel */
enqueue("run.get", runGetBody(10, "running", { can_cancel: false }));
allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "No cancel job" })).click();
await tick(30);
assert(!layerButton("Request cancellation"), "cancel hidden when can_cancel false");
assert(sheetText().includes(T.t("run_still_running")), "still-running state explained");
await closeRunPanel();

/* terminal flat result with line breaks */
enqueue("run.get", runGetBody(79, "done", { result: "All good\nsecond line" }));
allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "Finished in run" })).click();
await tick(30);
const resultCode = sheetEl().querySelector(".code");
assert(resultCode && resultCode.textContent === "All good\nsecond line", "flat run result preserves line breaks");
assert(!layerButton("Request cancellation"), "no cancel button for terminal run");
await closeRunPanel();

/* cancel_requested from server is displayed without a cancel button */
enqueue("run.get", runGetBody(11, "running", { can_cancel: true, cancel_requested: true }));
allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "Cancel asked job" })).click();
await tick(30);
assert(sheetText().includes("Cancellation requested; remote work may still be running"), "server cancel_requested shows exact wording");
assert(!layerButton("Request cancellation"), "cancel button hidden when already requested");
await closeRunPanel();

/* run.get failure falls back to legacy job.show */
enqueue("run.get", { ok: false, say: "not_found", code: "not_found" });
T.openRunPanel({ id: 90, title: "Legacy job" });
await tick(30);
assert(sheetText().includes(T.t("run_not_found")), "flat run.get not_found error shown");
assert(layerButton("Try again") && layerButton("Show result"), "run error offers retry and legacy result fallback");
const legacyText = "line one\nline <script>alert(1)</script>";
enqueue("job.show", { ok: true, result: legacyText });
layerButton("Show result").click();
await tick(30);
assert(sameJson(lastReq("job.show").args, { id: 90 }), "legacy fallback calls job.show with id");
assert(textOf(sheetEl()).includes(legacyText), "saved result shown with line breaks and literal markup");
assert(layer().querySelectorAll("script").length === 0, "legacy result not parsed as HTML");
assert(allEls().every((el) => !el._raw || !String(el._raw).includes("alert(1)")), "no injected markup from legacy result");
await closeRunPanel();

/* done-row result action still works with job.show */
enqueue("job.show", { ok: true, result: "Legacy done\nline two" });
const doneRow = pageButtonContaining("Finished job");
assert(doneRow, "finished job row selectable");
doneRow.click();
await tick(30);
assert(textOf(sheetEl()).includes("Legacy done\nline two"), "legacy result action shows saved result");
await closeRunPanel();

/* ---------- 7. unresolved work, cancel_requested and unknown run states ---------- */
const unresolvedData = {
  tasks: [], done: [], reminders: [], goals: null,
  work: {
    sessions: [], running: [], failed: [], done: [],
    unresolved: [
      { id: 201, title: "Cancel pending job", status: "cancel_requested" },
      { id: 202, title: "Unknown job", status: "unknown" },
    ],
  },
};
screenData = clone(unresolvedData);
T.store.cache.plan = { data: clone(unresolvedData), json: JSON.stringify(screenData) };
T.draw("");
const unresolvedText = textOf(view());
assert(T.t("needs_attention") === "Needs attention" && unresolvedText.includes(T.t("needs_attention")), "Needs attention section shown");
assert(!unresolvedText.includes(T.t("empty_work")), "unresolved-only work is not shown as empty");
const unresolvedList = view().querySelector(".unresolved-list");
assert(!!unresolvedList, "unresolved list rendered separately");
assert(unresolvedList.querySelectorAll(".pulse").length === 0, "unresolved section is not pulsing");
assert(unresolvedList.querySelectorAll(".unresolved-mark").length === 2, "unresolved rows use static marks");
assert(unresolvedText.includes(T.t("run_status_cancel_requested")) && unresolvedText.includes(T.t("run_status_unknown")), "unresolved rows show localized status labels");
const cancelPendingRow = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "Cancel pending job" }));
const unknownRow = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("run_open_aria", { title: "Unknown job" }));
assert(cancelPendingRow && cancelPendingRow.classList.contains("unresolved-row"), "cancel_requested row is selectable");
assert(unknownRow && unknownRow.classList.contains("unresolved-row"), "unknown row is selectable");

const jobShowBefore = countReq("job.show");
enqueue("run.get", { ok: true, id: 201, status: "cancel_requested", result: "", error: "", can_cancel: true });
cancelPendingRow.click();
await tick(30);
assert(sameJson(lastReq("run.get").args, { id: 201 }), "unresolved row opens run.get with its id");
assert(countReq("job.show") === jobShowBefore, "unresolved row does not call legacy job.show");
assert(sheetText().includes("Cancellation requested; remote work may still be running"), "cancel_requested status implies accepted cancellation wording");
assert(!sheetText().includes(T.t("run_no_result")), "cancel_requested status is not shown as finished without result");
assert(!layerButton("Request cancellation") && !layerButton("Retry cancellation"), "cancel hidden for cancel_requested status even if can_cancel true");
await closeRunPanel();

enqueue("run.get", runGetBody(202, "unknown", { can_cancel: false }));
unknownRow.click();
await tick(30);
assert(sameJson(lastReq("run.get").args, { id: 202 }), "unknown unresolved row opens run.get");
const unknownPill = sheetEl().querySelector(".run-head .pill");
assert(unknownPill && unknownPill.textContent === T.t("run_status_unknown"), "unknown status label shown");
assert(sheetText().includes(T.t("run_state_unknown")), "unknown state explained honestly");
assert(!sheetText().includes(T.t("run_no_result")), "unknown status not shown as finished without result");
assert(!sheetText().includes(T.t("run_still_running")), "unknown status not shown as confirmed still running");
assert(!sheetText().includes(T.t("run_cancel_requested")), "unknown status does not imply cancellation");
assert(!sheetText().includes(T.t("run_status_done")) && !sheetText().includes(T.t("run_status_cancelled")) && !sheetText().includes(T.t("run_status_failed")), "unknown status does not imply completion or failure");
assert(!layerButton("Request cancellation") && !layerButton("Retry cancellation"), "unknown state has no cancellation controls");
await closeRunPanel();

/* ---------- 8. every page renders with representative data ---------- */
function renderPage(screen, data) {
  T.store.problem = "";
  T.store.screen = screen;
  T.store.cache[screen] = { data: clone(data), json: JSON.stringify(data) };
  T.draw("");
  return textOf(view());
}
const weatherFixture = {
  city: "Moscow", temp: -3, sky: "snow", night: false, words: "Snow",
  high: 1, low: -5, feels: -6, humidity: 80, wind: 4,
  sunrise: "08:00", sunset: "17:00",
  hours: [{ at: "2027-01-01T10:00", temp: -3, sky: "snow", night: false }],
  days: [
    { date: "2027-01-01", high: 1, low: -5, sky: "snow", words: "Snow" },
    { date: "2027-01-02", high: 0, low: -6, sky: "clear", words: "Clear" },
  ],
};
const todayText = renderPage("today", {
  hour: 9, date: "Friday", city: "Moscow", weather: weatherFixture,
  attention: [
    { kind: "approvals", count: 1 },
    { kind: "questions", count: 1 },
    { kind: "jobs", count: 2 },
    { kind: "server", count: 1, problems: ["disk"] },
    { kind: "speaker", count: 1 },
  ],
  tasks: [{ id: 1, text: "Task one" }], open: 1, done: 2,
  timeline: [{ time: "10:00", title: "Meeting", kind: "event" }],
  calendar_failed: false,
});
assert(todayText.includes("Task one") && todayText.includes("Meeting") && todayText.includes("Snow"), "today page renders");
assert(todayText.includes(T.t("attention_jobs", { n: 2 })) && todayText.includes(T.t("p_disk")), "today alerts render");

const weatherText = renderPage("weather", {
  city: "Moscow", weather: weatherFixture, available: true,
});
assert(weatherText.includes("Moscow") && weatherText.includes("Humidity") && weatherText.includes("Week"), "weather page renders");

T.store.mode = "command";
const speakerText = renderPage("speaker", { ready: true, rejected: false });
assert(speakerText.includes(T.t("station")) && speakerText.includes(T.t("cmd")), "speaker page renders");
const speakerOffText = renderPage("speaker", { ready: false, rejected: false });
assert(speakerOffText.includes(T.t("speaker_off")), "speaker disconnected page renders");

const moreText = renderPage("more", {
  server: { known: true, problems: [] }, memory: 3,
});
assert(moreText.includes(T.t("server")) && moreText.includes(T.t("memory")), "more page renders");

const serverText = renderPage("server", {
  known: true, problems: ["disk"], disk: 88, memory: 50, failed_units: 1,
  cert: 20, load: 1.23, uptime: "2 h",
  watch: { available: true, paused: false, last: "10:00", problems: ["warn"] },
});
assert(serverText.includes(T.t("bad_title")) && serverText.includes("88%") && serverText.includes("1.23"), "server page renders");

const memoryText = renderPage("memory", {
  available: true,
  facts: [
    { id: 1, text: "I like tea" }, { id: 2, text: "Live in Moscow" },
    { id: 3, text: "Use vim" }, { id: 4, text: "No fish" },
    { id: 5, text: "Morning person" }, { id: 6, text: "Pi is 3.14" },
  ],
});
assert(memoryText.includes("I like tea") && memoryText.includes(T.t("facts", { n: 6 })), "memory page renders");

const settingsText = renderPage("settings", {
  voice: { value: "auto", options: ["off", "auto", "on"] },
  style: { value: "normal", options: ["short", "normal", "detailed"] },
  city: "Moscow", weather: true,
});
assert(settingsText.includes(T.t("voice")) && settingsText.includes(T.t("style")) && settingsText.includes("Moscow"), "settings page renders");

const planData = {
  tasks: [{ id: 11, text: "Plan task" }],
  done: [{ id: 12, text: "Done task" }],
  reminders: [{ id: 21, text: "Call mom", when: "Today 20:00", group: "today", repeat: false, agent: false }],
  goals: {
    items: [{ id: 31, title: "Ship app", about: "Details", status: "active", deadline: "2027-02-01", summary: "", done: 1, total: 2, steps: [{ title: "Step one", status: "done" }] }],
    approvals: [{ id: 41, goal: "Ship app", title: "Deploy", what: "Run deploy", destructive: false }],
    questions: [{ id: 51, goal: "Ship app", question: "Which server?" }],
  },
  work: { sessions: [], running: [], failed: [], done: [], unresolved: [] },
};
T.store.segment = "tasks";
let planText = renderPage("plan", planData);
assert(planText.includes("Plan task") && planText.includes("Done task"), "plan tasks tab renders");
T.store.segment = "reminders";
planText = renderPage("plan", planData);
assert(planText.includes("Call mom") && planText.includes(T.t("today")), "plan reminders tab renders");
T.store.segment = "goals";
planText = renderPage("plan", planData);
assert(planText.includes("Ship app") && planText.includes("Deploy") && planText.includes("Which server?"), "plan goals tab renders");


/* ---------- 9. navigation model, Work defaults, working directory fail-closed ---------- */
const { PAGES, TABS, PARENTS } = await import(new URL("../../../src/matrix_alice/services/miniapp/static/app/state.js", import.meta.url));
assert(sameJson(TABS, ["today", "work", "agents", "system", "settings"]), "five top-level tabs");
for (const name of ["today", "work", "agents", "system", "settings", "plan", "weather", "speaker", "more", "server", "memory"]) {
  assert(PAGES.includes(name), "page registered: " + name);
}
assert(PARENTS.plan === "work" && PARENTS.weather === "today" && PARENTS.speaker === "system"
  && PARENTS.server === "system" && PARENTS.memory === "settings" && PARENTS.more === "settings", "legacy parents map to tabs");

function mountScreen(screen, data, segment) {
  screenData = clone(data);
  T.store.problem = "";
  T.store.screen = screen;
  if (segment !== undefined) T.store.segment = segment;
  T.store.cache[screen] = { data: clone(data), json: JSON.stringify(data) };
  T.draw("");
}
const emptyWork = {
  tasks: [], done: [], reminders: [], goals: null,
  work: { sessions: [], running: [], failed: [], done: [], unresolved: [] },
  working_dir: "/srv/work",
};
mountScreen("work", emptyWork, "bogus");
assert(T.store.segment === "work", "Work defaults to its work segment");
const workEmptyText = textOf(view());
assert(workEmptyText.includes(T.t("agent_working_dir")) && workEmptyText.includes("/srv/work"), "Work shows the server working directory");
assert(pageButton("New agent task"), "Work launcher button present");
const tabButtons = allEls(doc.getElementById("tabs")).filter((el) => el.tagName === "BUTTON");
assert(tabButtons.map((b) => b.dataset.tab).join(",") === "today,work,agents,system,settings", "tab bar renders five tabs");
assert(tabButtons.find((b) => b.dataset.tab === "work").getAttribute("aria-current") === "page", "Work tab marked current");

resetAgentDraft();
await openComposer();
await closeComposerWithButton();
/* A server target with no default directory allows typing an absolute path manually. */
resetAgentDraft();
enqueue("run.options", Object.assign(optionsResponse(), {
  working_dir: "", auto_model: null,
  targets: [{ id: "server", name: "server", online: true, working_dir: "" }],
}));
pageButton("New agent task").click();
await tick(30);
assert(sheetPickRow(T.t("agent_target")) && dirInput(), "blank-default composer renders target and directory");
assert(dirInput().value === "", "blank default directory starts empty");
assert(sheetText().includes(T.t("agent_working_dir_hint")), "directory help shown for blank default");
assert(layerButton("Review").disabled, "review disabled with empty directory");
fillTask("blank dir task");
assert(layerButton("Review").disabled, "review stays disabled without any directory");
setDir("relative/path");
assert(!layerButton("Review").disabled, "review enabled once a path is typed");
const blankPrepareBefore = countReq("run.prepare");
layerButton("Review").click();
await tick(30);
assert(countReq("run.prepare") === blankPrepareBefore, "relative path rejected before prepare");
assert(sheetText().includes(T.t("agent_invalid_working_dir")), "relative directory error shown");
enqueue("run.browse", browseResponse({
  path: "/srv/typed", directory: "/srv/typed", entries: [],
}));
setDir("/srv/typed");
enqueue("run.prepare", previewResponse({
  token: "tok-typed", task: "blank dir task", target: "server", target_name: "server",
  working_dir: "/srv/typed",
}));
layerButton("Review").click();
await tick(30);
assert(countReq("run.prepare") === blankPrepareBefore + 1, "absolute path accepted for prepare");
assert(sameJson(lastReq("run.prepare").args, {
  task: "blank dir task", effort: "", agent: "", model: "", target: "server",
  working_dir: "/srv/typed",
}), "manual absolute path sent to prepare");
assert(sheetText().includes(T.t("agent_confirm_title")), "manual path confirmation opens");
layer().querySelector(".shade").click();
await tick(250);
assert(!sheetEl(), "manual path confirmation closed");
resetAgentDraft();
/* also reject a non-string working_dir */
enqueue("run.options", Object.assign(optionsResponse(), { working_dir: 42 }));
pageButton("New agent task").click();
await tick(30);
assert(sheetText().includes(T.t("agent_options_error")) || sheetText().includes(T.t("agent_unavailable")), "malformed working_dir rejected");
await closeComposerWithButton();
enqueue("run.options", Object.assign(optionsResponse(), { outdated_nodes: "old-node" }));
pageButton("New agent task").click();
await tick(30);
assert(sheetText().includes(T.t("agent_options_error")), "malformed outdated_nodes rejected");
await closeComposerWithButton();

/* ---------- 10. Work tabs, richer goals and Today notes/calendar ---------- */
const goalFixture = {
  id: 31, title: "Ship app", about: "Release plan", status: "active", priority: 1,
  deadline: "2027-02-01", autonomy: "assist", criteria: ["Tests pass", "Docs updated"],
  summary: "", done: 1, total: 2,
  steps: [{ title: "Write code", status: "done" }, { title: "Deploy", status: "pending" }],
  journal: [{ kind: "note", text: "Started", ts: 1 }],
};
const workFixture = {
  tasks: [{ id: 11, text: "Plan task" }],
  done: [{ id: 12, text: "Done task" }],
  reminders: [{ id: 21, text: "Call mom", when: "Today 20:00", group: "today", repeat: false, agent: false }],
  goals: {
    items: [clone(goalFixture)],
    approvals: [{ id: 41, goal: "Ship app", title: "Deploy", what: "Run deploy", destructive: false }],
    questions: [{ id: 51, goal: "Ship app", question: "Which server?" }],
  },
  work: { sessions: [], running: [], failed: [], done: [], unresolved: [] },
  working_dir: "/srv/work",
};
mountScreen("work", workFixture, "tasks");
assert(textOf(view()).includes("Plan task") && textOf(view()).includes("Done task"), "Work tasks tab renders");
assert(doc.getElementById("fab").hidden === false, "Work tasks shows add FAB");
mountScreen("work", workFixture, "reminders");
assert(textOf(view()).includes("Call mom") && textOf(view()).includes(T.t("today")), "Work reminders tab renders");
mountScreen("work", workFixture, "goals");
let workGoalsText = textOf(view());
assert(workGoalsText.includes("Ship app") && workGoalsText.includes("Deploy") && workGoalsText.includes("Which server?"), "Work goals tab renders");
assert(workGoalsText.includes(T.t("goal_priority_1")) && workGoalsText.includes(T.t("autonomy_assist")), "goal priority and autonomy visible in list");
assert(workGoalsText.includes(T.t("goal_criteria_n", { n: 2 })), "goal criteria count visible");

const goalCard = allEls(view()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("block") && el.textContent.includes("Ship app"));
assert(goalCard, "goal card selectable");
goalCard.click();
await tick(20);
assert(!!sheetEl() && sheetText().includes("Ship app"), "goal sheet opens");
assert(sheetText().includes("Release plan") && sheetText().includes("Tests pass") && sheetText().includes("Docs updated"), "goal description and criteria shown");
assert(sheetText().includes(T.t("goal_journal")) && sheetText().includes("note: Started"), "goal journal shown");
assert(sheetText().includes("2027-02-01") && sheetText().includes(T.t("goal_priority_1")) && sheetText().includes(T.t("autonomy_assist")), "goal deadline/priority/autonomy shown");
layerButton(T.t("edit")).click();
await tick(20);
assert(sheetText().includes(T.t("goal_edit_title")), "goal edit sheet opens");
const goalInputs = sheetEl().querySelectorAll("input");
const goalTitleInput = goalInputs.find((i) => i.type === "text");
const goalDateInput = goalInputs.find((i) => i.type === "date");
assert(goalTitleInput && goalTitleInput.value === "Ship app", "goal edit prefilled title");
assert(goalDateInput && goalDateInput.value === "2027-02-01", "goal edit prefilled deadline");
const goalTextareas = sheetEl().querySelectorAll("textarea");
assert(goalTextareas[0].value === "Release plan", "goal edit prefilled description");
assert(goalTextareas[1].value === "Tests pass\nDocs updated", "goal edit prefilled criteria");
goalTitleInput.value = "Ship app v2";
goalDateInput.value = "2027-03-01";
goalTextareas[0].value = "Updated plan";
goalTextareas[1].value = "Tests pass\nDocs updated\nNew check";
setSelect("goal-edit-priority", "3");
setSelect("goal-edit-autonomy", "act");
enqueue("goal.update", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("goal.update").args, {
  id: 31, title: "Ship app v2", description: "Updated plan",
  criteria: ["Tests pass", "Docs updated", "New check"],
  priority: 3, autonomy: "act", deadline: "2027-03-01",
}), "goal.update sends richer fields");
assert(countReq("goal.update") === 1, "goal edit submitted once");

const emptyGoalsFixture = clone(workFixture);
emptyGoalsFixture.goals = { items: [], approvals: [], questions: [] };
mountScreen("work", emptyGoalsFixture, "goals");
pageButton(T.t("add_goal")).click();
await tick(20);
assert(!!sheetEl() && sheetText().includes(T.t("add_goal")), "goal add sheet opens");
const addGoalInputs = sheetEl().querySelectorAll("input");
const addGoalText = addGoalInputs.find((i) => i.type === "text");
const addGoalDate = addGoalInputs.find((i) => i.type === "date");
const addGoalAreas = sheetEl().querySelectorAll("textarea");
addGoalText.value = "New goal";
addGoalAreas[0].value = "Desc";
addGoalAreas[1].value = "C1\nC2";
setSelect("goal-add-priority", "1");
addGoalDate.value = "2027-04-01";
enqueue("goal.add", { ok: true, say: "goal_added" });
layerButton(T.t("add")).click();
await tick(30);
assert(sameJson(lastReq("goal.add").args, {
  text: "New goal", description: "Desc", criteria: "C1\nC2", priority: 1, deadline: "2027-04-01",
}), "goal.add sends richer fields");
await tick(250);

const todayExtras = {
  hour: 9, date: "Friday", city: "Moscow", weather: weatherFixture,
  attention: [], tasks: [], open: 0, done: 0, timeline: [], calendar_failed: false,
  notes: {
    available: true,
    items: [
      { id: 1, text: "First\nline", created_at: 1 },
      { id: 2, text: "Second note", created_at: 2 },
    ],
  },
  calendar: {
    available: true,
    events: [
      { id: 7, title: "Team sync", when: "01.01 15:00", group: "today", start_at: 1 },
      { id: 8, title: "Dentist", when: "02.01 10:00", group: "tomorrow", start_at: 2 },
    ],
  },
};
mountScreen("today", todayExtras);
const todayExtrasText = textOf(view());
assert(todayExtrasText.includes("First\nline") && todayExtrasText.includes("Second note"), "Today notes render");
assert(todayExtrasText.includes("Team sync") && todayExtrasText.includes("Dentist") && todayExtrasText.includes(T.t("today")) && todayExtrasText.includes(T.t("tomorrow")), "Today calendar events render by group");
assert(pageButton(T.t("new_note")) && pageButton(T.t("add_event")), "Today note and event buttons present");

pageButton(T.t("new_note")).click();
await tick(20);
assert(sheetText().includes(T.t("note_new_title")), "note add sheet opens");
const noteArea = sheetEl().querySelector("textarea");
noteArea.value = "  Fresh note  ";
enqueue("note.add", { ok: true, say: "added", id: 9 });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("note.add").args, { text: "Fresh note" }), "note.add sends trimmed text");
await tick(250);

const firstNote = allEls(view()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("note-row") && el.textContent.includes("First"));
assert(firstNote, "note row selectable");
firstNote.click();
await tick(20);
assert(sheetText().includes(T.t("note_edit_title")), "note edit sheet opens");
assert(sheetEl().querySelector("textarea").value === "First\nline", "note edit keeps line breaks");
sheetEl().querySelector("textarea").value = "Changed note";
enqueue("note.edit", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("note.edit").args, { id: 1, text: "Changed note" }), "note.edit sends id and text");
await tick(250);

const firstNoteAgain = allEls(view()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("note-row") && el.textContent.includes("First"));
firstNoteAgain.click();
await tick(20);
layerButton(T.t("remove")).click();
await tick(5);
assert(sheetText().includes(T.t("sure_note")), "note delete asks confirmation");
enqueue("note.delete", { ok: true, say: "saved" });
layerButton(T.t("remove")).click();
await tick(30);
assert(sameJson(lastReq("note.delete").args, { id: 1 }), "note.delete sends id after confirmation");
await tick(250);

pageButton(T.t("add_event")).click();
await tick(20);
assert(sheetText().includes(T.t("event_new_title")), "event add sheet opens");
sheetEl().querySelector("input").value = "tomorrow at 15:00 team meeting";
enqueue("calendar.add", { ok: true, say: "added", id: 9 });
layerButton(T.t("add")).click();
await tick(30);
assert(sameJson(lastReq("calendar.add").args, { text: "tomorrow at 15:00 team meeting" }), "calendar.add sends phrase");
await tick(250);

const eventRow = allEls(view()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("row") && el.textContent.includes("Team sync"));
assert(eventRow, "calendar event selectable");
eventRow.click();
await tick(20);
assert(sheetText().includes("Team sync"), "event sheet opens");
layerButton(T.t("remove")).click();
await tick(5);
assert(sheetText().includes(T.t("sure_event")), "event delete asks confirmation");
enqueue("calendar.delete", { ok: true, say: "saved" });
layerButton(T.t("remove")).click();
await tick(30);
assert(sameJson(lastReq("calendar.delete").args, { id: 7 }), "calendar.delete sends id after confirmation");
await tick(250);

/* ---------- 11. Settings: general, behavior and profile segments ---------- */
const settingsFixture = {
  voice: { value: "auto", options: ["off", "auto", "on"] },
  style: { value: "normal", options: ["short", "normal", "detailed"] },
  city: "Moscow", weather: true, keyboard: false,
  settings: {
    available: true, surface: "telegram_text", scope: "chat", scopes: ["chat", "channel", "user"],
    chat_scope: "100", busy: false, has_session: false, effect: "next_use",
    items: [
      { key: "agent", value: "builder", global: "", source: "chat:100", scopes: { chat: "builder", channel: "", user: "" }, own: "builder", inherited: false },
      { key: "agent_model", value: "", global: "acme/fast", source: "global", scopes: { chat: "", channel: "", user: "" }, own: "", inherited: true },
    ],
  },
  notifications: { available: true, enabled: true, quiet_start: "23:00", quiet_end: "07:00", muted_until: "" },
  preferences: {
    available: true, response_style: "normal", avoid_tech: false, prefer_telegram: false, quiet: false,
    quiet_start: "", quiet_end: "", timezone: "Europe/Moscow",
  },
  profile: {
    user_id: "tg:100", canonical_id: "tg:100", chat_id: "100", role: "owner",
    surface: "telegram_text", timezone: "Europe/Moscow", linked: false,
    channels: ["telegram"], identity_available: true, description: "Owner profile",
  },
  integrations: [
    { id: "opencode", ready: true }, { id: "telegram", ready: true }, { id: "weather", ready: false },
  ],
};
T.store.settingsSegment = "general";
mountScreen("settings", settingsFixture);
let settingsExtrasText = textOf(view());
assert(settingsExtrasText.includes(T.t("effective_settings")) && settingsExtrasText.includes("builder"), "Settings effective settings render");
assert(settingsExtrasText.includes(T.t("settings_source_line", { source: "chat:100" })) && settingsExtrasText.includes(T.t("settings_source_line", { source: "global" })), "Settings show setting source");
assert(settingsExtrasText.includes(T.t("own_pill")) && settingsExtrasText.includes(T.t("inherit_pill")), "Settings show own and inherited pills");
assert(settingsExtrasText.includes(T.t("voice")) && settingsExtrasText.includes(T.t("style")) && settingsExtrasText.includes("Moscow"), "Settings general controls render");
assert(!settingsExtrasText.includes(T.t("notifications_enabled")), "General segment stays focused");

clickSegment(T.t("settings_seg_behavior"));
await tick(180);
assert(T.store.settingsSegment === "behavior", "Settings behavior segment selected");
settingsExtrasText = textOf(view());
assert(settingsExtrasText.includes(T.t("notifications")) && settingsExtrasText.includes("23:00–07:00"), "Settings notifications render");
assert(settingsExtrasText.includes(T.t("preferences")) && settingsExtrasText.includes(T.t("pref_avoid_tech")) && settingsExtrasText.includes("Europe/Moscow"), "Settings preferences render");

const notifySwitch = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("notifications_enabled"));
assert(notifySwitch && notifySwitch.getAttribute("aria-checked") === "true", "notification switch shown on");
enqueue("notify.set", { ok: true, say: "saved" });
notifySwitch.click();
await tick(30);
assert(sameJson(lastReq("notify.set").args, { enabled: false }), "notify.set toggles notifications");

let changeButtons = allEls(view()).filter((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("change"));
assert(changeButtons.length === 3, "notifications, preferences and timezone change buttons present");
changeButtons[0].click();
await tick(20);
assert(sheetText().includes(T.t("quiet_hours")) && sheetText().includes(T.t("quiet_hours_hint")), "notification quiet sheet opens");
let quietInputs = sheetEl().querySelectorAll("input");
quietInputs[0].value = "25:00";
quietInputs[1].value = "08:00";
const quietBefore = countReq("notify.quiet");
layerButton(T.t("save")).click();
await tick(20);
assert(countReq("notify.quiet") === quietBefore, "invalid quiet hours are not sent");
assert(!!sheetEl(), "invalid quiet sheet stays open");
quietInputs[0].value = "22:00";
quietInputs[1].value = "06:30";
enqueue("notify.quiet", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("notify.quiet").args, { start: "22:00", end: "06:30" }), "notify.quiet sends valid hours");

const avoidSwitch = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("pref_avoid_tech"));
assert(avoidSwitch && avoidSwitch.getAttribute("aria-checked") === "false", "avoid_tech switch shown off");
enqueue("pref.set", { ok: true, say: "saved" });
avoidSwitch.click();
await tick(30);
assert(sameJson(lastReq("pref.set").args, { key: "avoid_tech", value: true }), "pref.set toggles avoid_tech");

const prefsCard = allEls(view()).find((el) => el.tagName === "SECTION" && el.textContent.includes(T.t("preferences")) && el.textContent.includes(T.t("pref_response_style")));
assert(prefsCard, "preferences card present");
const detailedBtn = allEls(prefsCard).find((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "tab" && el.textContent.trim() === T.t("style_detailed"));
assert(detailedBtn, "preference response style tab present");
enqueue("pref.set", { ok: true, say: "saved" });
detailedBtn.click();
await tick(180);
assert(sameJson(lastReq("pref.set").args, { key: "response_style", value: "detailed" }), "pref.set changes response_style");

changeButtons = allEls(view()).filter((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("change"));
changeButtons[1].click();
await tick(20);
quietInputs = sheetEl().querySelectorAll("input");
quietInputs[0].value = "21:00";
quietInputs[1].value = "05:00";
enqueue("pref.set", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("pref.set").args, { key: "quiet_hours", start: "21:00", end: "05:00" }), "pref.set quiet hours sends key and hours");

changeButtons = allEls(view()).filter((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("change"));
changeButtons[2].click();
await tick(20);
assert(sheetText().includes(T.t("pref_timezone")) && sheetText().includes(T.t("timezone_hint")), "timezone sheet opens");
sheetEl().querySelector("input").value = "Europe/Berlin";
enqueue("pref.set", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("pref.set").args, { key: "timezone", value: "Europe/Berlin" }), "pref.set timezone sends canonical value");

clickSegment(T.t("settings_seg_profile"));
await tick(180);
assert(T.store.settingsSegment === "profile", "Settings profile segment selected");
settingsExtrasText = textOf(view());
assert(settingsExtrasText.includes("tg:100") && settingsExtrasText.includes(T.t("profile_not_linked")) && settingsExtrasText.includes("Owner profile"), "Settings profile renders");
assert(settingsExtrasText.includes(T.t("int_opencode")) && settingsExtrasText.includes(T.t("integration_ready")) && settingsExtrasText.includes(T.t("integration_off")), "Settings integrations render");
assert(settingsExtrasText.includes(T.t("memory")), "Settings profile keeps memory link");

const linkBtn = pageButton(T.t("profile_link"));
assert(linkBtn, "profile link button present");
enqueue("profile.link", { ok: true, code: "654321", url: "https://t.me/testbot?start=link_654321" });
linkBtn.click();
await tick(30);
assert(sameJson(lastReq("profile.link").args, {}), "profile.link without code requests pairing code");
assert(sheetText().includes(T.t("profile_link_title")) && sheetText().includes("654321") && sheetText().includes("https://t.me/testbot?start=link_654321"), "profile link sheet shows code and url");
const codeInput = sheetEl().querySelector("input");
assert(codeInput && codeInput.getAttribute("placeholder") === T.t("profile_code_ph"), "profile code input present");
codeInput.value = "123456";
enqueue("profile.link", { ok: true, say: "profile_linked" });
layerButton(T.t("profile_link_action")).click();
await tick(30);
assert(sameJson(lastReq("profile.link").args, { code: "123456" }), "profile.link sends entered code");
assert(!sheetEl(), "profile link sheet closes on success");

const linkedFixture = clone(settingsFixture);
linkedFixture.profile = Object.assign({}, settingsFixture.profile, {
  linked: true, canonical_id: "ya:42", channels: ["yandex", "telegram"],
});
T.store.settingsSegment = "profile";
mountScreen("settings", linkedFixture);
const linkedText = textOf(view());
assert(linkedText.includes(T.t("profile_linked_state")) && linkedText.includes("ya:42") && linkedText.includes("yandex, telegram"), "linked profile renders channels");
enqueue("profile.unlink", { ok: true, say: "saved" });
pageButton(T.t("profile_unlink")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_unlink")), "profile unlink asks confirmation");
layerButton(T.t("profile_unlink")).click();
await tick(30);
assert(sameJson(lastReq("profile.unlink").args, {}), "profile.unlink runs after confirmation");
await tick(250);

const offProfile = clone(settingsFixture);
offProfile.profile = Object.assign({}, settingsFixture.profile, { identity_available: false });
T.store.settingsSegment = "profile";
mountScreen("settings", offProfile);
assert(textOf(view()).includes(T.t("profile_identity_off")) && !pageButton(T.t("profile_link")), "identity off explains profile linking unavailable");
const offExtras = clone(settingsFixture);
offExtras.settings = { available: false, items: [], scopes: [], effect: "next_use" };
offExtras.notifications = { available: false, enabled: true, quiet_start: "", quiet_end: "", muted_until: "" };
offExtras.preferences = { available: false };
T.store.settingsSegment = "general";
mountScreen("settings", offExtras);
assert(!textOf(view()).includes(T.t("effective_settings")), "unavailable effective settings omitted");
clickSegment(T.t("settings_seg_behavior"));
await tick(180);
const offBehaviorText = textOf(view());
assert(offBehaviorText.includes(T.t("notifications_off")) && offBehaviorText.includes(T.t("preferences_off")), "disabled settings sections explain unavailability");

/* ---------- 12. Agents: pickers, role rules, settings, providers, automation ---------- */
const agentsFixture = {
  available: true, management: true,
  opencode: {
    available: true, agents_error: false, models_error: false,
    agents: [
      { id: "builder", name: "Builder", description: "Builds things", mode: "primary" },
      { id: "planner", name: "Planner", description: "Plans", mode: "subagent" },
    ],
    models: [
      { key: "acme/fast", name: "Acme Fast", provider: "acme", variants: ["max"] },
      { key: "acme/think", name: "Acme Think", provider: "acme", variants: ["fast", "max"] },
    ],
  },
  direct_models: [
    { key: "direct-model", name: "Direct Model", provider: "opencode-go", variants: ["low", "high"] },
  ],
  settings: {
    available: true, surface: "telegram_text", scope: "chat", scopes: ["chat", "channel", "user"],
    chat_scope: "100", busy: false, has_session: false, effect: "after_current",
    items: [
      { key: "agent", value: "builder", global: "", source: "chat:100", scopes: { chat: "builder", channel: "", user: "" }, own: "builder", inherited: false },
      { key: "agent_model", value: "", global: "acme/fast", source: "global", scopes: { chat: "", channel: "", user: "" }, own: "", inherited: true },
      { key: "direct_model", value: "", global: "direct-model", source: "global", scopes: { chat: "", channel: "", user: "" }, own: "", inherited: true },
    ],
  },
  roles: [
    {
      role: "dialogue", title_ru: "Диалог", title_en: "Dialogue", model: "acme/fast", effort: "high",
      fallback: ["acme/backup"], ready: true, own: { model: "acme/fast", effort: "high", max_tokens: 8000 },
      own_fallback: [], parent: "", needs_tools: true,
    },
    {
      role: "memory", title_ru: "Память", title_en: "Memory role", model: "acme/think", effort: "low",
      fallback: [], ready: false, own: {}, own_fallback: [], parent: "dialogue", needs_tools: false,
    },
  ],
  providers: [{ id: "acme", kind: "api", billing: "subscription", enabled: true, ready: true, has_key: true, models: 3 }],
  paid_fallback: true,
  autonomy: { level: "assist", levels: ["off", "observe", "assist", "act"], available: true },
  limits: [{ name: "steps_day", value: 20, default: 10, changed: true }],
  executor: "opencode", executor_options: ["opencode", "node:laptop", "ext:demo"],
};
T.store.agentsSegment = "models";
T.store.agentsRolesExpanded = false;
mountScreen("agents", agentsFixture);
let agentsText = textOf(view());
assert(agentsText.includes(T.t("agents_work_config")), "Agents show working configuration section");
assert(agentsText.includes(T.t("agents_effect_after_current")), "Agents show settings effect timing");
assert(agentsText.includes(T.t("agents_source_line", { source: "chat:100", global: T.t("setting_empty") })), "Agents show setting source and global default");
assert(agentsText.includes(T.t("own_pill")) && agentsText.includes(T.t("inherit_pill")), "Agents show scope inheritance");
assert(agentsText.includes(T.t("agents_roles")) && agentsText.includes(T.t("agents_roles_count", { n: 2 })), "Agents roles card shows count");
assert(agentsText.includes("Dialogue") && agentsText.includes("Acme Fast") && agentsText.includes("high"), "Agents roles show effective model and effort");
assert(!agentsText.includes("Memory role"), "secondary role hidden until expanded");
assert(agentsText.includes(T.t("agents_catalog")) && agentsText.includes(T.t("agents_catalog_agents")) && agentsText.includes(T.t("agents_catalog_models")), "Agents catalog rendered");
const catalogStats = allEls(view()).filter((el) => el.className.split(/\s+/).includes("catalog-stat"));
assert(catalogStats.length === 2, "catalog summary has two stats");
assert(textOf(catalogStats[0]).includes("2") && textOf(catalogStats[1]).includes("3"), "catalog counts agents and full model list");

pageButton(T.t("agents_roles_more", { n: 1 })).click();
await tick(10);
assert(textOf(view()).includes("Memory role"), "secondary role revealed");
pageButton(T.t("agents_roles_less")).click();
await tick(10);
assert(!textOf(view()).includes("Memory role"), "secondary role collapses again");

// role sheet with pickers only
let roleRow = allEls(view()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("role-row") && el.textContent.includes("Dialogue"));
assert(roleRow, "role row present");
roleRow.click();
await tick(20);
assert(sheetText().includes(T.t("agents_role_title", { name: "Dialogue" })), "role sheet opens");
assert(sheetText().includes(T.t("agents_effective_line", { model: "Acme Fast", effort: "high", fallback: "acme/backup" })), "role sheet shows effective values");
assert(sheetText().includes(T.t("agents_model_rules")), "role sheet shows rule editor");
assert(sheetEl().querySelectorAll("input").length === 0 && sheetEl().querySelectorAll("textarea").length === 0, "role rules use choices, not text inputs");

sheetPickRow(T.t("agent_model")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_pick_model")), "role model picker opens");
assert(sheetEl().querySelectorAll(".picker-item").length === 4, "role model picker lists inherit and all models");
assert(pickerItem("Direct Model"), "full model list includes direct models");
pickerItem("Direct Model").click();
await tick(20);
assert(sheetText().includes(T.t("agents_role_title", { name: "Dialogue" })), "model pick returns to role sheet");
assert(sheetText().includes("Direct Model"), "picked model summarised in role sheet");

const effortBtn = allEls(sheetEl()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("choice-item") && el.textContent.trim() === "xhigh");
assert(effortBtn, "effort choice present");
effortBtn.click();
assert(effortBtn.getAttribute("aria-pressed") === "true", "effort choice selected");

sheetPickRow(T.t("agents_fallback")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_pick_fallback")), "fallback picker opens");
assert(layerButton(T.t("done")) && layerButton(T.t("cancel")), "multi picker has done and cancel");
pickerItem("Acme Fast").click();
layerButton(T.t("done")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_role_title", { name: "Dialogue" })), "fallback pick returns to role sheet");
assert(sheetText().includes(T.t("agents_fallback_count", { n: 1 })), "fallback selection count shown");

sheetPickRow(T.t("agents_max_tokens")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_pick_tokens")), "token picker opens");
pickerItem("8192").click();
await tick(20);
assert(sheetText().includes(T.t("agents_tokens_value", { n: 8192 })), "token preset chosen");

enqueue("matrix.role.set", { ok: true, say: "saved", ready: true });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("matrix.role.set").args, {
  role: "dialogue", model: "opencode-go/direct-model", effort: "xhigh",
  fallback: ["acme/fast"], max_tokens: 8192,
}), "matrix.role.set sends picker choices");
await tick(250);

roleRow = allEls(view()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("role-row") && el.textContent.includes("Dialogue"));
roleRow.click();
await tick(20);
layerButton(T.t("reset")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_role_reset")), "role reset asks confirmation");
enqueue("matrix.role.reset", { ok: true, say: "saved" });
layerButton(T.t("reset")).click();
await tick(30);
assert(sameJson(lastReq("matrix.role.reset").args, { role: "dialogue" }), "matrix.role.reset sends role");
await tick(250);

// scoped agent setting with picker and scope change
let settingRow = pagePickRow(T.t("setting_agent"));
settingRow.click();
await tick(20);
assert(sheetText().includes(T.t("agents_setting_title", { name: T.t("setting_agent") })), "agent setting sheet opens");
assert(sheetText().includes(T.t("agents_source_line", { source: "chat:100", global: T.t("setting_empty") })), "agent setting sheet shows source");
const scopeSelect = selectByPrefix("agent-setting-scope-");
assert(scopeSelect && scopeSelect.value === "chat", "agent setting defaults to chat scope");
setSelect("agent-setting-scope-", "channel");
await tick(10);
assert(sheetText().includes(T.t("agents_not_chosen")), "empty channel scope shows not chosen");
sheetPickRow(T.t("agents_value")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_pick_agent")), "agent picker opens");
pickerItem("Builder").click();
await tick(20);
assert(sheetText().includes(T.t("agents_setting_title", { name: T.t("setting_agent") })), "agent pick returns to setting sheet");
enqueue("agents.set", { ok: true, say: "saved", applied: false, deferred: false, rotated: false });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("agents.set").args, { key: "agent", value: "builder", scope: "channel" }), "agents.set sends picker value and scope");
await tick(250);

settingRow = pagePickRow(T.t("setting_agent"));
settingRow.click();
await tick(20);
layerButton(T.t("reset")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_setting_reset")), "setting reset asks confirmation");
enqueue("agents.reset", { ok: true, say: "saved" });
layerButton(T.t("reset")).click();
await tick(30);
assert(sameJson(lastReq("agents.reset").args, { key: "agent", scope: "chat" }), "agents.reset sends key and scope");
await tick(250);

// agent model and direct model pickers with variant/effort choices
pagePickRow(T.t("setting_agent_model")).click();
await tick(20);
sheetPickRow(T.t("agents_value")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_pick_model")), "agent model picker opens");
pickerItem("Acme Think").click();
await tick(20);
const variantBtn = allEls(sheetEl()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("choice-item") && el.textContent.trim() === "max");
assert(variantBtn, "model variant choices shown");
variantBtn.click();
await tick(10);
assert(sheetText().includes(T.t("agents_setting_title", { name: T.t("setting_agent_model") })), "variant returns to setting sheet");
enqueue("agents.set", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("agents.set").args, { key: "agent_model", value: "acme/think/max", scope: "chat" }), "agent model variant saved through picker");
await tick(250);

pagePickRow(T.t("setting_direct_model")).click();
await tick(20);
sheetPickRow(T.t("agents_value")).click();
await tick(20);
assert(sheetText().includes(T.t("agents_pick_direct")), "direct model picker opens");
pickerItem("Direct Model").click();
await tick(20);
const effortLow = allEls(sheetEl()).find((el) => el.tagName === "BUTTON" && el.className.split(/\s+/).includes("choice-item") && el.textContent.trim() === "low");
assert(effortLow, "direct model effort choices shown");
effortLow.click();
await tick(10);
assert(sheetText().includes(T.t("agents_setting_title", { name: T.t("setting_direct_model") })), "direct effort returns to setting sheet");
enqueue("agents.set", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("agents.set").args, { key: "direct_model", value: "direct-model/low", scope: "chat" }), "direct model saved without provider prefix");
await tick(250);

// providers segment
clickSegment(T.t("agents_seg_providers"));
await tick(180);
assert(T.store.agentsSegment === "providers", "providers segment selected");
let segText = textOf(view());
assert(segText.includes(T.t("agents_paid")), "paid fallback toggle in providers segment");
assert(segText.includes(T.t("agents_provider_line", { kind: "api", models: 3, billing: T.t("billing_subscription") })) && segText.includes(T.t("agents_key_set")), "Agents provider row renders");
assert(!segText.includes(T.t("agents_work_config")), "models configuration hidden in providers segment");

const providerSwitch = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === "acme");
assert(providerSwitch && providerSwitch.getAttribute("aria-checked") === "true", "provider switch present");
enqueue("matrix.provider.toggle", { ok: true, say: "saved" });
providerSwitch.click();
await tick(10);
assert(sheetText().includes(T.t("sure_provider")), "provider toggle asks confirmation");
layerButton(T.t("change")).click();
await tick(30);
assert(sameJson(lastReq("matrix.provider.toggle").args, { id: "acme", enabled: false }), "matrix.provider.toggle sends id and enabled");
await tick(250);

enqueue("matrix.provider.billing", { ok: true, say: "saved" });
setPageSelect("provider-billing-acme", "paid");
await tick(10);
assert(sheetText().includes(T.t("sure_billing")), "provider billing asks confirmation");
layerButton(T.t("change")).click();
await tick(30);
assert(sameJson(lastReq("matrix.provider.billing").args, { id: "acme", billing: "paid" }), "matrix.provider.billing sends id and billing");
await tick(250);

const paidSwitch = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("agents_paid"));
assert(paidSwitch && paidSwitch.getAttribute("aria-checked") === "true", "paid fallback switch present");
enqueue("matrix.paid", { ok: true, say: "saved" });
paidSwitch.click();
await tick(10);
assert(sheetText().includes(T.t("sure_paid")), "paid fallback asks confirmation");
layerButton(T.t("enable")).click();
await tick(30);
assert(sameJson(lastReq("matrix.paid").args, { enabled: false }), "matrix.paid toggles fallback");
await tick(250);

// automation segment
clickSegment(T.t("agents_seg_automation"));
await tick(180);
assert(T.store.agentsSegment === "automation", "automation segment selected");
segText = textOf(view());
assert(segText.includes(T.t("agents_autonomy")), "autonomy card renders");
assert(segText.includes(T.t("limit_steps_day")) && segText.includes(T.t("agents_changed")) && segText.includes("20"), "Agents limits render");
assert(segText.includes(T.t("agents_executor")), "Agents executor renders");
assert(!segText.includes(T.t("agents_paid")), "providers hidden in automation segment");

const actTab = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "tab" && el.textContent.trim() === T.t("autonomy_act"));
assert(actTab, "autonomy act tab present");
enqueue("autonomy.level", { ok: true, say: "saved" });
actTab.click();
await tick(170);
assert(!!sheetEl() && sheetText().includes(T.t("sure_autonomy")), "autonomy change asks confirmation");
layerButton(T.t("change")).click();
await tick(30);
assert(sameJson(lastReq("autonomy.level").args, { level: "act" }), "autonomy.level sends level");
await tick(250);

const limitCard = allEls(view()).find((el) => el.tagName === "SECTION" && el.className.split(/\s+/).includes("card") && el.textContent.includes(T.t("limit_steps_day")));
assert(limitCard, "limit card present");
allEls(limitCard).find((el) => el.tagName === "BUTTON").click();
await tick(20);
assert(sheetText().includes(T.t("agents_limit_title", { name: T.t("limit_steps_day") })), "limit sheet opens");
const limitInput = sheetEl().querySelector("input");
limitInput.value = "42";
enqueue("autonomy.limit", { ok: true, say: "saved" });
layerButton(T.t("save")).click();
await tick(30);
assert(sameJson(lastReq("autonomy.limit").args, { name: "steps_day", value: 42 }), "autonomy.limit sends numeric value");
await tick(250);

enqueue("autonomy.executor", { ok: true, say: "saved" });
setPageSelect("autonomy-executor", "node:laptop");
await tick(10);
assert(!!sheetEl() && sheetText().includes(T.t("sure_executor")), "executor change asks confirmation");
layerButton(T.t("change")).click();
await tick(30);
assert(sameJson(lastReq("autonomy.executor").args, { value: "node:laptop" }), "autonomy.executor sends executor");
await tick(250);

const agentsOff = {
  available: false, management: false,
  opencode: { available: false, agents: [], models: [], agents_error: false, models_error: false },
  direct_models: [],
  settings: { available: false, items: [], scopes: [], effect: "next_use" },
  roles: [], providers: [], paid_fallback: false,
  autonomy: { level: "", levels: [], available: false },
  limits: [], executor: "opencode", executor_options: ["opencode"],
};
T.store.agentsSegment = "models";
T.store.agentsRolesExpanded = false;
mountScreen("agents", agentsOff);
const agentsOffText = textOf(view());
for (const key of ["agents_off", "agents_opencode_off", "agents_settings_off", "agents_management_off"]) {
  assert(agentsOffText.includes(T.t(key)), "agents unavailable message: " + key);
}
assert(!pageButton(T.t("edit")) && !pageButton(T.t("reset")), "no management controls when unavailable");

/* ---------- 13. System: overview, usage, journal and devices segments ---------- */
const systemFixture = {
  health: {
    known: true, problems: ["disk"], disk: 88, memory: 40, failed_units: 0, cert: 30, load: 1.23,
    uptime: "2 h", watch: { available: true, paused: false, last: "10:00", problems: ["warn"] },
  },
  speaker: { ready: true, rejected: false },
  usage: {
    days: 7,
    rows: [{ provider: "p", model: "m", role: "dialogue", calls: 4, errors: 1, input_tokens: 10, output_tokens: 20, cost_usd: 0.5, estimated: true }],
    totals: { background_tokens: 100, cost_usd: 1.2 },
  },
  events: [{ id: 1, type: "goal.step", subject: "Subject", source: "scheduler", status: "done", outcome: "ok", when: "10:00" }],
  audit: [{ id: 2, action: "miniapp.button", channel: "telegram", risk: "low", decision: "allowed", summary: "Summary text", when: "10:00" }],
  nodes: {
    available: true,
    items: [
      { name: "laptop", platform: "linux", status: "online", online: true, capabilities: ["shell", "system.info"], allowed: ["system.info"], usable: ["system.info"] },
      { name: "newbox", platform: "linux", status: "pending", online: false, capabilities: ["shell"], allowed: [], usable: [] },
    ],
    jobs: [{ id: 5, node: "laptop", capability: "shell", status: "queued", result: "" }],
  },
  extensions: {
    available: true,
    items: [
      { id: "demo", name: "Demo", version: "1.0", status: "off", problem: "", provides: ["tool"], permissions: "read files\nrun tools", fingerprint: "fp-1" },
      { id: "on", name: "On Ext", version: "1.0", status: "on", problem: "", provides: [], permissions: "", fingerprint: "fp-2" },
    ],
  },
};
T.store.systemSegment = "overview";
mountScreen("system", systemFixture);
let systemText = textOf(view());
assert(systemText.includes(T.t("bad_title")) && systemText.includes("88%") && systemText.includes("1.23"), "System health renders");
assert(systemText.includes(T.t("watch_on")) && systemText.includes("10:00") && systemText.includes("warn"), "System watch renders");
assert(systemText.includes(T.t("speaker_ready")), "System speaker status renders");
assert(!systemText.includes(T.t("usage_title", { days: 7 })), "Overview stays focused on health");

// watch pause and check now
const watchSwitch = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("watch"));
assert(watchSwitch && watchSwitch.classList.contains("on"), "watch switch shown on");
enqueue("watch.pause", { ok: true, say: "saved" });
watchSwitch.click();
await tick(30);
assert(sameJson(lastReq("watch.pause").args, {}), "watch.pause called");
enqueue("watch.now", { ok: true, say: "checking" });
pageButton(T.t("watch_now")).click();
await tick(30);
assert(sameJson(lastReq("watch.now").args, {}), "watch.now called");

clickSegment(T.t("system_seg_usage"));
await tick(180);
assert(T.store.systemSegment === "usage", "usage segment selected");
systemText = textOf(view());
assert(systemText.includes("m") && systemText.includes(T.t("usage_calls", { n: 4 })) && systemText.includes(T.t("usage_errors", { n: 1 })), "System usage rows render");
assert(systemText.includes(T.t("usage_cost", { cost: "0.5", estimated: " " + T.t("usage_estimated") })), "System usage cost renders");
assert(systemText.includes(T.t("usage_totals", { tokens: 100, cost: 1.2 })), "System usage totals render");

clickSegment(T.t("system_seg_journal"));
await tick(180);
assert(T.store.systemSegment === "journal", "journal segment selected");
systemText = textOf(view());
assert(systemText.includes("goal.step") && systemText.includes("Subject") && systemText.includes("Summary text"), "System events and audit render");
assert(systemText.includes(T.t("events_title")) && systemText.includes(T.t("audit_title")), "journal shows events and audit");

clickSegment(T.t("system_seg_devices"));
await tick(180);
assert(T.store.systemSegment === "devices", "devices segment selected");
systemText = textOf(view());
assert(systemText.includes("laptop") && systemText.includes(T.t("node_status_online")) && systemText.includes(T.t("node_status_pending")), "System nodes render");
assert(systemText.includes("Demo") && systemText.includes(T.t("ext_status_off")) && systemText.includes(T.t("ext_status_on")), "System extensions render");

// nodes pair
enqueue("nodes.pair", { ok: true, code: "PAIR123", server: "https://server.example" });
pageButton(T.t("node_pair")).click();
await tick(20);
assert(sameJson(lastReq("nodes.pair").args, {}), "nodes.pair called");
assert(sheetText().includes(T.t("node_pair_title")) && sheetText().includes("PAIR123") && sheetText().includes("https://server.example"), "node pairing sheet shows code and server");
layerButton(T.t("close")).click();
await tick(250);

const nodeRow = (name) => allEls(view()).find((el) => el.className.split(/\s+/).includes("info-row") && el.textContent.includes(name));
enqueue("nodes.approve", { ok: true, say: "saved", granted: ["shell"] });
allEls(nodeRow("newbox")).find((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("node_approve")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_node_approve")), "node approve asks confirmation");
layerButton(T.t("node_approve")).click();
await tick(30);
assert(sameJson(lastReq("nodes.approve").args, { name: "newbox" }), "nodes.approve sends name");
await tick(250);

enqueue("nodes.allow", { ok: true, say: "saved", allowed: ["shell", "system.info"] });
const allowChip = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("node_allow_aria", { capability: "shell" }));
assert(allowChip, "allow capability chip present");
allowChip.click();
await tick(30);
assert(sameJson(lastReq("nodes.allow").args, { name: "laptop", capability: "shell" }), "nodes.allow sends name and capability");

enqueue("nodes.deny", { ok: true, say: "saved", allowed: [] });
const denyChip = allEls(view()).find((el) => el.tagName === "BUTTON" && el.getAttribute("aria-label") === T.t("node_deny_aria", { capability: "system.info" }));
assert(denyChip, "deny capability chip present");
denyChip.click();
await tick(10);
assert(sheetText().includes(T.t("sure_node_deny")), "node deny asks confirmation");
layerButton(T.t("node_deny")).click();
await tick(30);
assert(sameJson(lastReq("nodes.deny").args, { name: "laptop", capability: "system.info" }), "nodes.deny sends name and capability");
await tick(250);

enqueue("nodes.remove", { ok: true, say: "saved" });
allEls(nodeRow("laptop")).find((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("node_remove")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_node_remove")), "node remove asks confirmation");
layerButton(T.t("node_remove")).click();
await tick(30);
assert(sameJson(lastReq("nodes.remove").args, { name: "laptop" }), "nodes.remove sends name");
await tick(250);

enqueue("nodes.cancel", { ok: true, say: "saved" });
pageButton(T.t("node_cancel")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_node_cancel")), "node cancel asks confirmation");
layerButton(T.t("node_cancel")).click();
await tick(30);
assert(sameJson(lastReq("nodes.cancel").args, { id: 5 }), "nodes.cancel sends job id");
await tick(250);

// extension consent with fingerprint
enqueue("ext.enable", { ok: true, say: "saved" });
allEls(nodeRow("Demo")).find((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("enable")).click();
await tick(20);
assert(sheetText().includes(T.t("ext_enable_title", { name: "Demo" })), "extension consent sheet opens");
assert(sheetText().includes("read files") && sheetText().includes("run tools") && sheetText().includes(T.t("ext_fingerprint", { value: "fp-1" })), "extension consent shows permissions and fingerprint");
assert(sheetText().includes(T.t("ext_enable_note")), "extension consent explains version scope");
layerButton(T.t("enable")).click();
await tick(30);
assert(sameJson(lastReq("ext.enable").args, { id: "demo", fingerprint: "fp-1" }), "ext.enable sends exact fingerprint");
assert(!sheetEl(), "extension consent closes on success");

// changed fingerprint refusal keeps consent open
enqueue("ext.enable", { ok: false, say: "ext_changed" });
allEls(nodeRow("Demo")).find((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("enable")).click();
await tick(20);
layerButton(T.t("enable")).click();
await tick(30);
assert(textOf(doc.getElementById("toast")).includes(T.t("ext_changed")), "ext_changed refusal is shown");
assert(!!sheetEl() && layerButton(T.t("enable")), "consent stays open after ext_changed");
layerButton(T.t("cancel")).click();
await tick(250);

enqueue("ext.disable", { ok: true, say: "saved" });
allEls(nodeRow("On Ext")).find((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("disable")).click();
await tick(10);
assert(sheetText().includes(T.t("sure_ext_disable")), "extension disable asks confirmation");
layerButton(T.t("disable")).click();
await tick(30);
assert(sameJson(lastReq("ext.disable").args, { id: "on" }), "ext.disable sends id");
await tick(250);

enqueue("ext.check", { ok: true, result: "MCP ok, tools: 2" });
allEls(nodeRow("Demo")).find((el) => el.tagName === "BUTTON" && el.textContent.trim() === T.t("ext_check")).click();
await tick(20);
assert(sameJson(lastReq("ext.check").args, { id: "demo" }), "ext.check sends id");
assert(sheetText().includes(T.t("ext_check_title", { name: "Demo" })) && sheetText().includes("MCP ok, tools: 2"), "extension check result shown");
layerButton(T.t("close")).click();
await tick(250);

const systemOff = {
  health: { known: false, problems: [], disk: null, memory: null, failed_units: null, cert: null, load: null, uptime: "", watch: { available: false } },
  speaker: { ready: false, rejected: false },
  usage: { days: 7, rows: [], totals: {} },
  events: [], audit: [],
  nodes: { available: false, items: [], jobs: [] },
  extensions: { available: false, items: [] },
};
T.store.systemSegment = "overview";
mountScreen("system", systemOff);
let systemOffText = textOf(view());
for (const key of ["no_data", "watch_off", "speaker_off"]) {
  assert(systemOffText.includes(T.t(key)), "system overview empty state: " + key);
}
T.store.systemSegment = "usage";
T.draw("");
assert(textOf(view()).includes(T.t("usage_empty")), "system empty usage state");
T.store.systemSegment = "journal";
T.draw("");
systemOffText = textOf(view());
assert(systemOffText.includes(T.t("events_empty")) && systemOffText.includes(T.t("audit_empty")), "system empty journal state");
T.store.systemSegment = "devices";
T.draw("");
systemOffText = textOf(view());
assert(systemOffText.includes(T.t("nodes_off")) && systemOffText.includes(T.t("extensions_off")), "system empty devices state");
assert(!pageButton(T.t("node_pair")), "no pairing button when devices unavailable");

/* ---------- 14. run status truncation and retry with fresh confirmation ---------- */
mountScreen("work", emptyWork, "work");
function openRetryPanel(id, title) {
  T.openRunPanel({ id, title: title || ("Job " + id) });
}
enqueue("run.get", runGetBody(301, "done", { result: "Result body\nsecond line", result_truncated: true, retryable: true }));
openRetryPanel(301, "Retryable job");
await tick(30);
assert(sameJson(lastReq("run.get").args, { id: 301 }), "retry panel fetches run.get by id");
assert(sheetText().includes("Result body\nsecond line"), "truncated result body still shown");
assert(sheetText().includes(T.t("run_result_truncated")), "result truncation notice shown");
assert(layerButton(T.t("run_retry")), "retryable terminal run offers retry");
const confirmBeforeRetry = countReq("run.confirm");
enqueue("run.retry", previewResponse({
  token: "tok-retry", task: "Retry task", effort: "high", agent: "build", model: "acme/think",
  target: "node:laptop", target_name: "laptop", working_dir: "/Users/me/work",
  reason: "Retry reason",
}));
layerButton(T.t("run_retry")).click();
await tick(30);
assert(sameJson(lastReq("run.retry").args, { id: 301 }), "run.retry sends only id");
assert(countReq("run.confirm") === confirmBeforeRetry, "retry never auto-confirms");
assert(sheetText().includes(T.t("agent_confirm_title")), "retry preview opens confirmation");
assert(sheetEl().querySelector(".agent-text").textContent === "Retry task", "retry confirmation shows stored task intent");
facts = factsMap();
assert(facts[T.t("agent_target")].text === "laptop", "retry confirmation shows stored target node");
assert(facts[T.t("agent_working_dir")].text === "/Users/me/work", "retry confirmation shows stored working dir");
assert(facts[T.t("agent_effort")].text === "high", "retry confirmation shows stored effort variant");
assert(facts[T.t("agent_model")].node.querySelector("code.agent-id").textContent === "acme/think", "retry confirmation shows base model");
assert(facts[T.t("agent_agent")].node.querySelector("code.agent-id").textContent === "build", "retry confirmation shows stored agent");
assert(sheetEl().querySelector(".agent-risk p").textContent === "Retry reason", "retry confirmation shows recomputed reason");
enqueue("run.confirm", confirmSuccess(305, false));
layerButton(T.t("agent_start")).click();
await tick(30);
assert(countReq("run.confirm") === confirmBeforeRetry + 1, "retry required a fresh confirmation click");
assert(lastReq("run.confirm").args.token === "tok-retry", "fresh confirmation uses retry preview token");
assert(!sheetEl(), "fresh confirmation closes on success");

enqueue("run.get", runGetBody(302, "failed", { error: "Failure body\nline two", error_truncated: true, retryable: true }));
openRetryPanel(302, "Truncated failure");
await tick(30);
assert(sheetText().includes("Failure body\nline two") && sheetText().includes(T.t("run_error_truncated")), "error truncation notice shown");
const badRetry = previewResponse({ token: "tok-bad", task: "Bad retry", working_dir: "/srv/work" });
delete badRetry.working_dir;
enqueue("run.retry", badRetry);
const confirmsBeforeBad = countReq("run.confirm");
layerButton(T.t("run_retry")).click();
await tick(30);
assert(lastReq("run.retry").args.id === 302, "retry attempted once");
assert(countReq("run.confirm") === confirmsBeforeBad, "malformed retry preview never confirms");
assert(sheetText().includes(T.t("agent_no_preview")) && !sheetText().includes(T.t("agent_confirm_title")), "malformed retry preview fails closed");
assert(layerButton(T.t("run_retry")), "retry remains available after malformed preview");
layer().querySelector(".shade").click();
await tick(250);

enqueue("run.get", runGetBody(303, "done", { result: "Done", retryable: true }));
openRetryPanel(303, "Not retryable");
await tick(30);
enqueue("run.retry", { ok: false, say: "not_retryable", code: "not_retryable" });
layerButton(T.t("run_retry")).click();
await tick(30);
assert(sheetText().includes(T.t("run_not_retryable")) && !sheetText().includes(T.t("agent_confirm_title")), "not_retryable retry error shown without confirmation");
layer().querySelector(".shade").click();
await tick(250);

enqueue("run.get", runGetBody(304, "done", { result: "Done", retryable: true }));
openRetryPanel(304, "Retry unavailable");
await tick(30);
enqueue("run.retry", { ok: false, say: "unavailable", code: "unavailable" });
layerButton(T.t("run_retry")).click();
await tick(30);
assert(sheetText().includes(T.t("run_retry_unavailable")), "retry unavailable error shown");
layer().querySelector(".shade").click();
await tick(250);

enqueue("run.get", runGetBody(306, "done", { result: "Finished", retryable: false }));
openRetryPanel(306, "Not retryable terminal");
await tick(30);
assert(!layerButton(T.t("run_retry")), "retry hidden when not retryable");
layer().querySelector(".shade").click();
await tick(250);

console.log("UI smoke checks passed:", requests.length, "requests");
process.exit(0);
