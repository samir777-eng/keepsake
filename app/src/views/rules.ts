// Rules: the notes that wait for the person's approval. Approve is strong (Rust shows Touch ID / Windows Hello /
// password with keepsake's own reason; no card confirm); Put in trash is in-app level (the card confirm first).
// Every change sends the `sha` from the list keepsake gave, never a re-read one, so a note changed meanwhile is
// refused by keepsake (note_changed) instead of approved unseen.
import type { ReadData, RuleItem } from "../contract";
import { h } from "../dom";
import { t } from "../i18n";
import type { I18nKey } from "../i18n";
import { card, changeButton, emptyState, handle, list, partsOf, projectLabel, runChange, viewShell, whyLabel } from "./common";
import type { Api, Unmount, ViewCtx } from "./common";

export function mount(root: HTMLElement, api: Api, _ctx: ViewCtx = {}): Unmount {
  const v = viewShell(root, "rules");
  let alive = true;
  let items: RuleItem[] = [];
  let max = 10;
  let picked: string[] = [];
  let openId: string | null = null;
  let shown = ""; // the open item as its card was drawn (JSON); the card is drawn again only when it changed
  let last = ""; // the last list answer (JSON); the same answer draws nothing again
  let loaded = false;
  let reads = 0; // the newest list read; an older answer arriving late is dropped

  const byId = (id: string) => items.find(r => r.id === id);
  const alone = (id: string) => byId(id)?.alone != null;
  const aloneWhy = (r: RuleItem) => t(`alone_${r.alone}` as I18nKey);

  async function load(): Promise<void> {
    let data: ReadData["rules"];
    const mine = ++reads;
    try {
      data = await api.read("rules");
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
    const seen = new Map(items.map(x => [x.id, x.sha]));
    items = data.items;
    let moved = false;
    let openMoved = false;
    for (const x of items) {
      const before = seen.get(x.id);
      if (before === undefined || before === x.sha) continue;
      const id = x.id;
      if (picked.includes(id)) { picked = picked.filter(p => p !== id); moved = true; }
      if (openId === id) openMoved = true;
    }
    max = data.max;
    picked = picked.filter(id => byId(id));
    drawList();
    loaded = true;
    if (openMoved && openId !== null) v.sayOnCard(t("err_note_changed"), openId); // on the card it is about, redrawn with the new text
    else if (moved) v.say(t("err_note_changed"));
  }

  function drawList(): void {
    if (!items.length) {
      v.body.replaceChildren(emptyState("rules_empty"));
      openId = null;
      shown = "";
      v.tools.replaceChildren();
      v.detail.replaceChildren();
      return;
    }
    // the open card stays; one that went away gives way to the first; none on the first draw opens the first
    const current = openId === null ? undefined : byId(openId);
    const target = current ?? (openId !== null || !loaded ? items[0] : undefined);
    const l = list(items, r => h("span", {},
      h("span", { class: "row-title", dir: "auto" }, r.title),
      h("small", {}, h("span", { dir: "auto" }, projectLabel(r.project)), " · ", t(r.kind === "new" ? "kind_new" : "kind_changed"),
        r.alone ? " · " : null, r.alone ? h("span", { class: "tag" }, t("alone_tag")) : null)),
    {
      key: r => r.id, multi: true, max, label: "rules",
      picked, openId: target?.id ?? null,
      // keepsake's rule: a rule marked `alone` is approved only by itself; the others group up to `max`.
      pickable: (id, p) => p.size === 0 || (!alone(id) && ![...p].some(alone)),
      why: p => {
        const a = [...p].map(byId).find(r => r?.alone);
        if (a) return t("alone_picked", { why: aloneWhy(a) });
        return p.size && items.some(r => r.alone) ? t("alone_blocked") : null;
      },
      onOpen: openRule,
      onSelect: ids => { picked = ids; drawTools(); },
    });
    v.body.replaceChildren(l);
    drawTools();
    if (target && JSON.stringify(target) !== shown) openRule(target);
  }

  function drawTools(): void {
    const n = picked.length;
    v.tools.replaceChildren(
      changeButton(t("approve_selected", { n }), {
        cls: "approve-selected", primary: true, blocked: n === 0, role: n ? "selection" : undefined,
        onClick: () => { void approve(picked); },
      }),
      changeButton(t("reject_selected", { n }), { cls: "reject-selected", blocked: n === 0, onClick: () => { void reject(picked); } }));
  }

  function openRule(r: RuleItem): void {
    openId = r.id;
    shown = JSON.stringify(r);
    v.detail.replaceChildren(card({
      id: r.id, title: r.title, project: r.project, kind: r.kind, waiting: true, lines: r.lines, diff: r.diff,
      notes: [
        r.alone ? h("p", { class: "note-line" }, t("alone_picked", { why: aloneWhy(r) })) : null,
        r.why ? h("p", { class: "note-line why", dir: "auto" }, t("why_label"), ": ", whyLabel(r.why)) : null,
      ],
      actions: [
        changeButton(t("approve"), { cls: "approve", primary: true, role: "item", onClick: () => { void approve([r.id], r.id); } }),
        changeButton(t("reject"), { cls: "reject", onClick: () => { void reject([r.id], r.id); } }),
      ],
    }));
  }

  /** The chosen rules in list order, each with the sha keepsake listed. */
  const chosen = (ids: string[]) => items.filter(r => ids.includes(r.id));

  async function approve(ids: string[], onCard?: string): Promise<void> {
    const sel = chosen(ids);
    if (!sel.length) return;
    await runChange(api, v, {
      onCard, cmd: "approve", args: { items: sel.map(r => ({ id: r.id, sha: r.sha })) }, reload: load,
      done: d => [t("done_approved", { n: d.approved.length })],
    });
  }

  async function reject(ids: string[], onCard?: string): Promise<void> {
    const sel = chosen(ids);
    if (!sel.length) return;
    await runChange(api, v, {
      onCard, cmd: "reject", args: { items: sel.map(r => ({ id: r.id, sha: r.sha })) }, reload: load,
      confirm: sel.length === 1 ? partsOf("confirm_reject_one", { title: sel[0].title }) : partsOf("confirm_reject_many", { n: sel.length }),
      ok: t("reject"),
      done: d => [t("done_trashed", { n: d.trashed.length })],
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
