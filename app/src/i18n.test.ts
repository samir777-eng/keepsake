// English and Arabic: the same keys, no empty Arabic string, the same {placeholders}, and <html lang/dir> follows.
import en from "./i18n/en.json";
import ar from "./i18n/ar.json";
import { getLang, setLang, t } from "./i18n";

const vars = (s: string): string[] => [...s.matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort();

afterEach(() => setLang("en"));

test("i18n_keys_match", () => {
  expect(Object.keys(ar).sort()).toEqual(Object.keys(en).sort());
  expect(Object.values(ar).every(v => v.trim() !== "")).toBe(true);
  expect(Object.values(en).every(v => v.trim() !== "")).toBe(true);
});

test("i18n_placeholders_match", () => {
  for (const k of Object.keys(en) as (keyof typeof en)[]) expect([k, vars(ar[k])]).toEqual([k, vars(en[k])]);
});

test("rtl_mirrors_layout", () => {
  setLang("ar");
  expect(document.documentElement.dir).toBe("rtl");
  expect(document.documentElement.lang).toBe("ar");
  expect(getLang()).toBe("ar");
  setLang("en");
  expect(document.documentElement.dir).toBe("ltr");
  expect(document.documentElement.lang).toBe("en");
});

test("set_lang_calls_the_injected_persist_only", () => { // R9: one store (keepsake settings), no IPC from i18n
  const seen: string[] = [];
  setLang("ar", l => { seen.push(l); });
  expect(seen).toEqual(["ar"]);
  setLang("en");
  expect(seen).toEqual(["ar"]);
});

test("t_fills_placeholders_and_follows_the_language", () => {
  expect(t("picked", { n: 3 })).toBe("3 picked");
  setLang("ar");
  expect(t("picked", { n: 3 })).toBe(ar.picked.replace("{n}", "3"));
  expect(t("rules")).toBe(ar.rules);
});

test("t_keeps_placeholder_text_as_text", () => {
  expect(t("found_version", { version: "<b>{n}</b>" })).toContain("<b>{n}</b>");
});
