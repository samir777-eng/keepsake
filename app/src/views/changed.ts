// Changed (Plan 1 B26, shown only when version.b26 is true, ruling R10): the facts keepsake saved or changed in the
// last 7 days without asking. Undo is in-app level: the card confirm first, then `act("undo")` with the change id
// and the sha keepsake listed. An undo keepsake says cannot run (`undoable: false`) is drawn disabled with its reason.
import type { ChangeItem, ReadData } from "../contract";
import { h } from "../dom";
import { t } from "../i18n";
import type { I18nKey } from "../i18n";
import { card, changeButton, emptyState, handle, list, partsOf, projectLabel, runChange, viewShell } from "./common";
import type { Api, Unmount, ViewCtx } from "./common";

export function mount(root: HTMLElement, api: Api, _ctx: ViewCtx = {}): Unmount {
  const v = viewShell(root, "changed");
  let alive = true;
  let items: ChangeItem[] = [];
  let picked: string[] = [];
  let openId: string | null = null;
  let shown = ""; // the open item as its card was drawn (JSON); the card is drawn again only when it changed
  let last = ""; // the last list answer (JSON); the same answer draws nothing again
  let loaded = false;
  let reads = 0; // the newest list read; an older answer arriving late is dropped

  const byId = (id: string) => items.find(c => c.change === id);
  const whyNot = (c: ChangeItem) => (c.why_not ? t(`why_not_${c.why_not}` as I18nKey) : "");

  async function load(): Promise<void> {
    let data: ReadData["changed"];
    const mine = ++reads;
    try {
      data = await api.read("changed");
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
    // What the person saw: a picked or open item whose sha changed is never sent with what they did not see.
    const seen = new Map(items.map(x => [x.change, x.sha]));
    items = data.items;
    let moved = false;
    let openMoved = false;
    for (const x of items) {
      const before = seen.get(x.change);
      if (before === undefined || before === x.sha) continue;
      const id = x.change;
      if (picked.includes(id)) { picked = picked.filter(p => p !== id); moved = true; }
      if (openId === id) openMoved = true;
    }
    picked = picked.filter(id => byId(id));
    drawList();
    loaded = true;
    if (openMoved && openId !== null) v.sayOnCard(t("err_note_changed"), openId);
    else if (moved) v.say(t("err_note_changed"));
  }

  function drawList(): void {
    if (!items.length) {
      v.body.replaceChildren(emptyState("changed_empty"));
      openId = null;
      shown = "";
      v.tools.replaceChildren();
      v.detail.replaceChildren();
      return;
    }
    // the open card stays; one that went away gives way to the first; none on the first draw opens the first
    const current = openId === null ? undefined : byId(openId);
    const target = current ?? (openId !== null || !loaded ? items[0] : undefined);
    const l = list(items, c => h("span", {},
      h("span", { class: "row-title", dir: "auto" }, c.title),
      h("small", {}, h("span", { dir: "auto" }, projectLabel(c.project)), " · ", h("bdi", { dir: "ltr" }, c.date))),
    {
      key: c => c.change, multi: true, label: "changed",
      picked, openId: target?.change ?? null,
      pickable: id => byId(id)?.undoable === true,
      onOpen: openChange,
      onSelect: ids => { picked = ids; drawTools(); },
    });
    v.body.replaceChildren(l);
    drawTools();
    if (target && JSON.stringify(target) !== shown) openChange(target);
  }

  function drawTools(): void {
    const n = picked.length;
    v.tools.replaceChildren(changeButton(t("undo_selected", { n }), {
      cls: "undo-selected", primary: true, blocked: n === 0, role: n ? "selection" : undefined,
      onClick: () => { void undo(picked); },
    }));
  }

  function openChange(c: ChangeItem): void {
    openId = c.change;
    shown = JSON.stringify(c);
    v.detail.replaceChildren(card({
      id: c.change, title: c.title, project: c.project, kind: c.kind, lines: c.lines, diff: c.diff,
      notes: [c.undoable ? null : h("p", { class: "note-line why-not" }, whyNot(c))],
      actions: [changeButton(t("undo"), {
        cls: "undo", primary: true, role: "item", blocked: !c.undoable, reason: whyNot(c),
        onClick: () => { void undo([c.change], c.change); },
      })],
    }));
  }

  async function undo(ids: string[], onCard?: string): Promise<void> {
    const sel = items.filter(c => ids.includes(c.change) && c.undoable);
    if (!sel.length) return;
    await runChange(api, v, {
      onCard, cmd: "undo", args: { items: sel.map(c => ({ change: c.change, sha: c.sha })) }, reload: load,
      confirm: sel.length === 1 ? partsOf("confirm_undo_one", { title: sel[0].title }) : partsOf("confirm_undo_many", { n: sel.length }),
      ok: t("undo"),
      done: () => [t("done_undone", { n: sel.length })],
    });
  }

  /** Esc: close the open card (the list keeps its picks). */
  function escape(): boolean {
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
