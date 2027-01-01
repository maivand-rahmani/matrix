export function createSpeakerPage({
  t,
  h,
  icon,
  haptic,
  call,
  draw,
  toast,
  state,
  kit,
}) {
  return function renderSpeaker(d) {
    const statePill = h("span", {
      class: "pill",
      style: "background:rgba(255,255,255,.2);color:#fff",
    }, d.ready ? t("speaker_ready") : t("speaker_off"));
    const eq = h("div", { class: "eq" }, Array.from({ length: 22 }, (_, i) => h("i", { style: "--n:" + ((i * 7) % 11) })));
    const hero = h("div", { class: "hero sk-violet" },
      statePill,
      h("div", { class: "title", style: "margin-top:12px" }, t("station")),
      eq);
    if (!d.ready) {
      return [
        kit.head(t("tab_speaker")),
        hero,
        h("section", { class: "card" }, kit.empty("speaker", "gray", t("speaker_off"), t("speaker_off_sub"))),
      ];
    }
    let quiet = 0;
    const pulse = (on) => {
      eq.classList.toggle("live", on);
      clearTimeout(quiet);
      if (on) quiet = setTimeout(() => eq.classList.remove("live"), 6000);
    };
    const press = (key) => async () => {
      haptic("medium");
      pulse(!["pause", "stop"].includes(key));
      const body = await call("speaker", "speaker.key", { key }).catch((e) => ({ ok: false, say: "err_" + e.message }));
      if (!body.ok) {
        pulse(false);
        haptic("bad");
        toast(body.text || t(body.say));
      }
    };
    const keyButton = (key, glyph, cls) => h("button", {
      type: "button",
      class: "key tap " + (cls || ""),
      "aria-label": key,
      onclick: press(key),
    }, icon(glyph));
    const controls = h("section", { class: "card" },
      h("div", { class: "transport" },
        keyButton("prev", "prev"),
        keyButton("pause", "pause"),
        keyButton("resume", "play", "main"),
        keyButton("next", "next")),
      h("div", { class: "volume" }, [["down", "minus"], ["stop", "stop"], ["up", "plus"]].map(([key, glyph]) =>
        h("button", { type: "button", class: "tap", "aria-label": key, onclick: press(key) }, icon(glyph)))));
    const moods = h("div", { class: "moods" }, [["wave", "wave", "violet"], ["calm", "moon", "blue"], ["upbeat", "bolt", "orange"]].map(([key, glyph, color]) =>
      h("button", { type: "button", class: "tap c-" + color, onclick: press(key) }, icon(glyph), t(key))));
    const saying = state.mode === "say";
    const input = h("textarea", {
      rows: 2,
      maxlength: saying ? 900 : 100,
      placeholder: t(saying ? "say_ph" : "cmd_ph"),
      oninput: (e) => {
        state.draft = e.target.value;
      },
    });
    input.value = state.draft;
    const send = async () => {
      const text = input.value.trim();
      if (!text) {
        input.focus();
        return;
      }
      haptic("medium");
      const body = await call("speaker", "speaker." + state.mode, { text }).catch((e) => ({ ok: false, say: "err_" + e.message }));
      if (body.ok) {
        state.draft = "";
        input.value = "";
        haptic("ok");
        pulse(true);
        toast(t("speaker_sent"));
      } else {
        haptic("bad");
        toast(body.text || t(body.say));
      }
    };
    const composer = h("section", { class: "card" },
      kit.segmented([["command", t("cmd")], ["say", t("say")]], state.mode, (value) => {
        state.mode = value;
        draw("");
      }),
      h("div", { class: "field" },
        input,
        h("button", { type: "button", class: "send tap", "aria-label": t("send"), onclick: send }, icon("send"))),
      saying ? null : h("div", { class: "chips" }, t("cmd_chips").split("|").map((text) =>
        h("button", {
          type: "button",
          class: "chip tap",
          onclick: () => {
            haptic("pick");
            state.draft = text;
            input.value = text;
            send();
          },
        }, text))));
    return [
      kit.head(t("tab_speaker")),
      hero,
      controls,
      h("div", { class: "section" }, t("mood")),
      moods,
      composer,
      d.rejected ? h("div", { class: "alert" }, kit.tile("alert", "orange"), h("span", { class: "main" }, t("attention_speaker"), h("small", null, t("attention_speaker_sub")))) : null,
    ];
  };
}
