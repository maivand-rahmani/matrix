import { icon } from "../../shared/ui/icons.js";
import { weatherArt } from "../../shared/ui/weather-art.js";

export function createWeatherPage({
  t,
  h,
  haptic,
  state,
  load,
  addSheet,
  kit,
  locale,
}) {
  return function renderWeather(d) {
    const w = d.weather;
    if (!w) {
      return [
        kit.head(t("tab_weather"), d.city || null, kit.refreshButton(() => load(state.screen))),
        h("section", { class: "card" },
          kit.empty(
            "weather",
            "blue",
            d.city ? t("weather_off") : t("set_city"),
            d.city ? t("weather_off_sub") : "",
            d.available ? kit.button(t("change_city"), () => addSheet("city"), "primary") : null,
          )),
      ];
    }
    const low = Math.min(...w.days.map((x) => x.low));
    const high = Math.max(...w.days.map((x) => x.high));
    const span = Math.max(1, high - low);
    const dayName = (iso, i) => i === 0 ? t("today") : new Date(iso + "T12:00:00").toLocaleDateString(locale(), { weekday: "short", day: "numeric" });
    const stat = (label, value) => h("div", { class: "card" }, h("h2", null, label), h("div", { class: "stat" }, value));
    const stats = [
      w.wind === null ? null : stat(t("wind"), w.wind + " " + t("ms")),
      w.humidity === null ? null : stat(t("humidity"), w.humidity + "%"),
      w.sunrise ? stat(t("sunrise"), w.sunrise) : null,
      w.sunset ? stat(t("sunset"), w.sunset) : null,
    ];
    return [
      h("div", { class: "hero " + kit.skyClass(w), style: "min-height:250px;padding:20px" },
        weatherArt(w.sky, w.night, true),
        h("button", {
          type: "button",
          class: "pill tap",
          style: "background:rgba(255,255,255,.2);color:#fff",
          onclick: () => {
            haptic();
            addSheet("city");
          },
        }, icon("pin"), w.city),
        h("div", { class: "big", style: "font-size:92px;margin-top:22px" }, w.temp + "°"),
        h("div", { class: "title" }, w.words),
        h("div", { class: "small", style: "margin-top:6px" }, "↑" + w.high + "°  ↓" + w.low + "°" + (w.feels === null ? "" : "  ·  " + t("feels", { t: w.feels + "°" }))),
        kit.hoursStrip(w.hours)),
      h("section", { class: "card" }, h("h2", null, t("week")), w.days.map((x, i) => h("div", { class: "week" },
        h("span", null, dayName(x.date, i)),
        weatherArt(x.sky, false, false, true),
        h("span", { class: "muted", title: x.words }, x.low + "°"),
        h("div", { class: "range" }, h("i", { style: "left:" + ((x.low - low) / span) * 100 + "%;right:" + ((high - x.high) / span) * 100 + "%" })),
        h("b", null, x.high + "°")))),
      h("div", { class: "grid2" }, stats),
    ];
  };
}
