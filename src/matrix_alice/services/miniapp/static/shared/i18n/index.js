import { MESSAGES } from "./messages.js";

export function createI18n(initialLanguage = "ru") {
  let lang = initialLanguage === "en" ? "en" : "ru";

  const t = (key, vars) => {
    let text = (MESSAGES[lang] || MESSAGES.ru)[key] || key;
    for (const name in vars || {}) text = text.replace("{" + name + "}", vars[name]);
    return text;
  };

  return {
    t,
    locale: () => (lang === "en" ? "en-GB" : "ru-RU"),
    language: () => lang,
    setLanguage(next) {
      if (!next || next === lang) return false;
      lang = String(next);
      return true;
    },
  };
}
