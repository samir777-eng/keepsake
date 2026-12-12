// Inbox: memory suggestions keepsake captured. Keep is strong (Touch ID / Windows Hello / password, keepsake's reason
// names the claims; no card confirm) and may carry the person's own wording of a claim; Drop is in-app level (the
// card confirm first). The editor starts from keepsake's raw claim (`claim_text`, R11); a claim drawn with a <U+…>
// code and no raw text (an older keepsake) cannot be edited. Rust sends keepsake's preview digest with Keep; a
// suggestion that changed since is refused (note_changed): the list is read again and the window says so.
import type { InboxItem, ReadData } from "../contract";
import { h } from "../dom";
import { t } from "../i18n";
import type { I18nKey } from "../i18n";
import { card, changeButton, emptyState, handle, hasCodeMarker, list, partsOf, projectLabel, runChange, typeLabel, viewShell } from "./common";
import type { Api, Unmount, ViewCtx } from "./common";

/** keepsake's mark for a suggestion whose project it does not know (mcapture.UNKNOWN). */
const UNKNOWN_SCOPE = "?";

export function mount(root: HTMLElement, api: Api, _ctx: ViewCtx = {}): Unmount {
  const v = viewShell(root, "inbox");
  let alive = true;
  let items: InboxItem[] = [];
  let max = 10;
  let picked: string[] = [];
  let openId: string | null = null;
  let shown = ""; // the open item as its card was drawn (JSON); the card is drawn again only when it changed
  let last = ""; // the last list answer (JSON); the same answer draws nothing again
  let loaded = false;
  let reads = 0; // the newest list read; an older answer arriving late is dropped
  /** The person's own wording, by candidate id; only ids whose wording differs from keepsake's claim. */
  const edits = new Map<string, string>();
  /** The suggestion whose wording editor is open; a refresh draws it open again with the typed text. */
  let editingId: string | null = null;

  const byId = (id: string) => items.find(i => i.id === id);

  async function load(): Promise<void> {
    let data: ReadData["inbox"];
    const mine = ++reads;
    try {
      data = await api.read("inbox");
    } catch (e) {
      if (!alive || mine !== reads) return;
      v.fail(e);
      last = shown = ""; // the error replaced the list and the card: the next answer draws them again
      return;
    }
    if (!alive || mine !== reads) return;
    const answer = JSON.stringify(data);
    if (loaded && answer === last) return; // nothing new: the screen stays as it is
    last = answer;
    // What the person saw: a picked or open item whose claim changed is never sent with what they did not see.
    const claimOf = (x: InboxItem) => JSON.stringify([x.claim, x.claim_text ?? null]);
    const seen = new Map(items.map(x => [x.id, claimOf(x)]));
    items = data.items;
    let moved = false;
    let openMoved = false;
    for (const x of items) {
      const before = seen.get(x.id);
      if (before === undefined || before === claimOf(x)) continue;
      const id = x.id;
      if (picked.includes(id)) { picked = picked.filter(p => p !== id); moved = true; }
      if (edits.delete(id)) moved = true; // wording typed against the old claim is not kept
      if (editingId === id) { editingId = null; moved = true; }
      if (openId === id) openMoved = true;
    }
    max = data.max;
    picked = picked.filter(id => byId(id));
    for (const id of [...edits.keys()]) if (!byId(id)) edits.delete(id);
    if (editingId !== null && !byId(editingId)) editingId = null;
    drawList();
    loaded = true;
    if (openMoved && openId !== null) v.sayOnCard(t("err_suggestion_changed"), openId); // a suggestion, said on its card
    else if (moved) v.say(t("err_suggestion_changed"));
  }

  function drawList(): void {
    if (!items.length) {
      v.body.replaceChildren(emptyState("inbox_empty"));
      openId = null;
      shown = "";
      v.tools.replaceChildren();
      v.detail.replaceChildren();
      return;
    }
    // the open card stays; one that went away gives way to the first; none on the first draw opens the first
    const current = openId === null ? undefined : byId(openId);
    const target = current ?? (openId !== null || !loaded ? items[0] : undefined);
    const l = list(items, i => h("span", {},
      h("span", { class: "row-title", dir: "auto" }, edits.get(i.id) ?? i.claim),
      h("small", {}, i.scope === UNKNOWN_SCOPE ? t("scope_unknown_short") : h("span", { dir: "auto" }, projectLabel(i.scope)),
        i.type ? ` · ${typeLabel(i.type)}` : null)),
    {
      key: i => i.id, multi: true, max, label: "inbox",
      picked, openId: target?.id ?? null,
      onOpen: openItem,
      onSelect: ids => { picked = ids; drawTools(); },
    });
    v.body.replaceChildren(l);
    drawTools();
    if (target && JSON.stringify(target) !== shown) openItem(target);
  }

  function drawTools(): void {
    const n = picked.length;
    v.tools.replaceChildren(
      changeButton(t("keep_selected", { n }), {
        cls: "keep-selected", primary: true, blocked: n === 0, role: n ? "selection" : undefined,
        onClick: () => { void keep(picked); },
      }),
      changeButton(t("drop_selected", { n }), { cls: "drop-selected", blocked: n === 0, onClick: () => { void drop(picked); } }));
  }

  const section = (label: I18nKey, lines: string[]) => (lines.length
    ? h("section", { class: "card-section" }, h("h3", {}, t(label)), ...lines.map(l => h("div", { class: "line", dir: "auto" }, l)))
    : null);

  function openItem(i: InboxItem): void {
    if (openId !== i.id) editingId = null; // another card: its editor closes (typed wording stays in `edits`)
    openId = i.id;
    shown = JSON.stringify(i);
    const raw = typeof i.claim_text === "string" ? i.claim_text : null;
    const base = raw ?? i.claim; // what the editor starts from; an edit is any text that differs from it
    const blocked = raw === null && hasCodeMarker([i.claim]);
    const title = h("h2", { class: "card-title", dir: "auto" }, edits.get(i.id) ?? i.claim);
    const startEditing = (focus: boolean) => {
      editingId = i.id;
      const ta = h("textarea", { class: "claim-edit", rows: "3", dir: "auto", "aria-label": t("claim_label") });
      ta.value = edits.get(i.id) ?? base; // a form value, never markup
      ta.addEventListener("input", () => {
        if (ta.value === base) edits.delete(i.id);
        else edits.set(i.id, ta.value);
      });
      title.replaceWith(ta);
      editB.disabled = true;
      if (focus) ta.focus();
    };
    const editB = h("button", {
      type: "button", class: "btn quiet edit-claim", title: blocked ? t("edit_blocked_codes") : false,
      "on:click": () => { startEditing(true); },
    }, t("edit_claim"));
    editB.disabled = blocked;
    const c = card({
      id: i.id, title: "", project: i.scope === UNKNOWN_SCOPE ? undefined : i.scope, lines: [],
      notes: [
        h("p", { class: "meta" }, t("claim_label"), i.age_days !== null ? ` · ${t("age_days", { n: i.age_days })}` : ""),
        i.scope === UNKNOWN_SCOPE ? h("p", { class: "note-line" }, t("scope_unknown_hint")) : null,
        blocked ? h("p", { class: "note-line" }, t("edit_blocked_codes")) : null,
        i.problem ? h("p", { class: "note-line", dir: "auto" }, i.problem) : null,
        i.target ? h("p", { class: "note-line" }, t("target_label"), ": ", h("bdi", { dir: "auto" }, i.target.title)) : null,
        section("quote_label", i.quote),
        section("paragraph_label", i.paragraph),
      ],
      actions: [
        changeButton(t("keep"), { cls: "keep", primary: true, role: "item", onClick: () => { void keep([i.id], i.id); } }),
        changeButton(t("drop"), { cls: "drop", onClick: () => { void drop([i.id], i.id); } }),
        editB,
      ],
    });
    c.querySelector(".card-title")?.replaceWith(title); // the claim, as text, with its own edit slot
    v.detail.replaceChildren(c);
    if (editingId === i.id && !blocked) startEditing(false); // drawn again by a refresh: the editor stays open
  }

  const chosen = (ids: string[]) => items.filter(i => ids.includes(i.id)).map(i => i.id);

  async function keep(ids: string[], onCard?: string): Promise<void> {
    const sel = chosen(ids);
    if (!sel.length) return;
    const mine = Object.fromEntries(sel.filter(id => edits.has(id)).map(id => [id, edits.get(id) as string]));
    await runChange(api, v, {
      onCard, cmd: "inbox-keep", args: Object.keys(mine).length ? { ids: sel, edits: mine } : { ids: sel }, reload: load,
      explain: { note_changed: "err_suggestion_changed" },
      done: d => [t("done_kept", { n: d.saved.length })],
    });
  }

  async function drop(ids: string[], onCard?: string): Promise<void> {
    const sel = chosen(ids);
    if (!sel.length) return;
    const one = byId(sel[0]);
    await runChange(api, v, {
      onCard, cmd: "inbox-drop", args: { ids: sel }, reload: load,
      confirm: sel.length === 1 && one ? partsOf("confirm_drop_one", { title: edits.get(one.id) ?? one.claim }) : partsOf("confirm_drop_many", { n: sel.length }),
      ok: t("drop"),
      done: d => [t("done_dropped", { n: d.rejected.length })],
    });
  }

  /** Esc: close the open card (the list keeps its picks). */
  function escape(): boolean {
    if (editingId !== null) return false; // never while the wording editor is open
    if (openId === null) return false;
    openId = null;
    shown = "";
    v.detail.replaceChildren(emptyState("pick_one"));
    for (const r of v.body.querySelectorAll(".row.open")) { r.classList.remove("open"); r.removeAttribute("aria-current"); }
    return true;
  }

  void load();
  return handle(() => {
    alive = false;
    root.replaceChildren();
    root.classList.remove("view");
  }, { refresh: load, escape });
}
