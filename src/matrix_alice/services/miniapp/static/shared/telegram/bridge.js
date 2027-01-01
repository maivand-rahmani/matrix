export function createTelegram(win = globalThis.window) {
  const tg = (win && win.Telegram && win.Telegram.WebApp) || null;
  const since = (version) => !!tg && !!tg.isVersionAtLeast && tg.isVersionAtLeast(version);

  const haptic = (kind) => {
    if (!since("6.1")) return;
    const hf = tg.HapticFeedback;
    if (kind === "ok") hf.notificationOccurred("success");
    else if (kind === "bad") hf.notificationOccurred("error");
    else if (kind === "pick") hf.selectionChanged();
    else hf.impactOccurred(kind || "light");
  };

  return {
    get raw() {
      return tg;
    },
    present: !!tg,
    get initData() {
      return tg ? tg.initData : "";
    },
    initialLanguage() {
      const user = tg && tg.initDataUnsafe && tg.initDataUnsafe.user;
      if (user && !/^ru|^uk|^be|^kk/.test(user.language_code || "ru")) return "en";
      return "ru";
    },
    colorScheme() {
      return tg && tg.colorScheme ? tg.colorScheme : null;
    },
    since,
    haptic,
    init() {
      if (!tg) return;
      tg.ready();
      tg.expand();
      if (since("7.7")) tg.disableVerticalSwipes();
    },
    bindTheme(handler) {
      if (tg && tg.onEvent) tg.onEvent("themeChanged", handler);
    },
    bindBackButton(handler) {
      if (since("6.1")) tg.BackButton.onClick(handler);
    },
    setBackButtonVisible(visible) {
      if (!since("6.1")) return;
      if (visible) tg.BackButton.show();
      else tg.BackButton.hide();
    },
    setChromeColors(colors) {
      const header = colors && colors.header;
      const background = colors && colors.background;
      const bottom = colors && colors.bottom;
      if (since("6.9") && header && background) {
        tg.setHeaderColor(header);
        tg.setBackgroundColor(background);
      } else if (since("6.1")) {
        tg.setHeaderColor("secondary_bg_color");
        tg.setBackgroundColor("secondary_bg_color");
      }
      if (since("7.10")) tg.setBottomBarColor(bottom || "secondary_bg_color");
    },
    close() {
      if (tg) tg.close();
    },
  };
}
