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
  isVersionAtLeast() { return false; },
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
const { validPreview, parseModelKey } = await import(new URL("../../../src/matrix_alice/services/miniapp/static/features/agent-run/model.js", import.meta.url));
const app = createMiniApp({ window: globalThis.window, document: doc, fetchImpl: fakeFetch }).start();
const T = { store: app.state, draw: app.render, t: app.t, openTaskComposer: app.openTaskComposer, openRunPanel: app.openRunPanel, validPreview, parseModelKey };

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
];
const optionsResponse = () => ({ ok: true, available: true, agents: clone(AGENTS), models: clone(MODELS) });
function previewResponse(overrides) {
  return Object.assign({
    ok: true, token: "tok", expires_at: 9999999999, task: "Task text",
    effort: "normal", agent: "", model: "", reason: "",
  }, overrides || {});
}
function confirmSuccess(id, reused) {
  return { ok: true, run_id: id, reused: !!reused };
}
function runGetBody(id, status, extra) {
  return Object.assign({
    ok: true, id, status, result: "", error: "", can_cancel: false, cancel_requested: false,
  }, extra || {});
}

async function openComposer() {
  enqueue("run.options", optionsResponse());
  const btn = pageButton("New agent task");
  assert(btn, "New agent task button on work page");
  btn.click();
  await tick(30);
  const sheet = sheetEl();
  assert(sheet && sheet.querySelector("textarea"), "composer sheet open");
  assert(selectByPrefix("agent-agent-") && selectByPrefix("agent-model-"), "composer catalog rendered");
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

/* Small helper checks for strict model parsing. */
assert(T.parseModelKey("") && T.parseModelKey("").base === "" && T.parseModelKey("").variant === "", "empty model key parses as auto");
assert(T.parseModelKey("acme/think").base === "acme/think" && T.parseModelKey("acme/think").variant === "", "base model key parses");
assert(T.parseModelKey("acme/think/max").base === "acme/think" && T.parseModelKey("acme/think/max").variant === "max", "variant model key parses");
assert(T.parseModelKey("acme/think/max/extra") === null && T.parseModelKey("acme//max") === null, "malformed model keys rejected");
assert(T.validPreview({ token: "t", expires_at: 1, task: "x", effort: "normal", agent: "", model: "", reason: "" }), "valid flat preview accepted");
assert(T.validPreview({ token: "t", expires_at: "1", task: "x", effort: "normal", agent: "", model: "", reason: "" }) === null, "string expires_at rejected");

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
const optionReqsBefore = countReq("run.options");
assert(reqs("run.options").every((r) => keysExact(r.args, [])), "run.options sends empty args");
enqueue("run.options", optionsResponse());
layerButton("Try again").click();
await tick(30);
assert(countReq("run.options") === optionReqsBefore + 1, "options retry called once");
assert(selectByPrefix("agent-agent-") && selectByPrefix("agent-model-"), "catalog renders after retry");
const agentSelect = selectByPrefix("agent-agent-");
const modelSelect = selectByPrefix("agent-model-");
assert(selectValues(agentSelect).join("|") === "|build|plan", "agent catalog values are live ids");
assert(selectValues(modelSelect).join("|") === "|acme/fast|acme/think", "model catalog values are live keys");
assert(!sheetText().toLowerCase().includes("project") && !sheetText().toLowerCase().includes("device"), "no project/device selectors");
assert(!textOf(view()).includes("progress"), "no fake progress on work page");
await closeComposerWithButton();

/* ---------- 2. variant round-trip, keyboard effort, confirm timeout, same-token retry, double-click guard ---------- */
await openComposer();
const exactTask = "  First line\nSecond <b>line</b> & more  ";
const taskInput = fillTask(exactTask);
assert(taskInput.value === exactTask, "task text kept exactly in input");
assert(sheetText().includes(exactTask.length + " / 4000"), "character counter updates");
const normalRadio = allEls(layer()).find((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "radio" && el.textContent.trim() === "Normal");
assert(normalRadio, "effort radio present");
normalRadio.dispatch("keydown", { key: "ArrowRight" });
assert(T.store.agentDraft.effort === "deep", "arrow key switches effort");
const deepRadio = allEls(layer()).find((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "radio" && el.textContent.trim() === "Deep");
assert(deepRadio.getAttribute("aria-checked") === "true", "deep effort checked");
setSelect("agent-agent-", "build");
setSelect("agent-model-", "acme/think");
const variantSelect = selectByPrefix("agent-variant-");
assert(variantSelect, "variant select appears for advertised variants");
assert(selectValues(variantSelect).join("|") === "|fast|max", "variants come from live catalog");
setSelect("agent-variant-", "max");
assert(T.store.agentDraft.variant === "max", "variant selected in draft");

const serverPreviewTask = "First line\nSecond <b>line</b> & more";
const serverReason = "Touches files outside the workspace.\nBe careful.";
const prepareBefore = countReq("run.prepare");
enqueue("run.prepare", previewResponse({
  token: "tok-1", task: serverPreviewTask, effort: "deep", agent: "build",
  model: "acme/think/max", reason: serverReason,
}));
const reviewBtn = layerButton("Review");
assert(reviewBtn && !reviewBtn.disabled, "review enabled with catalog");
reviewBtn.click();
await tick(30);
assert(sheetText().includes(T.t("agent_confirm_title")), "confirmation opens");
assert(countReq("run.prepare") === prepareBefore + 1, "prepare called once");
const prepareReq = lastReq("run.prepare");
assert(keysExact(prepareReq.args, ["task", "effort", "agent", "model"]), "prepare sends exactly task/effort/agent/model");
assert(!Object.prototype.hasOwnProperty.call(prepareReq.args, "variant"), "prepare never sends a variant key");
assert(prepareReq.args.task === exactTask, "prepare sends exact task input");
assert(prepareReq.args.effort === "deep" && prepareReq.args.agent === "build", "prepare sends effort and agent");
assert(prepareReq.args.model === "acme/think/max", "variant folded into model key");
const confirmSheet = sheetEl();
assert(confirmSheet.getAttribute("role") === "dialog" && confirmSheet.getAttribute("aria-modal") === "true", "confirmation dialog semantics");
const confirmTitle = confirmSheet.querySelector("h3");
assert(confirmTitle && confirmSheet.getAttribute("aria-labelledby") === confirmTitle.id, "confirmation labelled by heading");
assert(!confirmSheet.querySelector("textarea") && !confirmSheet.querySelector("select") && !confirmSheet.querySelector("input"), "confirmation is read-only");
assert(sheetText().includes(T.t("agent_warning_access")), "broad host access warning shown");
assert(confirmSheet.querySelector(".agent-text").textContent === serverPreviewTask, "confirmation shows exact server task with line breaks");
const riskP = confirmSheet.querySelector(".agent-risk p");
assert(riskP && riskP.textContent === serverReason, "exact server reason shown with line breaks");
assert(sheetText().includes(T.t("agent_risk")), "risk reason labelled");
let facts = factsMap();
assert(facts[T.t("agent_effort")] && facts[T.t("agent_effort")].text === "Deep", "effective effort shown");
assert(facts[T.t("agent_agent")].text.includes("Builder") && facts[T.t("agent_agent")].text.includes("build"), "friendly and canonical agent shown");
assert(facts[T.t("agent_model")].text.includes("Acme Think") && facts[T.t("agent_model")].text.includes("acme/think"), "friendly and canonical model shown");
assert(facts[T.t("agent_variant")] && facts[T.t("agent_variant")].text === "max", "returned variant shown");
assert(facts[T.t("agent_model")].node.querySelector("code.agent-id").textContent === "acme/think", "canonical base model shown without variant");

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
assert(T.store.agentDraft.task === "" && T.store.agentDraft.effort === "normal" && T.store.agentDraft.agent === "" && T.store.agentDraft.model === "" && T.store.agentDraft.variant === "", "draft cleared after success");
assert(countReq("run.prepare") === prepareBefore + 1, "still only one prepare for the launch");
assert(countReq("run.confirm") === 2, "no extra confirmation submitted");

/* ---------- 3. malformed preview fails closed; prepare error translations ---------- */
await openComposer();
fillTask("Draft task");
layerButton("Deep").click();
setSelect("agent-agent-", "build");
setSelect("agent-model-", "acme/think");
setSelect("agent-variant-", "max");
assert(T.store.agentDraft.effort === "deep" && T.store.agentDraft.agent === "build" && T.store.agentDraft.model === "acme/think" && T.store.agentDraft.variant === "max", "draft set for preview validation tests");

const malformed = [
  ["missing token", (p) => { delete p.token; }],
  ["token wrong type", (p) => { p.token = 42; }],
  ["blank token", (p) => { p.token = "   "; }],
  ["missing expires_at", (p) => { delete p.expires_at; }],
  ["expires_at wrong type", (p) => { p.expires_at = "9999999999"; }],
  ["missing task", (p) => { delete p.task; }],
  ["task wrong type", (p) => { p.task = 42; }],
  ["wrong effort value", (p) => { p.effort = "fast"; }],
  ["missing agent", (p) => { delete p.agent; }],
  ["agent wrong type", (p) => { p.agent = null; }],
  ["missing model", (p) => { delete p.model; }],
  ["model wrong type", (p) => { p.model = ["acme/think"]; }],
  ["malformed model key", (p) => { p.model = "acme/think/max/extra"; }],
  ["missing reason", (p) => { delete p.reason; }],
  ["reason wrong type", (p) => { p.reason = null; }],
];
for (const [label, mutate] of malformed) {
  const response = previewResponse({ token: "tok-bad", task: "Draft task", effort: "deep", agent: "build", model: "acme/think/max" });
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
assert(keysExact(lastReq("run.prepare").args, ["task", "effort", "agent", "model"]), "prepare args still exact after malformed responses");
assert(lastReq("run.prepare").args.model === "acme/think/max", "draft variant still folded into prepare args");

const prepareErrors = [
  ["invalid_request", T.t("agent_invalid_request")],
  ["invalid_task", T.t("agent_invalid_task")],
  ["invalid_effort", T.t("agent_invalid_effort")],
  ["invalid_agent", T.t("agent_invalid_agent")],
  ["invalid_model", T.t("agent_invalid_model")],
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

/* ---------- 4. no draft fallback; confirmation_unknown; same-token replay; unavailable uncertain; auto model ---------- */
await openComposer();
fillTask("Draft task");
setSelect("agent-agent-", "build");
setSelect("agent-model-", "acme/think");
setSelect("agent-variant-", "max");
const prepareBeforeNoFallback = countReq("run.prepare");
enqueue("run.prepare", previewResponse({
  token: "tok-server", expires_at: 1234.5, task: "Server\nexact task", effort: "normal",
  agent: "plan", model: "acme/fast", reason: "Server reason\nsecond line",
}));
layerButton("Review").click();
await tick(30);
const noFallbackReq = lastReq("run.prepare");
assert(noFallbackReq.args.model === "acme/think/max" && noFallbackReq.args.agent === "build", "prepare used draft selections");
assert(sheetText().includes(T.t("agent_confirm_title")), "confirmation open for server-different preview");
assert(sheetEl().querySelector(".agent-text").textContent === "Server\nexact task", "preview task shown exactly, not draft");
assert(sheetEl().querySelector(".agent-risk p").textContent === "Server reason\nsecond line", "preview reason shown exactly, not draft");
facts = factsMap();
assert(facts[T.t("agent_effort")].text === "Normal", "preview effort used, not draft");
assert(facts[T.t("agent_agent")].text.includes("Planner") && facts[T.t("agent_agent")].text.includes("plan"), "preview agent used with canonical id");
assert(facts[T.t("agent_model")].text.includes("Acme Fast") && facts[T.t("agent_model")].text.includes("acme/fast"), "preview model used with canonical id");
assert(!facts[T.t("agent_variant")], "no draft variant displayed when preview has none");
const noFallbackText = sheetText();
assert(!noFallbackText.includes("Draft task") && !noFallbackText.includes("Builder") && !noFallbackText.includes("acme/think") && !noFallbackText.includes("Deep"), "no draft values leak into confirmation");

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

/* Auto model never gets a variant appended; empty effective values display Auto. */
await openComposer();
setSelect("agent-model-", "acme/think");
setSelect("agent-variant-", "max");
assert(T.store.agentDraft.variant === "max", "variant chosen before resetting model");
setSelect("agent-model-", "");
assert(T.store.agentDraft.model === "" && T.store.agentDraft.variant === "", "switching to auto model clears variant");
assert(!selectByPrefix("agent-variant-"), "variant select removed for auto model");
fillTask("Auto task");
const autoPrepareBefore = countReq("run.prepare");
enqueue("run.prepare", previewResponse({ token: "tok-auto", task: "Auto task" }));
layerButton("Review").click();
await tick(30);
const autoReq = lastReq("run.prepare");
assert(countReq("run.prepare") === autoPrepareBefore + 1, "auto prepare called once");
assert(keysExact(autoReq.args, ["task", "effort", "agent", "model"]), "auto prepare args exact");
assert(autoReq.args.task === "Auto task" && autoReq.args.effort === "normal", "auto prepare task and effort");
assert(autoReq.args.agent === "" && autoReq.args.model === "", "auto prepare sends empty agent and model, never a variant");
facts = factsMap();
assert(facts[T.t("agent_agent")].text === T.t("agent_effective_auto") && facts[T.t("agent_agent")].node.classList.contains("auto"), "empty effective agent labelled Auto");
assert(facts[T.t("agent_model")].text === T.t("agent_effective_auto") && facts[T.t("agent_model")].node.classList.contains("auto"), "empty effective model labelled Auto");
assert(!facts[T.t("agent_variant")], "no variant fact for Auto model");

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

/* ---------- 5. definitive confirmation errors return to edit without auto prepare ---------- */
const definitive = [
  ["confirmation_expired", T.t("agent_preview_expired")],
  ["confirmation_changed", T.t("agent_confirm_changed")],
  ["confirmation_failed", T.t("agent_confirm_failed")],
  ["start_failed", T.t("agent_start_failed")],
];
for (const [code, expected] of definitive) {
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

console.log("UI smoke checks passed:", requests.length, "requests");
process.exit(0);
