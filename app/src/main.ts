// Boot: language, the drawer and one view at a time (views/*.ts), plus the keyboard. Everything is drawn with h()
// (text only); counts and tray navigation arrive as events from Rust (listen only). Changes go through the views'
// `act` calls; Rust owns every confirmation.
import { listen } from "@tauri-apps/api/event";
import { act, lookAgain, read, setStartAtLogin, startAtLogin, whereIsKeepsake } from "./api";
import type { ReadData } from "./contract";
import { h } from "./dom";
import { langFromLocale, setLang } from "./i18n";
import { handleKey, onCounts } from "./keys";
import type { Nav } from "./keys";
import { SECTIONS, sidebar, visibleCounts } from "./views/common";
import type { Api, Section, Unmount, ViewCtx } from "./views/common";
import { mount as rules } from "./views/rules";
import { mount as changed } from "./views/changed";
import { mount as inbox } from "./views/inbox";
import { mount as notes } from "./views/notes";
import { mount as settings } from "./views/settings";

type Counts = ReadData["counts"];

const VIEWS: Record<Section, (root: HTMLElement, api: Api, ctx: ViewCtx) => Unmount> = { rules, changed, inbox, notes, settings };
const api: Api = { read, act, whereIs: whereIsKeepsake, lookAgain, startAtLogin, setStartAtLogin };

const root = document.getElementById("app");
const state: { section: Section; counts?: Counts; b26: boolean } = { section: "rules", b26: false };
const view = h("div", { class: "view" });
let nav: HTMLElement = h("nav");
let unmount: Unmount | null = null;

/** The sections the drawer shows: Changed only once keepsake has it (version.b26, ruling R10). */
const shown = (): Section[] => SECTIONS.filter(s => s !== "changed" || state.b26);

function drawNav(): void {
  const next = sidebar(state.section, {
    counts: visibleCounts(state.counts, state.b26), changed: state.b26, onGo: s => { show(s); },
  });
  nav.replaceWith(next);
  nav = next;
}

function show(section: Section): void {
  if (!shown().includes(section)) section = "rules";
  state.section = section;
  drawNav();
  unmount?.();
  unmount = VIEWS[section](view, api, { onLang: () => { drawNav(); } });
}

const keys: Nav = { sections: shown, current: () => state.section, show, view: () => unmount };

async function boot(): Promise<void> {
  if (!root) return;
  setLang(langFromLocale(navigator.language));
  root.className = "shell";
  root.replaceChildren(nav, view);
  try {
    const s = await read("settings");
    if (s.ui_language) setLang(s.ui_language);
  } catch { /* an older keepsake or inside Claude Code: keep the OS language */ }
  try {
    state.b26 = (await read("version")).b26 === true;
  } catch { /* the view below shows what failed */ }
  try {
    state.counts = await read("counts");
  } catch { /* no counts: the drawer shows none */ }
  show(state.section);
  document.addEventListener("keydown", e => { handleKey(e, keys); });
  await listen<Counts>("counts", e => {
    const before = state.counts;
    state.counts = e.payload;
    drawNav();
    onCounts(before, e.payload, keys); // the open list refreshes in place: picks, card, typing and status stay
  });
  await listen<string>("navigate", e => {
    if ((SECTIONS as readonly string[]).includes(e.payload)) show(e.payload as Section);
  });
}

void boot();
