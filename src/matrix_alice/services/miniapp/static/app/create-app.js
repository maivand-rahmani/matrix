import { createApiClient } from "../shared/api/client.js";
import { createI18n } from "../shared/i18n/index.js";
import { createTelegram } from "../shared/telegram/bridge.js";
import { h } from "../shared/ui/dom.js";
import { icon } from "../shared/ui/icons.js";
import { createToast } from "../shared/ui/toast.js";
import { createSheets } from "../shared/ui/sheet.js";
import { createConfirm } from "../shared/ui/confirm.js";
import { createUiKit } from "../shared/ui/kit.js";
import { createAgentRun } from "../features/agent-run/index.js";
import { createAddEntry } from "../features/add-entry/index.js";
import { createTaskActions } from "../features/task-actions/index.js";
import { createTabBar } from "../widgets/tab-bar/index.js";
import { createTodayPage } from "../pages/today/index.js";
import { createWorkPage } from "../pages/work/index.js";
import { createAgentsPage } from "../pages/agents/index.js";
import { createSystemPage } from "../pages/system/index.js";
import { createPlanPage } from "../pages/plan/index.js";
import { createWeatherPage } from "../pages/weather/index.js";
import { createSpeakerPage } from "../pages/speaker/index.js";
import { createMorePage } from "../pages/more/index.js";
import { createServerPage } from "../pages/server/index.js";
import { createMemoryPage } from "../pages/memory/index.js";
import { createSettingsPage } from "../pages/settings/index.js";
import { createState, PAGES, TABS, PARENTS, SKELETON } from "./state.js";
import { createSession } from "./session.js";
import { createThemeController } from "./theme.js";

export function createMiniApp({
  window: win = globalThis.window,
  document: doc = globalThis.document,
  fetchImpl = globalThis.fetch,
} = {}) {
  const $ = (id) => doc.getElementById(id);
  const view = $("view"), tabsBar = $("tabs"), fab = $("fab"), layer = $("layer"), toastBox = $("toast");
  const telegram = createTelegram(win);
  const haptic = telegram.haptic;
  const i18n = createI18n(telegram.initialLanguage());
  const t = i18n.t;
  const state = createState();
  const endpoint = win.location.pathname.replace(/\/+$/, "") + "/api";
  const api = createApiClient({
    endpoint,
    getInitData: () => telegram.initData,
    fetchImpl,
  });
  const call = (screen, verb, args) => api.call(screen, verb, args);
  const toast = createToast(toastBox);

  let sheets;
  const backButton = () => {
    if (!telegram.since("6.1")) return;
    telegram.setBackButtonVisible(sheets.isOpen() || !!PARENTS[state.screen]);
  };
  sheets = createSheets({ layer, document: doc, t, onChange: backButton });
  const closeSheet = (now) => sheets.close(now);
  const kit = createUiKit({ t, haptic });
  const confirm = createConfirm({ sheets, t, button: kit.button });

  const session = createSession({
    state,
    api,
    i18n,
    t,
    toast,
    haptic,
    draw: (motion) => draw(motion),
    view,
    onLanguageChange: () => drawTabs(),
    closeSheet,
  });

  const taskActions = createTaskActions({
    t, h, icon, haptic, run: session.run, toast, sheets, kit, confirm,
  });
  const addEntry = createAddEntry({
    t, h, haptic, run: session.run, sheets, kit,
  });
  const agentRun = createAgentRun({
    t, h, icon, haptic,
    call,
    syncBody: session.syncBody,
    fatalError: session.fatalError,
    draw: (motion) => draw(motion),
    toast,
    store: state,
    sheets,
    closeSheet,
    kit,
  });

  const pageDeps = {
    t, h, icon, haptic,
    state,
    run: session.run,
    load: session.load,
    draw: (motion) => draw(motion),
    call,
    toast,
    show,
    sheets,
    closeSheet,
    confirm,
    addSheet: addEntry,
    taskRow: taskActions.taskRow,
    openRunPanel: agentRun.openRunPanel,
    openTaskComposer: agentRun.openTaskComposer,
    runStatusTitle: agentRun.runStatusTitle,
    kit,
    telegram,
    locale: i18n.locale,
  };
  const pages = {
    today: createTodayPage(pageDeps),
    work: createWorkPage(pageDeps),
    agents: createAgentsPage(pageDeps),
    system: createSystemPage(pageDeps),
    settings: createSettingsPage(pageDeps),
    plan: createPlanPage(pageDeps),
    weather: createWeatherPage(pageDeps),
    speaker: createSpeakerPage(pageDeps),
    more: createMorePage(pageDeps),
    server: createServerPage(pageDeps),
    memory: createMemoryPage(pageDeps),
  };
  const RENDER = pages;

  const tabBar = createTabBar({
    root: tabsBar,
    tabs: TABS,
    t,
    onPick: (name) => {
      haptic("pick");
      if (state.screen === name) {
        win.scrollTo({ top: 0, behavior: "smooth" });
        session.load(name);
      } else {
        show(name);
      }
    },
  });

  const theme = createThemeController({ telegram, window: win, document: doc });

  function problemCard(kind) {
    const close = kind !== "net" && kind !== "failed";
    return h("section", { class: "card", style: "margin-top:12vh" },
      kit.empty(
        kind === "net" ? "wind" : kind === "owner" ? "lock" : "alert",
        kind === "net" || kind === "failed" ? "orange" : "gray",
        t("err_" + kind),
        t("err_" + kind + "_sub"),
        close
          ? (telegram.present && telegram.initData ? kit.button(t("close"), () => telegram.close(), "primary") : null)
          : kit.button(t("retry_load"), () => {
            state.problem = "";
            draw("");
            session.load(state.screen);
          }, "primary"),
      ));
  }

  function drawTabs() {
    const current = PARENTS[state.screen] || state.screen;
    tabBar.render({ current, language: i18n.language() });
  }

  function drawFab() {
    const cached = state.cache[state.screen];
    let kind = null;
    if (cached && !state.problem) {
      if (state.screen === "plan" || state.screen === "work") {
        kind = { tasks: "task", reminders: "reminder", goals: "goal" }[state.segment] || null;
      }
      if (state.screen === "memory" && cached.data.available) kind = "fact";
    }
    fab.hidden = !kind;
    if (kind) {
      fab.replaceChildren(icon("plus"));
      fab.setAttribute("aria-label", t("add"));
      fab.onclick = () => {
        haptic("medium");
        addEntry(kind);
      };
    }
  }

  /* "enter" replays the entrance; "" swaps the content in place. */
  function draw(motion) {
    const cached = state.cache[state.screen];
    view.className = "";
    let nodes, kind;
    if (state.problem) {
      nodes = [problemCard(state.problem)];
      kind = "problem";
    } else if (!cached) {
      nodes = SKELETON[state.screen].map((height) => h("div", { class: "skel", style: "height:" + height + "px" }));
      kind = "skeleton";
    } else {
      nodes = RENDER[state.screen](cached.data);
      kind = "page";
    }
    const first = view.dataset.kind !== "page" && kind === "page";
    nodes = nodes.flat(4).filter(Boolean);
    nodes.forEach((node, i) => node.style.setProperty("--i", Math.min(i, 8)));
    const y = win.scrollY;
    view.replaceChildren(...nodes);
    view.dataset.kind = kind;
    if (motion || first) {
      view.offsetHeight;
      view.className = "enter " + (motion === "fwd" || motion === "back" ? motion : "");
    } else {
      win.scrollTo(0, y);
    }
    tabsBar.hidden = ["auth", "expired", "owner"].includes(state.problem);
    drawTabs();
    drawFab();
  }

  const segmentMemory = { work: "work", plan: "tasks" };

  function show(screen, segment) {
    if (!PAGES.includes(screen)) screen = "today";
    const from = state.screen;
    let motion = "enter";
    if (PARENTS[screen] && !PARENTS[from]) motion = "fwd";
    else if (PARENTS[from] && !PARENTS[screen]) motion = "back";
    else if (TABS.indexOf(screen) !== TABS.indexOf(from)) {
      motion = TABS.indexOf(screen) > TABS.indexOf(from) ? "fwd" : "back";
    }
    if (from === "plan" || from === "work") segmentMemory[from] = state.segment;
    sheets.close(true);
    if (segment) state.segment = segment;
    else if (screen === "plan" || screen === "work") {
      state.segment = segmentMemory[screen] || (screen === "work" ? "work" : "tasks");
    }
    state.screen = screen;
    state.problem = "";
    state.filter = "";
    draw(motion);
    win.scrollTo(0, 0);
    backButton();
    session.load(screen, true);
  }

  let started = false;
  const app = {
    start,
    state,
    render: draw,
    t,
    openTaskComposer: agentRun.openTaskComposer,
    openRunPanel: agentRun.openRunPanel,
  };

  function start() {
    if (started) return app;
    started = true;
    if (telegram.present) {
      telegram.init();
      telegram.bindTheme(theme.apply);
      telegram.bindBackButton(() => {
        haptic();
        if (sheets.isOpen()) sheets.close();
        else show(PARENTS[state.screen] || "today");
      });
    }
    theme.apply();
    doc.addEventListener("visibilitychange", () => {
      if (!doc.hidden && !sheets.isOpen() && !/INPUT|TEXTAREA/.test(doc.activeElement.tagName)) {
        session.load(state.screen, true);
      }
    });
    const asked = new URLSearchParams(win.location.search).get("s");
    state.screen = PAGES.includes(asked) ? asked : "today";
    if (asked === "work" || asked === "plan") {
      state.segment = segmentMemory[asked] || (asked === "work" ? "work" : "tasks");
    }
    if (!telegram.present || !telegram.initData) {
      state.problem = "auth";
      draw("");
    } else {
      draw("");
      backButton();
      session.load(state.screen);
    }
    return app;
  }

  return app;
}
