export function createThemeController({ telegram, window: win, document: doc }) {
  return {
    apply() {
      const scheme = telegram.colorScheme();
      const dark = scheme ? scheme === "dark" : win.matchMedia("(prefers-color-scheme: dark)").matches;
      doc.documentElement.dataset.scheme = dark ? "dark" : "light";
      telegram.setChromeColors();
    },
  };
}
