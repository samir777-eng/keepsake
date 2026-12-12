// The app's words in English and Arabic. Strings are plain text: show them only through text nodes (dom.ts h()).
// The language is stored once, in keepsake's settings.ui_language (ruling R9): setLang() only switches the page and
// calls the `persist` it is given (the Settings view passes act("settings-set", ...)); nothing here talks to Rust.
import en from "./i18n/en.json";
import ar from "./i18n/ar.json";

export type I18nKey = keyof typeof en;
export type Lang = "en" | "ar";

const WORDS: Record<Lang, Record<I18nKey, string>> = { en, ar };
let lang: Lang = "en";

/** The words for `key` in the current language, with each {name} replaced by vars[name] (as text). */
export function t(key: I18nKey, vars?: Record<string, string | number>): string {
  const s = WORDS[lang][key] ?? WORDS.en[key];
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m));
}

/** Switch the page's language: <html lang dir> (Arabic mirrors the whole layout) and the window title. */
export function setLang(l: Lang, persist?: (l: Lang) => unknown): void {
  lang = l === "ar" ? "ar" : "en";
  const root = document.documentElement;
  root.lang = lang;
  root.dir = lang === "ar" ? "rtl" : "ltr";
  document.title = t("app_name");
  if (persist) persist(lang);
}

export function getLang(): Lang {
  return lang;
}

/** The language to start with when keepsake has none stored: the OS locale, Arabic if it starts with "ar". */
export function langFromLocale(locale: string | undefined): Lang {
  return locale?.toLowerCase().startsWith("ar") ? "ar" : "en";
}
