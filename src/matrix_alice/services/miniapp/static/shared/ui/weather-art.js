import { svg } from "./svg.js";

const CLOUD = (x, y, k, fill) => '<path transform="translate(' + x + " " + y + ") scale(" + k + ')" d="M14 40h42a14 14 0 0 0 1-27.9A19 19 0 0 0 20.500 15 13 13 0 0 0 14 40Z" fill="' + fill + '" stroke="none"/>';
const SUN = (x, y, r) => {
  let rays = "";
  for (let i = 0; i < 8; i++) {
    const a = (i * Math.PI) / 4, c = Math.cos(a), s = Math.sin(a);
    rays += "M" + (x + c * r * 1.45) + " " + (y + s * r * 1.45) + "L" + (x + c * r * 1.9) + " " + (y + s * r * 1.9);
  }
  return '<g class="sun-rays"><circle cx="' + x + '" cy="' + y + '" r="' + r * 2 + '" fill="none" stroke="none"/><path d="' + rays + '" stroke="#ffd84d" stroke-width="' + r * .22 + '"/></g><circle cx="' + x + '" cy="' + y + '" r="' + r + '" fill="#ffd84d" stroke="none"/>';
};
const MOON = (x, y, r) => '<path d="M' + (x + r) + " " + (y + r * .45) + "a" + r + " " + r + " 0 1 1-" + r * 1.2 + "-" + r * 1.5 + "a" + r * .82 + " " + r * .82 + " 0 0 0 " + r * 1.2 + " " + r * 1.5 + 'Z" fill="#ffe9a8" stroke="none"/>';
const FALL = (kind, xs, y) => xs.map((x, i) => kind === "drop"
  ? '<path class="drop" style="animation-delay:-' + (i * .37) + 's" d="M' + x + " " + y + 'l-3 10" stroke="#bfe3ff" stroke-width="3"/>'
  : '<circle class="flake" style="animation-delay:-' + (i * .73) + 's" cx="' + x + '" cy="' + y + '" r="2.800" fill="#fff" stroke="none"/>').join("");

export function weatherArt(sky, night, big, onCard) {
  let out = "";
  // On a card the clouds take a colour that shows on white and on dark.
  const light = onCard ? "#93a7c4" : night ? "#dbe1f6" : "#ffffff";
  const dim = onCard ? "#a9b4c8" : night ? "#b9c1e0" : "#dfe7f2";
  const orb = (x, y, r) => (night ? MOON(x, y, r) : SUN(x, y, r));
  if (!big) {
    if (sky === "clear") out = orb(32, 32, night ? 20 : 13);
    else if (sky === "partly") out = orb(40, 22, night ? 13 : 9) + CLOUD(2, 12, .82, light);
    else if (sky === "cloud") out = CLOUD(0, 8, .9, dim);
    else if (sky === "fog") out = CLOUD(2, -2, .82, dim) + '<path d="M10 46h44M16 55h36" stroke="' + dim + '" stroke-width="4"/>';
    else if (sky === "rain" || sky === "drizzle") out = CLOUD(2, -2, .84, light) + FALL("drop", [22, 34, 46], 40);
    else if (sky === "snow") out = CLOUD(2, -2, .84, light) + FALL("flake", [20, 33, 46], 42);
    else out = CLOUD(2, -2, .84, dim) + '<path class="bolt" d="m34 30-10 17h8l-3 14 13-20h-8l4-11Z" fill="#ffd84d" stroke="none"/>';
    return svg(out, "0 0 64 64", "wx");
  }
  if (night) out += [[20, 26], [60, 16], [40, 62], [96, 22], [150, 96]].map((p, i) => '<circle class="twinkle" style="animation-delay:-' + i * .6 + 's" cx="' + p[0] + '" cy="' + p[1] + '" r="1.600" fill="#fff" stroke="none"/>').join("");
  if (sky === "clear") out += orb(112, 58, night ? 30 : 24);
  else if (sky === "partly") out += orb(122, 46, night ? 24 : 20) + '<g class="drift">' + CLOUD(52, 48, 1.35, light) + "</g>";
  else {
    out += '<g class="drift slow" opacity=".65">' + CLOUD(30, 14, 1.05, dim) + "</g>" + '<g class="drift">' + CLOUD(68, 30, 1.35, sky === "storm" ? dim : light) + "</g>";
    if (sky === "rain" || sky === "drizzle") out += FALL("drop", sky === "rain" ? [92, 106, 120, 134, 148] : [100, 122, 144], 92);
    if (sky === "snow") out += FALL("flake", [90, 108, 126, 144], 92);
    if (sky === "storm") out += '<path class="bolt" d="m118 78-18 30h14l-5 24 22-34h-14l7-20Z" fill="#ffd84d" stroke="none"/>';
    if (sky === "fog") out += '<g class="drift"><path d="M66 100h84M80 114h66M70 128h60" stroke="#fff" stroke-opacity=".55" stroke-width="6"/></g>';
  }
  return svg(out, "0 0 170 150", "art");
}

export const skyClass = (w) => "sk-" + w.sky + (w.night ? " sk-night" : "");
