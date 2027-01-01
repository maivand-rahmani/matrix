const HEMA = { header: "#130d0e", background: "#130d0e", bottom: "#1b1314" };
const PLASMA = { header: "#f2ebe2", background: "#f2ebe2", bottom: "#f9f4ed" };

export function createThemeController({ telegram, window: win, document: doc }) {
  return {
    apply() {
      const scheme = telegram.colorScheme();
      const dark = scheme ? scheme === "dark" : win.matchMedia("(prefers-color-scheme: dark)").matches;
      doc.documentElement.dataset.scheme = dark ? "dark" : "light";
      telegram.setChromeColors(dark ? HEMA : PLASMA);
    },
  };
}
