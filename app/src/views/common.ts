// The parts every view is built from: the drawer (sidebar), a card list, the index card, the empty state, the card
// "Are you sure?" (owner decision Q2, ruling R13) and the change lock. Note text only ever goes in as text nodes.
import { KeepsakeError } from "../api";
import type { act, lookAgain, read, setStartAtLogin, startAtLogin, whereIsKeepsake } from "../api";
import type { ArgsOf, ChangeCommand, DataOf, DiffRow, ErrorCode } from "../contract";
import { h } from "../dom";
import { t } from "../i18n";
import type { I18nKey, Lang } from "../i18n";

export type Section = "rules" | "changed" | "inbox" | "notes" | "settings";
export const SECTIONS: readonly Section[] = ["rules", "changed", "inbox", "notes", "settings"];

export type SidebarOpts = {
  counts?: Partial<Record<Section, number>>;
  /** false while keepsake has no `changed` (version.b26 !== true, ruling R10): the entry and its badge are hidden. */
  changed: boolean;
  onGo?: (s: Section) => void;
};

/** The drawer: one button per section, the open one marked aria-current. Rules that wait get a red count. */
export function sidebar(active: Section, opts: SidebarOpts): HTMLElement {
  const entries = SECTIONS.filter(s => s !== "changed" || opts.changed).map(s => {
    const n = opts.counts?.[s];
    const showCount = typeof n === "number" && (s === "notes" || n > 0) && s !== "settings";
    const b = h("button", {
      type: "button", class: "nav-item", "data-section": s, "aria-current": s === active ? "page" : false,
      "on:click": () => opts.onGo?.(s),
    }, h("span", { class: "nav-label" }, t(s)),
    showCount ? h("span", { class: s === "rules" ? "count attention" : "count" }, String(n)) : null);
    return h("li", {}, b);
  });
  return h("nav", { class: "sidebar", "aria-label": t("sections_label") },
    h("p", { class: "brand" }, t("app_name")), h("ul", {}, ...entries));
}

export type ListOpts<T> = {
  key: (item: T) => string;
  /** Rows can be picked (Space, or the box at the row's start) for a group change. */
  multi?: boolean;
  /** At most this many picked at once (keepsake's own limit: rules.max, inbox.max). */
  max?: number;
  /** Whether row `id` may join the rows picked now (a rule that must be approved by itself, an undo that cannot run).
   *  A row that may not shows its box disabled. */
  pickable?: (id: string, picked: ReadonlySet<string>) => boolean;
  /** A plain sentence saying why some boxes are disabled now, or null. Shown after "n picked". */
  why?: (picked: ReadonlySet<string>) => string | null;
  label?: I18nKey;
  /** Rows picked when the list is drawn again (a refresh keeps the person's picks); ids not in `items` are dropped. */
  picked?: string[];
  /** The row to mark open when drawn (no onOpen call: the view keeps its card as it is). */
  openId?: string | null;
  onOpen?: (item: T) => void;
  onSelect?: (ids: string[]) => void;
};

/** A keyboard-friendly list of cards: arrows move, Enter or a click opens, Space picks (multi). `render` draws one
 *  row's content and must build it from text nodes (dom.ts h()). The open row is aria-current="true". */
export function list<T>(items: T[], render: (item: T) => Node, opts: ListOpts<T>): HTMLElement {
  const ids = new Set(items.map(opts.key));
  const picked = new Set<string>(opts.multi ? (opts.picked ?? []).filter(id => ids.has(id)) : []);
  const note = h("p", { class: "list-note", role: "status" });
  const box = h("div", {
    class: "list", role: "listbox", "aria-label": opts.label ? t(opts.label) : false,
    "aria-multiselectable": opts.multi ? "true" : false,
  });
  const rows: HTMLElement[] = [];
  const checks = new Map<string, HTMLInputElement>();

  const blocked = (id: string): boolean => !picked.has(id) && (
    (opts.max !== undefined && picked.size >= opts.max) || (opts.pickable ? !opts.pickable(id, picked) : false));
  const refresh = () => {
    for (const [id, c] of checks) {
      c.checked = picked.has(id);
      c.disabled = blocked(id);
    }
    const parts = [picked.size ? t("picked", { n: picked.size }) : "",
      opts.max !== undefined && picked.size >= opts.max ? t("max_batch", { max: opts.max }) : "",
      opts.why?.(picked) ?? ""];
    note.textContent = parts.filter(Boolean).join(" · ");
  };
  const open = (row: HTMLElement, item: T) => {
    for (const r of rows) {
      r.classList.toggle("open", r === row);
      if (r === row) r.setAttribute("aria-current", "true");
      else r.removeAttribute("aria-current");
      if (!opts.multi) r.setAttribute("aria-selected", String(r === row));
    }
    opts.onOpen?.(item);
  };
  const toggle = (row: HTMLElement, id: string) => {
    if (!opts.multi) return;
    if (picked.has(id)) picked.delete(id);
    else if (blocked(id)) {
      refresh();
      return;
    } else picked.add(id);
    row.setAttribute("aria-selected", String(picked.has(id)));
    refresh();
    opts.onSelect?.([...picked]);
  };
  const move = (from: number, to: number) => {
    const i = Math.max(0, Math.min(rows.length - 1, to));
    rows[from].tabIndex = -1;
    rows[i].tabIndex = 0;
    rows[i].focus();
  };

  items.forEach((item, i) => {
    const id = opts.key(item);
    // A real box for the pointer; keyboard and screen readers pick with Space on the row (aria-selected).
    const check = opts.multi
      ? h("input", { type: "checkbox", class: "check", tabindex: "-1", "aria-hidden": "true" })
      : null;
    if (check) checks.set(id, check);
    const row = h("div", {
      class: "row", role: "option", "aria-selected": "false", "data-id": id,
      "on:click": e => {
        if (check && e.target === check) {
          e.stopPropagation();
          toggle(row, id);
        } else open(row, item);
      },
      "on:keydown": e => {
        const k = (e as KeyboardEvent).key;
        const at = rows.indexOf(row);
        if (k === " ") { e.preventDefault(); toggle(row, id); }
        else if (k === "Enter") { e.preventDefault(); open(row, item); }
        else if (k === "ArrowDown") { e.preventDefault(); move(at, at + 1); }
        else if (k === "ArrowUp") { e.preventDefault(); move(at, at - 1); }
        else if (k === "Home") { e.preventDefault(); move(at, 0); }
        else if (k === "End") { e.preventDefault(); move(at, rows.length - 1); }
      },
    }, check, h("div", { class: "row-body" }, render(item)));
    row.tabIndex = i === 0 ? 0 : -1;
    if (picked.has(id)) row.setAttribute("aria-selected", "true");
    if (opts.openId != null && id === opts.openId) {
      row.classList.add("open");
      row.setAttribute("aria-current", "true");
      if (!opts.multi) row.setAttribute("aria-selected", "true");
    }
    rows.push(row);
    box.append(row);
  });
  refresh();
  return h("div", { class: "list-wrap" }, box, note);
}

export type CardOpts = {
  title: string;
  project?: string;
  kind?: "new" | "changed";
  /** A rule that waits for the person: the red stamp. */
  waiting?: boolean;
  lines: string[];
  diff?: DiffRow[] | null;
  /** Small blocks under the title (a reason, a hint, the history), built by the view from text nodes. */
  notes?: (Node | null)[];
  actions?: Node[];
};

const DIFF_CLASS = { "@": "at", "-": "del", "+": "add" } as const;

/** The index card: ruled face, red top edge, a rotated "waiting" stamp only when the rule waits. Each line is its own
 *  dir="auto" text block, so an Arabic line in an English note (or the other way round) reads the right way. */
export function card(o: CardOpts): HTMLElement {
  const meta = [o.project ? h("span", { dir: "auto" }, o.project) : null,
    o.kind ? h("span", {}, t(o.kind === "new" ? "kind_new" : "kind_changed")) : null].filter(x => x !== null);
  const diff = o.diff?.length
    ? h("section", { class: "diff", "aria-label": t("diff_label") }, ...o.diff.map(r =>
      h("div", { class: `diff-row ${DIFF_CLASS[r.op]}` },
        r.op === "@" ? null : h("span", { class: "diff-op", "aria-hidden": "true" }, r.op === "-" ? "−" : "+"),
        r.op === "@" ? null : h("span", { class: "sr" }, t(r.op === "-" ? "diff_removed" : "diff_added")),
        h("span", { class: "diff-text", dir: "auto" }, r.text))))
    : null;
  return h("article", { class: o.waiting ? "card waiting" : "card" },
    o.waiting ? h("span", { class: "stamp" }, t("waiting")) : null,
    h("header", { class: "card-head" },
      h("h2", { class: "card-title", dir: "auto" }, o.title),
      meta.length ? h("p", { class: "meta" }, ...meta.flatMap((m, i) => (i ? [" · ", m] : [m]))) : null),
    o.notes?.some(n => n !== null) ? h("div", { class: "card-notes" }, ...o.notes) : null,
    h("div", { class: "card-body" }, ...o.lines.map(l => h("div", { class: "line", dir: "auto" }, l))),
    diff,
    o.actions?.length ? h("div", { class: "actions" }, ...o.actions) : null);
}

/** A quiet sentence for an empty list or pane. */
export function emptyState(key: I18nKey): HTMLElement {
  return h("p", { class: "empty" }, t(key));
}

/** Words for a confirm or a status line: our own fixed text, with note-derived text (a title) isolated in its own
 *  <bdi> so an Arabic title in an English sentence (or the other way round) cannot reorder the sentence. */
export type Part = string | { title: string };

/** t(key) split at {title}: the fixed words as text, the title as an isolated part. Other {vars} are filled in. */
export function partsOf(key: I18nKey, vars: { title?: string; [k: string]: string | number | undefined } = {}): Part[] {
  const { title, ...rest } = vars;
  const filled = t(key, Object.fromEntries(Object.entries(rest).filter(([, v]) => v !== undefined)) as Record<string, string | number>);
  if (title === undefined) return [filled];
  return filled.split("{title}").flatMap((s, i) => (i ? [{ title }, s] : [s])).filter(p => p !== "");
}

/** Draw parts as nodes: strings as text, titles in a dir="auto" <bdi>. */
export function drawParts(parts: Part[]): Node[] {
  return parts.map(p => (typeof p === "string" ? document.createTextNode(p) : h("bdi", { dir: "auto" }, p.title)));
}

let confirmIds = 0;
/** The confirm cards open now, oldest first: only the newest answers keys; the window stays inert until all close. */
const openConfirms: number[] = [];

/** The card-styled "Are you sure?" for in-app-level changes (undo, reject, inbox drop, fact edits, delete, fixes).
 *  Strong changes show none: Touch ID / Windows Hello is their confirmation. Resolves true only on the OK button;
 *  Escape, Cancel and a click outside resolve false. Focus starts on Cancel, stays inside (Tab from anywhere else goes
 *  to Cancel), and goes back to where it was. The rest of the window is inert while any confirm is open. */
export function confirmCard(o: { text: string | Part[]; ok?: string; cancel?: string }): Promise<boolean> {
  const n = ++confirmIds;
  const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const app = document.getElementById("app");
  return new Promise(resolve => {
    const done = (yes: boolean) => {
      backdrop.remove();
      document.removeEventListener("keydown", onKey, true);
      openConfirms.splice(openConfirms.indexOf(n), 1);
      if (openConfirms.length === 0) app?.removeAttribute("inert");
      before?.focus();
      resolve(yes);
    };
    const okB = h("button", { type: "button", class: "btn primary ok", "on:click": () => done(true) }, o.ok ?? t("confirm_ok"));
    const cancelB = h("button", { type: "button", class: "btn quiet cancel", "on:click": () => done(false) },
      o.cancel ?? t("confirm_cancel"));
    const focusables = [okB, cancelB];
    const text = typeof o.text === "string" ? [o.text] : o.text;
    const dialog = h("div", {
      class: "card confirm", role: "alertdialog", "aria-modal": "true",
      "aria-labelledby": `confirm-title-${n}`, "aria-describedby": `confirm-text-${n}`,
    }, h("h2", { class: "card-title", id: `confirm-title-${n}` }, t("confirm_title")),
    h("p", { class: "line", id: `confirm-text-${n}` }, ...drawParts(text)),
    h("div", { class: "actions" }, okB, cancelB));
    // Keys are caught at the document while this card is the newest one, so focus outside it cannot escape.
    const onKey = (e: KeyboardEvent) => {
      if (openConfirms[openConfirms.length - 1] !== n) return; // a newer card is on top
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); }
      else if (e.key === "Tab") {
        e.preventDefault();
        e.stopPropagation();
        const at = focusables.indexOf(document.activeElement as HTMLButtonElement);
        if (at < 0) { cancelB.focus(); return; }
        focusables[(at + (e.shiftKey ? -1 : 1) + focusables.length) % focusables.length].focus();
      }
    };
    const backdrop = h("div", {
      class: "backdrop",
      "on:click": e => { if (e.target === backdrop) done(false); },
    }, dialog);
    openConfirms.push(n);
    app?.setAttribute("inert", "");
    document.addEventListener("keydown", onKey, true);
    document.body.append(backdrop);
    cancelB.focus();
  });
}

export type Locked<T> = { value: T } | { error: unknown } | { busy: true };

let inFlight = false;
let preparing = false; // a change is getting ready (Save's preview) before its act

/** True while a change runs: views draw new change buttons disabled. */
export function changing(): boolean {
  return inFlight || preparing;
}

/** Run one change with every change button (button[data-change]) disabled, so no click queues behind it (Rust refuses
 *  a second change with `busy` too). A second change while one runs is refused with {busy: true}, not queued. When
 *  it ends, EVERY change button is enabled again except those a view disabled for a reason (data-blocked), also
 *  ones drawn while the change ran. After ANY error (including a group that stopped part way, "k of n") the lists are
 *  reloaded once the buttons are back. */
export async function withChangeLock<T>(run: () => Promise<T>, reload: () => unknown): Promise<Locked<T>> {
  if (inFlight) return { busy: true };
  inFlight = true;
  changeButtonsOff(true);
  document.body.setAttribute("aria-busy", "true");
  let out: Locked<T>;
  try {
    out = { value: await run() };
  } catch (error) {
    out = { error };
  } finally {
    inFlight = false;
    changeButtonsOff(false);
    document.body.removeAttribute("aria-busy");
  }
  if ("error" in out) {
    try { await reload(); } catch { /* the reload shows its own error */ }
  }
  return out;
}

/** Every change button off, or back on except those a view disabled for a reason (data-blocked). */
function changeButtonsOff(off: boolean): void {
  for (const b of document.querySelectorAll<HTMLButtonElement>("button[data-change]")) b.disabled = off || b.hasAttribute("data-blocked");
}

/** A change button: disabled (and marked data-blocked, so the change lock leaves it so) when `blocked`; drawn
 *  disabled while a change runs. `title` is the plain reason a blocked button cannot be used. */
export function changeButton(label: string, o: { cls: string; primary?: boolean; blocked?: boolean; reason?: string;
  onClick: () => void; role?: "selection" | "item" }): HTMLButtonElement {
  const b = h("button", {
    type: "button", class: `btn ${o.primary ? "primary" : "quiet"} ${o.cls}`, "data-change": "",
    "data-blocked": o.blocked === true, "data-primary": o.role ?? false, title: o.blocked && o.reason ? o.reason : false,
    "on:click": () => { if (!b.disabled) o.onClick(); },
  }, label);
  b.disabled = o.blocked === true || changing();
  return b;
}

/** keepsake draws characters outside its allow-list as <U+XXXX>; such drawn text must never be written back as the
 *  note (ruling R11), so edit is offered only when no line holds a marker. */
export function hasCodeMarker(lines: string[]): boolean {
  return lines.some(l => /<U\+[0-9A-F]{4,6}>/.test(l));
}

// ---------------------------------------------------------------------------------------------- views (Task 7)

/** What a view may call. The real one is api.ts; tests pass a fake that records calls. Rust owns every gate. */
export type Api = {
  read: typeof read;
  act: typeof act;
  whereIs: typeof whereIsKeepsake;
  lookAgain: typeof lookAgain;
  startAtLogin: typeof startAtLogin;
  setStartAtLogin: typeof setStartAtLogin;
};

/** What mount() returns: call it to take the view down. `refresh` reads the lists again keeping the person's picks,
 *  the open card and typed text (main calls it when a count changes); `escape` closes the open card and answers
 *  whether it did (never while an editor is open). */
export type Unmount = (() => void) & { refresh?: () => Promise<void>; escape?: () => boolean };

/** Make a view's handle. */
export function handle(down: () => void, more: { refresh?: () => Promise<void>; escape?: () => boolean } = {}): Unmount {
  return Object.assign(down, more);
}

/** What main.ts tells a view: the language changed in Settings (main redraws the drawer). */
export type ViewCtx = { onLang?: (l: Lang) => void };

/** The i18n key of a failed call's plain message: keepsake's refusals are err_<code>, the app's own err_app_<code>
 *  (so keepsake's bad_request / busy / contract and the app's stay apart). Anything else is the app's bad_output. */
export function errorKey(e: unknown, explain: Explain = {}): I18nKey {
  if (e instanceof KeepsakeError && e.source === "keepsake") {
    const own = explain[e.code as ErrorCode];
    if (own) return own;
    if (e.code === "refused" && e.message.startsWith(UNDER_CLAUDE_CODE)) return "err_refused_under_claude_code";
  }
  if (e instanceof KeepsakeError) return (e.source === "app" ? `err_app_${e.code}` : `err_${e.code}`) as I18nKey;
  return "err_app_bad_output";
}

/** A view's own words for some of keepsake's refusals (inbox-keep's note_changed is about a suggestion). */
export type Explain = Partial<Record<ErrorCode, I18nKey>>;

/** How mapp.py's `refused` begins when a process above `mind app` is Claude Code (Plan 1 Task 11; pinned by a test
 *  against mapp.py): said as its own plain sentence, not the general "did not make this change". */
const UNDER_CLAUDE_CODE = "mind app changes do not run under Claude Code";

/** A failed call in plain words. keepsake's own message (its words, drawn by keepsake, e.g. "2 of 3 saved, then
 *  ...") follows in its own dir="auto" span; the app's messages are already said by our sentence. */
export function errorNode(e: unknown, explain: Explain = {}): HTMLElement {
  const own = e instanceof KeepsakeError && e.source === "keepsake" && e.message.trim() !== "";
  return h("p", { class: "error" }, t(errorKey(e, explain)),
    own ? " " : null, own ? h("span", { class: "from-keepsake", dir: "auto" }, (e as KeepsakeError).message) : null);
}

/** One view's panes inside `root`: the list pane (title, a status line, the list, the group buttons) and the detail
 *  pane. `root` takes part in the window grid (display: contents). Only the status line is a live region. */
export function viewShell(root: HTMLElement, title: I18nKey) {
  const status = h("p", { class: "status", role: "status" });
  const head = h("div", { class: "list-head" });
  const body = h("div", { class: "list-body" });
  const tools = h("div", { class: "list-tools" });
  const listPane = h("section", { class: "list-pane" }, h("h1", {}, t(title)), head, status, body, tools);
  const detail = h("section", { class: "detail" }, emptyState("loading"));
  root.classList.add("view");
  root.replaceChildren(listPane, detail);
  return {
    listPane, head, status, body, tools, detail,
    say(x: Node | string | null) { status.replaceChildren(...(x === null ? [] : [x])); },
    fail(e: unknown) { body.replaceChildren(errorNode(e)); tools.replaceChildren(); detail.replaceChildren(); },
  };
}
export type Shell = ReturnType<typeof viewShell>;

/** One change from a view: the card confirm first when `confirm` is given (in-app-level changes only; strong ones
 *  pass none), then `act` under the change lock. A refused or failed change says why in `shell`'s status line (the
 *  lock has reloaded the lists); a cancel at the gate changes nothing on screen; a done change reloads, then says
 *  `done`. True only when the change was made. */
export async function runChange<C extends ChangeCommand>(api: Api, shell: Shell, o: {
  cmd: C; args: ArgsOf<C>; confirm?: Part[]; ok?: string; reload: () => Promise<unknown>;
  done?: (d: DataOf<C>) => Part[] | null;
  /** Runs first with every change button off (so a double click cannot start a second one): e.g. keepsake's preview.
   *  Answers null to stop, or the confirm to ask (undefined = none). A failure is said and stops. */
  prepare?: () => Promise<{ confirm?: Part[] } | null>;
  /** This change's own words for some refusals (the lists are reloaded first, as for every refusal). */
  explain?: Explain;
}): Promise<boolean> {
  if (changing()) {
    shell.say(t("err_app_busy"));
    return false;
  }
  let ask = o.confirm;
  if (o.prepare) {
    preparing = true;
    changeButtonsOff(true);
    shell.say(null);
    try {
      const r = await o.prepare();
      if (r === null) return false;
      ask = r.confirm;
    } catch (e) {
      shell.say(errorNode(e));
      return false;
    } finally {
      preparing = false;
      changeButtonsOff(false);
    }
  }
  if (ask && !(await confirmCard({ text: ask, ok: o.ok }))) return false;
  shell.say(null);
  const r = await withChangeLock(() => api.act(o.cmd, o.args), o.reload);
  if ("busy" in r) {
    shell.say(t("err_app_busy"));
    return false;
  }
  if ("error" in r) {
    shell.say(errorNode(r.error, o.explain));
    return false;
  }
  if ("cancelled" in r.value) return false;
  const data = r.value.done;
  await o.reload();
  const said = o.done?.(data);
  if (said) shell.say(h("span", {}, ...drawParts(said)));
  return true;
}

/** Counts the drawer may show: keepsake's `changed` count only once it has Changed (version.b26, ruling R10). */
export function visibleCounts<T extends Record<string, unknown>>(counts: T | undefined, b26: boolean): Partial<Record<Section, number>> | undefined {
  if (!counts) return undefined;
  const out: Partial<Record<Section, number>> = {};
  for (const s of SECTIONS) {
    const n = counts[s];
    if (typeof n === "number" && (s !== "changed" || b26)) out[s] = n;
  }
  return out;
}

/** Cmd/Ctrl+Enter: the primary change of the selection when one is picked, else of the open card (still gated). */
export function primaryButton(root: ParentNode): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>('button[data-primary="selection"]:not(:disabled)')
    ?? root.querySelector<HTMLButtonElement>('button[data-primary="item"]:not(:disabled)');
}
