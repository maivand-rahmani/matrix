export function createSession({
  state,
  api,
  i18n,
  t,
  toast,
  haptic,
  draw,
  view,
  onLanguageChange = () => {},
  closeSheet = () => {},
}) {
  let loading = 0;

  function accept(body) {
    if (body.lang && body.lang !== i18n.language()) {
      i18n.setLanguage(body.lang);
      onLanguageChange();
    }
    state.name = body.name || state.name;
    state.cache[body.screen] = { data: body.data, json: JSON.stringify(body.data) };
  }

  async function load(screen, quiet) {
    const ticket = ++loading;
    const before = state.cache[screen] && state.cache[screen].json;
    try {
      const body = await api.call(screen);
      accept(body);
      if (ticket !== loading || state.screen !== screen) return;
      state.problem = "";
      if (before !== state.cache[screen].json || view.dataset.kind !== "page") draw("");
    } catch (error) {
      if (ticket !== loading || state.screen !== screen) return;
      const fatal = ["auth", "expired", "owner"].includes(error.message);
      if (fatal || !state.cache[screen]) {
        state.problem = error.message;
        draw("");
      } else if (!quiet) {
        toast(t("err_" + error.message));
      }
    }
  }

  /* Run a button; the answer carries the page as it is now. */
  async function run(verb, args, options) {
    const screen = state.screen, opts = options || {};
    try {
      const body = await api.call(screen, verb, args || {});
      accept(body);
      if (body.ok) {
        haptic(opts.quiet ? "light" : "ok");
        if (body.say && !opts.quiet) toast(t(body.say));
      } else {
        haptic("bad");
        toast(body.text || t(body.say || "failed"));
      }
      if (state.screen === screen) draw("");
      return body;
    } catch (error) {
      haptic("bad");
      toast(t("err_" + error.message));
      if (state.screen === screen) draw("");
      return { ok: false };
    }
  }

  function syncBody(body, redraw) {
    if (!body || typeof body !== "object" || !body.screen || body.data === undefined) return;
    const before = state.cache[body.screen] && state.cache[body.screen].json;
    accept(body);
    const changed = !state.cache[body.screen] || state.cache[body.screen].json !== before;
    if (redraw && changed && state.screen === body.screen && !state.problem) draw("");
  }

  function fatalError(error) {
    if (!error || !["auth", "expired", "owner"].includes(error.message)) return false;
    closeSheet(true);
    state.problem = error.message;
    draw("");
    return true;
  }

  return { accept, load, run, syncBody, fatalError };
}
