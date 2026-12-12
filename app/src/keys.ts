// The window's keyboard and the counts event, apart from main.ts so they can be tested. A count change never remounts
// a view: it asks the open view to refresh, which keeps the person's picks, the open card, typed text and the status.
import type { ReadData } from "./contract";
import { changing, primaryButton } from "./views/common";
import type { Section, Unmount } from "./views/common";

export type Nav = {
  /** The sections the drawer shows now, in order (Cmd/Ctrl+1..5). */
  sections: () => Section[];
  current: () => Section;
  show: (s: Section) => void;
  view: () => Unmount | null;
};

const typing = (el: Element | null) =>
  el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement;

/** Cmd/Ctrl+1..5 sections, Cmd/Ctrl+F search, Cmd/Ctrl+Enter the primary change (still gated), Esc closes the open
 *  card of a list view (never while typing or while an editor is open; Settings has no card to close). */
export function handleKey(e: KeyboardEvent, nav: Nav): void {
  if (document.querySelector('[role="alertdialog"]')) return; // the confirm card owns the keys
  const mod = e.metaKey || e.ctrlKey;
  if (mod && /^[1-5]$/.test(e.key)) {
    const s = nav.sections()[Number(e.key) - 1];
    if (s) { e.preventDefault(); nav.show(s); }
  } else if (mod && e.key.toLowerCase() === "f") {
    e.preventDefault();
    if (nav.current() !== "notes") nav.show("notes");
    document.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
  } else if (mod && e.key === "Enter") {
    const b = primaryButton(document);
    if (b) { e.preventDefault(); b.click(); }
  } else if (e.key === "Escape" && !mod) {
    if (typing(document.activeElement)) return;
    if (nav.view()?.escape?.()) e.preventDefault();
  }
}

const LISTS: readonly Section[] = ["rules", "changed", "inbox", "notes"];

/** A new `counts` from Rust: when the open list's count moved, the view refreshes in place. Nothing while one of our
 *  changes runs: its own reload shows the new state. */
export function onCounts(before: ReadData["counts"] | undefined, now: ReadData["counts"], nav: Nav): void {
  const s = nav.current();
  if (!LISTS.includes(s) || !before || changing()) return;
  const key = s as "rules" | "changed" | "inbox" | "notes";
  if (before[key] === now[key]) return;
  void nav.view()?.refresh?.();
}
