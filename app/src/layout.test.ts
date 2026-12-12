// The shared view parts (views/common.ts) and the layout CSS: logical properties only, text only, one card confirm.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { setLang } from "./i18n";
import { card, confirmCard, emptyState, hasCodeMarker, list, partsOf, sidebar, withChangeLock } from "./views/common";

const here = (rel: string): string => fileURLToPath(new URL(rel, import.meta.url));
const read = (f: string): string => readFileSync(here(f), "utf8");

afterEach(() => { document.body.replaceChildren(); setLang("en"); });

test("css_uses_logical_properties_only", () => { // Review Focus 5
  for (const f of ["./theme.css", "./layout.css", "./card.css"])
    expect(read(f)).not.toMatch(/(margin|padding|border)-(left|right)\b|(^|[\s;{])(left|right)\s*:|text-align:\s*(left|right)|float:\s*(left|right)|inset-(left|right)|border-(top|bottom)-(left|right)-radius/m);
});

test("css_has_no_four_value_physical_shorthands", () => { // "a b c d" is top right bottom left: not mirrored
  for (const f of ["./theme.css", "./layout.css", "./card.css"])
    expect(read(f)).not.toMatch(/^\s*(margin|padding|border-radius|inset|border-width|border-color|border-style):[ \t]*\S+[ \t]+\S+[ \t]+\S+[ \t]+[^;\s]+;/m);
});

test("layout_grid_is_three_columns", () => {
  expect(read("./layout.css")).toContain("grid-template-columns: 200px minmax(260px, 340px) 1fr");
});

test("index_html_links_the_styles_no_inline_style", () => { // CSP style-src 'self': no <style>, no style=""
  const html = read("../index.html");
  for (const f of ["theme.css", "layout.css", "card.css"]) expect(html).toContain(`<link rel="stylesheet" href="/src/${f}" />`);
  expect(html).not.toMatch(/<style|style=/i);
  expect(read("./views/common.ts")).not.toMatch(/setAttribute\(\s*["']style|["']style["']\s*:/);
});

test("fonts_are_bundled_with_their_licence", () => {
  const css = read("./theme.css");
  for (const f of ["NotoNaskhArabic-Regular.woff2", "NotoSansArabic-Regular.woff2"]) {
    expect(css).toContain(`url("./fonts/${f}") format("woff2")`);
    expect(readFileSync(here(`./fonts/${f}`)).subarray(0, 4).toString("latin1")).toBe("wOF2");
  }
  expect(read("./fonts/OFL.txt")).toContain("SIL Open Font License, Version 1.1");
  expect(css).not.toMatch(/url\(["']?(https?:)?\/\//);
});

test("card_lines_are_text_with_dir_auto", () => {
  const c = card({ title: "x", lines: ["<i>a</i>", "مرحبا"], waiting: true });
  const ls = c.querySelectorAll(".line");
  expect(ls[0].textContent).toBe("<i>a</i>");
  expect(ls[0].children.length).toBe(0);
  expect(ls[1].getAttribute("dir")).toBe("auto");
  expect(c.querySelector(".stamp")).not.toBeNull();
});

test("no_stamp_when_not_waiting", () => {
  expect(card({ title: "x", lines: [], waiting: false }).querySelector(".stamp")).toBeNull();
});

test("card_shows_title_meta_diff_and_actions_as_text", () => {
  const b = document.createElement("button");
  const c = card({ title: "<b>t</b>", project: "p", kind: "changed", waiting: false, lines: [],
    diff: [{ op: "@", text: "@@ 1" }, { op: "-", text: "old" }, { op: "+", text: "<new>" }], actions: [b] });
  expect(c.querySelector(".card-title")?.textContent).toBe("<b>t</b>");
  expect(c.querySelector(".card-title")?.getAttribute("dir")).toBe("auto");
  expect(c.querySelector(".meta")?.textContent).toContain("p");
  const rows = c.querySelectorAll(".diff-row");
  expect([...rows].map(r => r.className)).toEqual(["diff-row at", "diff-row del", "diff-row add"]);
  expect(rows[2].querySelector(".diff-text")?.textContent).toBe("<new>");
  expect(c.querySelector(".actions")?.contains(b)).toBe(true);
});

test("stamp_text_follows_the_language", () => {
  setLang("ar");
  const s = card({ title: "x", lines: [], waiting: true }).querySelector(".stamp")?.textContent;
  setLang("en");
  expect(s).not.toBe(card({ title: "x", lines: [], waiting: true }).querySelector(".stamp")?.textContent);
});

test("sidebar_marks_active_and_hides_changed_until_b26", () => { // R10
  const s = sidebar("rules", { counts: { rules: 2, changed: 5, inbox: 0, notes: 9 }, changed: false });
  expect(s.querySelector('[data-section="changed"]')).toBeNull();
  const on = s.querySelector('[aria-current="page"]');
  expect(on?.getAttribute("data-section")).toBe("rules");
  expect(on?.querySelector(".count")?.textContent).toBe("2");
  expect(on?.querySelector(".count")?.classList.contains("attention")).toBe(true);
  const s2 = sidebar("inbox", { counts: { rules: 0, changed: 5, inbox: 1, notes: 9 }, changed: true });
  expect(s2.querySelector('[data-section="changed"] .count')?.textContent).toBe("5");
  expect(s2.querySelector('[data-section="rules"] .count')).toBeNull(); // nothing waiting: no badge
});

test("sidebar_calls_on_go", () => {
  const went: string[] = [];
  const s = sidebar("rules", { changed: true, onGo: x => { went.push(x); } });
  (s.querySelector('[data-section="notes"]') as HTMLButtonElement).click();
  expect(went).toEqual(["notes"]);
});

type It = { id: string; title: string };
const items: It[] = [{ id: "a", title: "A" }, { id: "b", title: "B" }, { id: "c", title: "C" }];

test("list_opens_and_selects_up_to_max", () => {
  const opened: string[] = [];
  let picked: string[] = [];
  const l = list(items, i => document.createTextNode(i.title), {
    multi: true, max: 2, key: i => i.id, label: "rules", onOpen: i => { opened.push(i.id); }, onSelect: ids => { picked = ids; },
  });
  document.body.append(l);
  const box = l.querySelector('[role="listbox"]')!;
  expect(box.getAttribute("aria-multiselectable")).toBe("true");
  expect(box.getAttribute("aria-label")).toBe("Rules");
  const rows = l.querySelectorAll<HTMLElement>('[role="option"]');
  rows[1].click();
  expect(opened).toEqual(["b"]);
  const space = (el: HTMLElement) => el.dispatchEvent(new KeyboardEvent("keydown", { key: " ", bubbles: true }));
  space(rows[0]); space(rows[1]); space(rows[2]);
  expect(picked).toEqual(["a", "b"]); // the third is refused: max 2
  expect(rows[2].getAttribute("aria-selected")).toBe("false");
  expect(l.querySelector(".list-note")?.textContent).toContain("2");
  space(rows[0]);
  expect(picked).toEqual(["b"]);
  expect(l.querySelector(".list-note")?.textContent).toBe("1 picked");
});

test("list_arrow_keys_move_focus", () => {
  const l = list(items, i => document.createTextNode(i.title), { key: i => i.id });
  document.body.append(l);
  const rows = l.querySelectorAll<HTMLElement>('[role="option"]');
  rows[0].focus();
  rows[0].dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  expect(document.activeElement).toBe(rows[1]);
  expect(rows[1].tabIndex).toBe(0);
  expect(rows[0].tabIndex).toBe(-1);
});

test("list_rows_hold_rendered_nodes_not_markup", () => {
  const l = list([{ id: "x", title: "<img src=x onerror=alert(1)>" }], i => document.createTextNode(i.title), { key: i => i.id });
  expect(l.querySelector("img")).toBeNull();
  expect(l.textContent).toContain("<img");
});

test("empty_state_is_translated_text", () => {
  const e = emptyState("rules_empty");
  expect(e.textContent).toBe("No rules are waiting for you.");
  expect(e.classList.contains("empty")).toBe(true);
});

const key = (el: Element, k: string, shift = false) =>
  el.dispatchEvent(new KeyboardEvent("keydown", { key: k, shiftKey: shift, bubbles: true, cancelable: true }));

test("confirm_card_resolves_false_on_escape", async () => { // R13
  const trigger = document.createElement("button");
  document.body.append(trigger);
  trigger.focus();
  const p = confirmCard({ text: "Reject 2 rules?", ok: "Reject", cancel: "Keep them" });
  const d = document.querySelector('[role="alertdialog"]')!;
  expect(d.getAttribute("aria-modal")).toBe("true");
  expect(d.textContent).toContain("Reject 2 rules?");
  key(d, "Escape");
  await expect(p).resolves.toBe(false);
  expect(document.querySelector('[role="alertdialog"]')).toBeNull();
  expect(document.activeElement).toBe(trigger); // focus returns to the trigger
});

test("confirm_card_resolves_true_only_on_ok", async () => {
  const p = confirmCard({ text: "Undo?" });
  const okBtn = document.querySelector<HTMLButtonElement>('[role="alertdialog"] .ok')!;
  expect(okBtn.textContent).toBe("Yes, do it");
  okBtn.click();
  await expect(p).resolves.toBe(true);
  const q = confirmCard({ text: "Undo?" });
  document.querySelector<HTMLElement>(".backdrop")!.click();
  await expect(q).resolves.toBe(false);
  const r = confirmCard({ text: "Undo?" });
  document.querySelector<HTMLButtonElement>('[role="alertdialog"] .cancel')!.click();
  await expect(r).resolves.toBe(false);
});

test("confirm_card_traps_focus", async () => {
  const p = confirmCard({ text: "Delete?", ok: "Delete", cancel: "Cancel" });
  const d = document.querySelector('[role="alertdialog"]')!;
  const cancel = d.querySelector<HTMLButtonElement>(".cancel")!;
  const ok = d.querySelector<HTMLButtonElement>(".ok")!;
  expect(document.activeElement).toBe(cancel); // the safe choice first
  key(d, "Tab", true);
  expect(document.activeElement).toBe(ok);
  key(d, "Tab");
  expect(document.activeElement).toBe(cancel);
  ok.focus();
  key(d, "Tab");
  expect(document.activeElement).toBe(cancel);
  key(d, "Escape");
  await p;
});

test("confirm_card_text_is_text", async () => {
  const p = confirmCard({ text: "<img src=x onerror=alert(1)>" });
  expect(document.querySelector('[role="alertdialog"] img')).toBeNull();
  key(document.querySelector('[role="alertdialog"]')!, "Escape");
  await p;
});

test("change_lock_disables_change_buttons_and_reloads_after_any_error", async () => {
  const a = document.createElement("button"); a.dataset.change = "";
  const b = document.createElement("button"); b.dataset.change = ""; b.dataset.blocked = ""; b.disabled = true; // blocked: stays disabled
  const other = document.createElement("button");
  document.body.append(a, b, other);
  let release!: () => void;
  let reloads = 0;
  const run = withChangeLock(() => new Promise<string>(r => { release = () => r("ok"); }), () => { reloads++; });
  expect(a.disabled).toBe(true);
  expect(other.disabled).toBe(false);
  expect(document.body.getAttribute("aria-busy")).toBe("true");
  // a second change while the first is in flight is refused, not queued
  await expect(withChangeLock(async () => "second", () => {})).resolves.toEqual({ busy: true });
  const late = document.createElement("button"); late.dataset.change = ""; late.disabled = true; // drawn mid-change
  document.body.append(late);
  release();
  await expect(run).resolves.toEqual({ value: "ok" });
  expect(a.disabled).toBe(false);
  expect(b.disabled).toBe(true);
  expect(late.disabled).toBe(false); // every change button comes back, not only the ones disabled at the start
  expect(document.body.hasAttribute("aria-busy")).toBe(false);
  expect(reloads).toBe(0);
  const err = new Error("2 of 3 done");
  await expect(withChangeLock(async () => { throw err; }, () => { reloads++; })).resolves.toEqual({ error: err });
  expect(reloads).toBe(1);
  expect(a.disabled).toBe(false);
});

test("code_marker_blocks_edit", () => { // R11
  expect(hasCodeMarker(["plain", "x <U+200F> y"])).toBe(true);
  expect(hasCodeMarker(["<U+1F600>"])).toBe(true);
  expect(hasCodeMarker(["plain", "<U+12>", "U+200F"])).toBe(false);
});

test("open_row_is_aria_current", () => {
  const l = list(items, i => document.createTextNode(i.title), { key: i => i.id, multi: true });
  document.body.append(l);
  const rows = l.querySelectorAll<HTMLElement>('[role="option"]');
  rows[1].click();
  expect(rows[1].getAttribute("aria-current")).toBe("true");
  rows[2].click();
  expect(rows[1].hasAttribute("aria-current")).toBe(false);
  expect(rows[2].getAttribute("aria-current")).toBe("true");
  expect(l.querySelector("[aria-live]")).toBeNull(); // only the small note is a status, not the whole list
  expect(l.querySelector(".list-note")?.getAttribute("role")).toBe("status");
});

test("list_box_is_a_real_checkbox_and_pickable_blocks", () => {
  let picked: string[] = [];
  const l = list(items, i => document.createTextNode(i.title), {
    key: i => i.id, multi: true, pickable: (id, p) => id !== "c" || p.size === 0, why: p => (p.size ? "c goes alone" : null),
    onSelect: ids => { picked = ids; },
  });
  document.body.append(l);
  const box = (id: string) => l.querySelector<HTMLInputElement>(`[data-id="${id}"] input[type="checkbox"]`)!;
  box("a").click();
  expect(picked).toEqual(["a"]);
  expect(box("a").checked).toBe(true);
  expect(box("c").disabled).toBe(true);
  expect(l.querySelector(".list-note")?.textContent).toBe("1 picked · c goes alone");
  box("c").click(); // refused while blocked
  expect(picked).toEqual(["a"]);
});

test("confirm_card_isolates_the_title_part", async () => {
  const p = confirmCard({ text: partsOf("confirm_delete", { title: "<b>مرحبا</b>" }) });
  const d = document.querySelector('[role="alertdialog"]')!;
  const bdi = d.querySelector("bdi")!;
  expect(bdi.textContent).toBe("<b>مرحبا</b>");
  expect(bdi.getAttribute("dir")).toBe("auto");
  expect(d.querySelector("b")).toBeNull();
  expect(d.textContent).toContain("in the trash?");
  key(d, "Escape");
  await p;
});

test("parts_without_a_title_are_one_text", () => {
  expect(partsOf("confirm_reject_many", { n: 3 })).toEqual(["Put 3 rules in the trash? You can get them back from keepsake's trash for 30 days."]);
});

test("nested_confirm_cards_keep_the_window_inert_until_the_last_closes", async () => {
  const app = document.createElement("div"); app.id = "app";
  document.body.append(app);
  const first = confirmCard({ text: "one" });
  const second = confirmCard({ text: "two" });
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await expect(second).resolves.toBe(false); // only the newest answers the key
  expect(document.querySelectorAll('[role="alertdialog"]').length).toBe(1);
  expect(app.hasAttribute("inert")).toBe(true);
  document.querySelector<HTMLButtonElement>('[role="alertdialog"] .cancel')!.click();
  await expect(first).resolves.toBe(false);
  expect(app.hasAttribute("inert")).toBe(false);
});

test("tab_from_outside_the_card_goes_to_cancel", async () => {
  const p = confirmCard({ text: "Delete?" });
  (document.activeElement as HTMLElement).blur(); // focus somewhere outside the card (the body)
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
  expect(document.activeElement?.classList.contains("cancel")).toBe(true);
  key(document.querySelector('[role="alertdialog"]')!, "Escape");
  await p;
});

test("stamp_is_lowercase_and_list_header_not_all_caps", () => { // owner-approved mockup A
  const css = read("./card.css") + read("./layout.css");
  expect(css).not.toMatch(/text-transform:\s*uppercase/);
  const stamp = read("./card.css").match(/\.stamp \{[^}]*\}/)![0];
  expect(stamp).not.toMatch(/letter-spacing/);
});
