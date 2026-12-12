// All notes: every memory note, narrowed by project, type and a search box (keepsake's own search, 250 ms after the
// last key; the view only keeps the rows whose ids keepsake returned). The card shows the note and its history.
// Edit: a plain <textarea> (its value set through .value); Save asks keepsake's preview first, shows the drawn change,
// then a fact edit asks the card confirm while a rule edit goes straight to Rust's strong gate (ruling R8). The text
// starts from keepsake's raw `note.text` (R11); a note drawn with a <U+…> code and no raw text (not UTF-8, or an older
// keepsake) cannot be edited, so drawn text is never written back. Delete: card confirm.
import type { NoteDetail, NoteRow, ReadData } from "../contract";
import { h } from "../dom";
import { t } from "../i18n";
import { card, changeButton, emptyState, errorNode, handle, hasCodeMarker, list, partsOf, projectLabel, runChange, typeLabel, viewShell, whyLabel } from "./common";
import type { Api, Unmount, ViewCtx } from "./common";

export const SEARCH_WAIT_MS = 250;

export function mount(root: HTMLElement, api: Api, _ctx: ViewCtx = {}): Unmount {
  const v = viewShell(root, "notes");
  let alive = true;
  let rows: NoteRow[] = [];
  let found: string[] | null = null; // ids keepsake's search returned, in its order; null = no search
  let openId: string | null = null;
  let editing = false; // the note editor is open: nothing redraws the detail behind the person's typing
  let last = ""; // the last list answer (JSON); the same answer draws nothing again
  let timer: ReturnType<typeof setTimeout> | undefined;
  let searches = 0; // the newest search; an older answer is dropped
  let opens = 0; // the newest note read; an older answer is dropped

  const search = h("input", { type: "search", class: "search", "aria-label": t("search_label"), placeholder: t("search_label"), dir: "auto" });
  const project = h("select", { class: "project-filter", "aria-label": t("all_projects") });
  const type = h("select", { class: "type-filter", "aria-label": t("all_types") });
  v.head.replaceChildren(search, h("div", { class: "filters" }, project, type));
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { void runSearch(search.value); }, SEARCH_WAIT_MS);
  });
  project.addEventListener("change", drawList);
  type.addEventListener("change", drawList);

  const options = (sel: HTMLSelectElement, all: string, values: string[], label: (x: string) => string) => {
    const keep = sel.value;
    sel.replaceChildren(h("option", { value: "" }, all), ...values.map(x => h("option", { value: x }, label(x))));
    sel.value = values.includes(keep) ? keep : "";
  };

  async function load(): Promise<void> {
    let data: ReadData["notes"];
    try {
      data = await api.read("notes");
    } catch (e) {
      if (alive) v.fail(e);
      last = "";
      return;
    }
    if (!alive) return;
    const answer = JSON.stringify(data);
    if (answer === last) return; // nothing new: the list, filters, search and card stay as they are
    last = answer;
    rows = data.items;
    const uniq = (xs: (string | null)[]) => [...new Set(xs.filter((x): x is string => !!x))].sort();
    options(project, t("all_projects"), uniq(rows.map(r => r.project)), projectLabel);
    options(type, t("all_types"), uniq(rows.map(r => r.type)), typeLabel);
    drawList();
  }

  async function runSearch(q: string): Promise<void> {
    const mine = ++searches;
    if (!q.trim()) {
      found = null;
      drawList();
      return;
    }
    try {
      const r = await api.read("search", { q });
      if (!alive || mine !== searches) return;
      found = r.ids;
    } catch (e) {
      if (alive && mine === searches) v.say(errorNode(e));
      return;
    }
    drawList();
  }

  function shown(): NoteRow[] {
    let out = rows.filter(r => (!project.value || r.project === project.value) && (!type.value || r.type === type.value));
    if (found) {
      const at = new Map(found.map((id, i) => [id, i]));
      out = out.filter(r => at.has(r.id)).sort((a, b) => (at.get(a.id) as number) - (at.get(b.id) as number));
    }
    return out;
  }

  function drawList(): void {
    if (!rows.length) {
      v.body.replaceChildren(emptyState("notes_empty"));
      v.detail.replaceChildren();
      return;
    }
    const items = shown();
    if (!items.length) {
      v.body.replaceChildren(emptyState("no_match"));
      return;
    }
    const l = list(items, r => h("span", {},
      h("span", { class: "row-title", dir: "auto" }, r.title),
      h("small", {}, h("span", { dir: "auto" }, projectLabel(r.project)), r.type ? ` · ${typeLabel(r.type)}` : null,
        r.waiting ? " · " : null, r.waiting ? h("span", { class: "tag attention" }, t("waiting")) : null)),
    { key: r => r.id, label: "notes", onOpen: r => { void openNote(r.id); } });
    v.body.replaceChildren(l);
    if (openId && !rows.some(r => r.id === openId) && !editing) openId = null; // gone (elsewhere): its card goes too
    if (!openId) {
      if (!editing) v.detail.replaceChildren(emptyState("pick_one"));
    } else {
      const row = [...l.querySelectorAll<HTMLElement>('[role="option"]')].find(x => x.dataset.id === openId);
      row?.classList.add("open");
      row?.setAttribute("aria-current", "true");
    }
  }

  async function openNote(id: string): Promise<void> {
    openId = id;
    editing = false;
    const mine = ++opens;
    v.detail.replaceChildren(emptyState("loading"));
    let n: NoteDetail;
    try {
      n = await api.read("note", { id });
    } catch (e) {
      if (alive && mine === opens) v.detail.replaceChildren(errorNode(e));
      return;
    }
    if (!alive || mine !== opens) return;
    drawNote(n);
  }

  /** After a change: the list again, then the open note again when it is still there. */
  async function reload(): Promise<void> {
    editing = false;
    last = ""; // after a change always draw again
    await load();
    if (openId && rows.some(r => r.id === openId)) await openNote(openId);
    else {
      openId = null;
      v.detail.replaceChildren(emptyState("pick_one"));
    }
  }

  function history(n: NoteDetail): HTMLElement | null {
    if (!n.history.length) return null;
    return h("section", { class: "card-section history" }, h("h3", {}, t("history_label")),
      h("ul", {}, ...n.history.map(x => h("li", {}, h("bdi", { dir: "ltr" }, x.date), " · ", h("bdi", { dir: "auto" }, x.what)))));
  }

  function drawNote(n: NoteDetail): void {
    editing = false;
    const blocked = typeof n.text !== "string" && hasCodeMarker(n.lines);
    const editB = h("button", {
      type: "button", class: "btn quiet edit", title: blocked ? t("edit_blocked_codes") : false,
      "on:click": () => { drawEditor(n); },
    }, t("edit"));
    editB.disabled = blocked;
    v.detail.replaceChildren(card({
      id: n.id, title: n.title, project: n.project, waiting: n.waiting, lines: n.lines, diff: n.diff,
      notes: [
        blocked ? h("p", { class: "note-line" }, t("edit_blocked_codes")) : null,
        n.why ? h("p", { class: "note-line why", dir: "auto" }, t("why_label"), ": ", whyLabel(n.why)) : null,
      ],
      actions: [
        editB,
        changeButton(t("delete"), { cls: "delete", onClick: () => { void remove(n); } }),
      ],
    }), ...[history(n)].filter((x): x is HTMLElement => x !== null));
  }

  function drawEditor(n: NoteDetail): void {
    editing = true;
    const ta = h("textarea", { class: "note-edit", rows: String(Math.min(24, Math.max(6, n.lines.length + 2))), dir: "auto", "aria-label": t("edit") });
    // a form value, never markup: keepsake's raw text, else (an older keepsake) the drawn lines, which hold no code
    ta.value = typeof n.text === "string" ? n.text : n.lines.join("\n");
    const preview = h("div", { class: "edit-preview" });
    const c = card({
      id: n.id, title: n.title, project: n.project, waiting: n.waiting, lines: [],
      actions: [
        changeButton(t("save"), { cls: "save", primary: true, role: "item", onClick: () => { void save(n, ta.value, preview); } }),
        h("button", { type: "button", class: "btn quiet cancel-edit", "on:click": () => { drawNote(n); } }, t("cancel")),
      ],
    });
    c.querySelector(".card-body")?.replaceWith(ta);
    v.detail.replaceChildren(c, preview);
    ta.focus();
  }

  async function save(n: NoteDetail, text: string, preview: HTMLElement): Promise<void> {
    await runChange(api, v, {
      onCard: n.id, cmd: "edit", args: { id: n.id, sha: n.sha, text }, reload,
      // keepsake's preview first, with every change button off (a double click cannot start a second save); its
      // drawn diff is shown. A rule edit is strong: Touch ID / Windows Hello is its confirmation, no card (R8; Rust
      // decides again on its own). A fact edit asks the card confirm.
      prepare: async () => {
        const p = await api.read("preview", { action: "edit", id: n.id, sha: n.sha, text });
        if (!alive) return null;
        preview.replaceChildren(card({ title: t("edit_preview"), lines: [], diff: p.diff ?? [] }));
        return { confirm: p.strong ? undefined : partsOf("confirm_edit", { title: n.title }) };
      },
      ok: t("save"),
      done: d => [t(d.changed ? "done_saved" : "done_unchanged")],
    });
  }

  async function remove(n: NoteDetail): Promise<void> {
    await runChange(api, v, {
      onCard: n.id, cmd: "delete", args: { id: n.id, sha: n.sha }, reload,
      confirm: partsOf("confirm_delete", { title: n.title }),
      ok: t("delete"),
      done: () => [t("done_deleted")],
    });
  }

  /** Esc: close the open note (never while its editor is open). */
  function escape(): boolean {
    if (editing || openId === null) return false;
    openId = null;
    opens++; // an answer still on its way is dropped
    v.detail.replaceChildren(emptyState("pick_one"));
    for (const r of v.body.querySelectorAll(".row.open")) { r.classList.remove("open"); r.removeAttribute("aria-current"); }
    return true;
  }

  void load();
  return handle(() => {
    alive = false;
    clearTimeout(timer);
    root.replaceChildren();
    root.classList.remove("view");
  }, { refresh: load, escape });
}
