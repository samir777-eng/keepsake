// Settings & health. Language, notifications and start at login change at once with no card confirm (ruling R14);
// the language is stored once, in keepsake's settings (R9). "What waits" appears only once keepsake has the B26
// approval policy (settings.approval, R10). It goes alone in its call with the setting the window showed
// (`expect_wait_for`); keepsake answers policy_changed when it moved, and the window reads it again and says so.
// Loosening it is strong (Rust's gate), so it shows no card confirm either: Touch ID / Windows Hello is its
// confirmation. A health fix asks the card confirm. "Look again" makes Rust forget
// the keepsake it found (or the failure it remembers) and search now.
import type { HealthItem, ReadData } from "../contract";
import { h } from "../dom";
import { getLang, setLang, t } from "../i18n";
import type { I18nKey, Lang } from "../i18n";
import { APP_SAYS } from "../api";
import type { WhereIs } from "../api";
import { changeButton, emptyState, errorNode, partsOf, runChange, viewShell } from "./common";
import type { Api, Unmount, ViewCtx } from "./common";

/** B26's policy values: "Only rules" waits for rule types; "Everything" for every note type (mcapture.TYPES). */
export const WAIT_RULES = ["feedback", "user"];
export const WAIT_ALL = ["user", "feedback", "project", "reference"];

const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every(x => b.includes(x));

export function mount(root: HTMLElement, api: Api, ctx: ViewCtx = {}): Unmount {
  const v = viewShell(root, "settings");
  let alive = true;
  const pane = h("div", { class: "settings" });
  const prefs = h("section", { class: "setting-group prefs" });
  const where = h("section", { class: "setting-group where" });
  const ollama = h("section", { class: "setting-group ollama" });
  const health = h("section", { class: "setting-group health" });
  pane.append(prefs, where, ollama, health);
  v.body.replaceChildren();
  v.detail.replaceChildren(pane);

  let settings: ReadData["settings"] | null = null;
  let settingsError: unknown = null;
  let login: boolean | null = null;
  let loginError: unknown = null;

  const group = (title: I18nKey, ...kids: (Node | null)[]): Node[] =>
    [h("h2", { class: "group-title" }, t(title)), ...kids.filter((k): k is Node => k !== null)];

  async function loadSettings(): Promise<void> {
    try {
      settings = await api.read("settings");
      settingsError = null;
    } catch (e) {
      settingsError = e;
    }
    if (alive) drawPrefs();
  }

  function drawPrefs(): void {
    const kids: Node[] = [];
    if (settingsError) kids.push(errorNode(settingsError));
    // What waits: only when keepsake has the policy (B26).
    const wait = settings?.approval?.wait_for;
    if (Array.isArray(wait)) {
      const onlyRules = sameSet(wait, WAIT_RULES);
      const radio = (value: "rules" | "all", label: I18nKey, checked: boolean) => {
        const r = h("input", { type: "radio", name: "what-waits", value, checked });
        r.addEventListener("change", () => { if (r.checked) void setWait(value === "rules" ? WAIT_RULES : WAIT_ALL); });
        return h("label", { class: "choice" }, r, " ", t(label));
      };
      kids.push(h("fieldset", { class: "setting" }, h("legend", {}, t("what_waits")),
        radio("rules", "wait_rules", onlyRules), radio("all", "wait_all", !onlyRules)));
    }
    // Language: keepsake's ui_language, else the language the app runs in now.
    const lang = h("select", { class: "language", "aria-label": t("language") },
      h("option", { value: "en", lang: "en" }, t("lang_en")), h("option", { value: "ar", lang: "ar" }, t("lang_ar")));
    lang.value = settings?.ui_language ?? getLang();
    lang.disabled = settings === null;
    lang.addEventListener("change", () => { void setLanguage(lang.value === "ar" ? "ar" : "en"); });
    kids.push(h("label", { class: "setting" }, h("span", {}, t("language")), lang));
    // Notifications (keepsake's app_notifications).
    const notes = h("input", { type: "checkbox", class: "notifications", checked: settings?.app_notifications !== false });
    notes.disabled = settings === null;
    notes.addEventListener("change", () => { void setSetting({ app_notifications: notes.checked }); });
    kids.push(h("label", { class: "setting check-setting" }, notes, " ", t("notifications")));
    // Start at login (kept by the OS through Rust).
    const start = h("input", { type: "checkbox", class: "start-login", checked: login === true });
    start.disabled = login === null && loginError === null;
    start.addEventListener("change", () => { void setLogin(start); });
    kids.push(h("label", { class: "setting check-setting" }, start, " ", t("start_login")));
    if (loginError) kids.push(errorNode(loginError));
    prefs.replaceChildren(...kids);
  }

  /** keepsake's settings controls (not start at login, which Rust keeps) off while a settings change runs. */
  const controlsOff = () => {
    for (const c of prefs.querySelectorAll<HTMLInputElement | HTMLSelectElement>("input:not(.start-login), select")) c.disabled = true;
  };

  /** One settings change: controls off, act, then the controls as keepsake has them (a busy, refused or cancelled
   *  change puts the radio / select / box back). */
  async function change(args: { ui_language?: Lang; app_notifications?: boolean; approval_wait_for?: string[];
    expect_wait_for?: string[] }, after?: (d: ReadData["settings"]) => void): Promise<void> {
    controlsOff();
    const ok = await runChange(api, v, {
      cmd: "settings-set", args, reload: loadSettings, explain: { policy_changed: "err_policy_changed" },
      done: d => { settings = d; after?.(d); return [t("done_setting")]; },
    });
    if (!alive) return;
    if (ok) drawPrefs();
    else await loadSettings();
  }

  const setSetting = (args: { app_notifications?: boolean; approval_wait_for?: string[] }) => change(args);
  /** What waits, alone in its call, with the setting this window showed (keepsake compares it under its lock). */
  function setWait(waitFor: string[]): Promise<void> {
    const shown = settings?.approval?.wait_for;
    if (!Array.isArray(shown)) return Promise.resolve();
    return change({ approval_wait_for: waitFor, expect_wait_for: [...shown] });
  }

  function setLanguage(l: Lang): Promise<void> {
    return change({ ui_language: l }, d => {
      const now: Lang = d.ui_language === "ar" ? "ar" : d.ui_language === "en" ? "en" : l;
      setLang(now);
      ctx.onLang?.(now);
      redraw();
    });
  }

  async function loadLogin(): Promise<void> {
    try {
      login = await api.startAtLogin();
      loginError = null;
    } catch (e) {
      loginError = e;
    }
    if (alive) drawPrefs();
  }

  async function setLogin(box: HTMLInputElement): Promise<void> {
    v.say(null);
    try {
      login = await api.setStartAtLogin(box.checked);
      loginError = null;
      v.say(t("done_setting"));
    } catch (e) {
      v.say(errorNode(e));
    }
    box.checked = login === true; // the state Rust last reported
  }

  function drawWhere(w: WhereIs | null, failed?: unknown): void {
    const again = h("button", { type: "button", class: "btn quiet look-again", "on:click": () => { void lookAgain(); } }, t("look_again"));
    const path = (label: I18nKey, p: string) => h("p", { class: "path" }, t(label), ": ", h("bdi", { dir: "ltr" }, p));
    const kids: (Node | null)[] = [];
    if (failed) kids.push(errorNode(failed));
    else if (w && "python" in w) {
      kids.push(h("p", {}, t("found_version", { version: w.version })), path("mind_label", w.mind), path("python_label", w.python));
    } else if (w) {
      const key = (APP_SAYS.includes(w.code) ? `err_app_${w.code}` : "err_app_not_found_keepsake") as I18nKey;
      kids.push(h("p", { class: "error" }, t(key)),
        h("p", {}, t("looked_label")), h("ul", { class: "looked" }, ...w.looked.map(p => h("li", {}, h("bdi", { dir: "ltr" }, p)))));
    }
    where.replaceChildren(...group("where_found", ...kids, h("div", { class: "actions" }, again)));
  }

  async function loadWhere(): Promise<void> {
    try {
      const w = await api.whereIs();
      if (alive) drawWhere(w);
    } catch (e) {
      if (alive) drawWhere(null, e);
    }
  }

  async function lookAgain(): Promise<void> {
    where.setAttribute("aria-busy", "true");
    try {
      const w = await api.lookAgain();
      if (alive) drawWhere(w);
    } catch (e) {
      if (alive) drawWhere(null, e);
    } finally {
      where.removeAttribute("aria-busy");
    }
  }

  let lastHealth: ReadData["health"] | null = null;

  function drawHealth(hl: ReadData["health"] | null, failed?: unknown): void {
    lastHealth = hl;
    ollama.replaceChildren(...group("ollama", hl ? h("p", {}, t(`ollama_${hl.ollama}` as I18nKey)) : null));
    if (failed || !hl) {
      health.replaceChildren(...group("health", failed ? errorNode(failed) : emptyState("loading")));
      return;
    }
    const item = (x: HealthItem) => h("li", { class: `health-item ${x.level ?? ""}`.trim() },
      h("span", { class: "health-text", dir: "auto" }, x.text),
      x.fix ? changeButton(t("fix"), { cls: "fix", onClick: () => { void fix(x.fix as "reindex" | "migrate"); } }) : null);
    health.replaceChildren(...group("health",
      h("p", { class: "summary", dir: "auto" }, hl.summary),
      hl.items.length ? h("ul", { class: "health-items" }, ...hl.items.map(item)) : emptyState("health_empty")));
  }

  async function loadHealth(): Promise<void> {
    try {
      const hl = await api.read("health");
      if (alive) drawHealth(hl);
    } catch (e) {
      if (alive) drawHealth(null, e);
    }
  }

  async function fix(name: "reindex" | "migrate"): Promise<void> {
    await runChange(api, v, {
      cmd: "fix", args: { fix: name }, reload: loadHealth,
      confirm: partsOf(name === "reindex" ? "confirm_fix_reindex" : "confirm_fix_migrate"),
      ok: t("fix"),
      done: d => { drawHealth(d.health); return [t("done_fixed")]; },
    });
  }

  /** The whole view in the language now (after a language change). */
  function redraw(): void {
    const title = v.listPane.querySelector("h1");
    if (title) title.textContent = t("settings");
    drawPrefs();
    void loadWhere();
    drawHealth(lastHealth);
  }

  drawPrefs();
  drawWhere(null);
  drawHealth(null);
  void loadSettings();
  void loadLogin();
  void loadWhere();
  void loadHealth();
  return () => {
    alive = false;
    root.replaceChildren();
    root.classList.remove("view");
  };
}
