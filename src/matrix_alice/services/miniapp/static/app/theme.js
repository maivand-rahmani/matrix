const HEMA = { header: "#0c0709", background: "#0c0709", bottom: "#141013" };
const PLASMA = { header: "#f3e9dd", background: "#f3e9dd", bottom: "#fbf6ef" };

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
