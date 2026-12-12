// The five views against a fake Api (no Rust, no keepsake): what each sends to `read` / `act`, what it shows, and
// that in-app-level changes ask the card confirm first while strong ones go straight to Rust's gate.
import { readFileSync } from "node:fs";
import { fileURLToPath, URL as NodeURL } from "node:url";
import { APP_SAYS, KEEPSAKE_CODES, KeepsakeError } from "../api";
import type { ErrorCode } from "../contract";
import en from "../i18n/en.json";
import ar from "../i18n/ar.json";
import { setLang } from "../i18n";
import type { Lang } from "../i18n";
import type { Api } from "./common";
import { PARTLY, PARTLY_VERBS, primaryButton, visibleCounts, WHY_KEYS } from "./common";
import type { Section, Unmount } from "./common";
import { handleKey, onCounts } from "../keys";
import type { Nav } from "../keys";
import { mount as mountRules } from "./rules";
import { mount as mountChanged } from "./changed";
import { mount as mountInbox } from "./inbox";
import { mount as mountNotes } from "./notes";
import { mount as mountSettings } from "./settings";

const fixture = (name: string): unknown =>
  JSON.parse(readFileSync(fileURLToPath(new NodeURL(`../../tests/fixtures/${name}.json`, import.meta.url)), "utf8"));

type Call = [string, unknown];
type Fake = Api & { reads: Call[]; acts: Call[]; calls: string[] };
type Answer = unknown | Error | ((args: unknown) => unknown);

/** A fake Api: reads answer `data[cmd]` (else the fixture), acts answer `acts[cmd]` (else {done: fixture}). An Error
 *  is thrown; a function is called with the args (it may return a promise). Every call is recorded. */
function fakeApi(o: { data?: Record<string, Answer>; acts?: Record<string, Answer> } = {}): Fake {
  const reads: Call[] = [];
  const acts: Call[] = [];
  const calls: string[] = [];
  const answer = async (a: Answer, args: unknown) => {
    if (a instanceof Error) throw a;
    if (typeof a === "function") return (a as (x: unknown) => unknown)(args);
    return structuredClone(a);
  };
  const api = {
    reads, acts, calls,
    read: async (cmd: string, args?: unknown) => {
      reads.push([cmd, args ?? {}]);
      return answer(o.data && cmd in o.data ? o.data[cmd] : fixture(cmd), args);
    },
    act: async (cmd: string, args: unknown) => {
      acts.push([cmd, args]);
      return answer(o.acts && cmd in o.acts ? o.acts[cmd] : { done: fixture(cmd) }, args);
    },
    whereIs: async () => { calls.push("whereIs"); return { looked: ["/x/mind.py"], code: "not_found_keepsake", message: "m" }; },
    lookAgain: async () => { calls.push("lookAgain"); return { python: "/usr/bin/python3", mind: "/k/mind.py", version: "1.2.3" }; },
    startAtLogin: async () => { calls.push("startAtLogin"); return true; },
    setStartAtLogin: async (on: boolean) => { calls.push(`setStartAtLogin:${on}`); return on; },
  };
  return api as unknown as Fake;
}

/** mapp.py's message when a process above `mind app` is Claude Code (pinned against mapp.py below). */
const MAPP_UNDER_CLAUDE_CODE = "mind app changes do not run under Claude Code; use the keepsake app";

const refusal = (code: ErrorCode, message = "keepsake says so") => new KeepsakeError(code, message, "keepsake");

let host: HTMLElement;
const root = (): HTMLElement => {
  host = document.createElement("div");
  host.id = "app";
  document.body.append(host);
  return host;
};
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setTimeout(r, 0)); };
const $ = <E extends Element = HTMLElement>(sel: string): E | null => document.querySelector<E>(sel);
const click = (sel: string) => {
  const el = $(sel);
  if (!el) throw new Error(`nothing matches ${sel}`);
  (el as HTMLElement).click();
};
const dialog = () => $('[role="alertdialog"]');
const confirmOk = () => click('[role="alertdialog"] .ok');
const escape = () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
/** What the view says now: the list's status line and any card's own message line (a change started on a card is
 *  answered there, next to its buttons). */
const status = () => [...document.querySelectorAll(".status, .card-status")].map(e => e.textContent ?? "").filter(Boolean).join(" ");
const onCard = () => $(".detail .card-status")?.textContent ?? "";
const checkbox = (id: string) => $<HTMLInputElement>(`[data-id="${id}"] input`)!;

afterEach(() => {
  document.body.replaceChildren();
  setLang("en");
  vi.useRealTimers();
});

// ------------------------------------------------------------------------------------------------- Rules

test("approve_sends_shas_from_list", async () => {
  const api = fakeApi();
  mountRules(root(), api);
  await settle();
  click('[data-id="n1"] input'); click('[data-id="n2"] input'); click("button.approve-selected");
  await settle();
  expect(dialog()).toBeNull(); // strong: Touch ID is the confirmation, no card
  expect(api.acts[0]).toEqual(["approve", { items: [{ id: "n1", sha: "a".repeat(64) }, { id: "n2", sha: "b".repeat(64) }] }]);
  expect(api.reads.filter(r => r[0] === "rules").length).toBe(2); // reloaded after the change
  expect(status()).toBe("Approved 1."); // keepsake's answer counts, not the click
});

test("approve_on_the_open_card_sends_that_rule_only", async () => {
  const api = fakeApi();
  mountRules(root(), api);
  await settle();
  click('[data-id="n2"] .row-body');
  click(".detail button.approve");
  await settle();
  expect(api.acts).toEqual([["approve", { items: [{ id: "n2", sha: "b".repeat(64) }] }]]);
});

test("selection_capped_at_ten", async () => {
  const base = (fixture("rules") as { items: Record<string, unknown>[] }).items[0];
  const items = Array.from({ length: 12 }, (_, i) => ({ ...base, id: `r${i}`, n: i + 1, sha: String(i).padStart(64, "0") }));
  const api = fakeApi({ data: { rules: { items, ledger: "ok", max: 10 } } });
  mountRules(root(), api);
  await settle();
  for (let i = 0; i < 10; i++) click(`[data-id="r${i}"] input`);
  expect(checkbox("r10").disabled).toBe(true);
  expect(checkbox("r11").disabled).toBe(true);
  expect(checkbox("r0").disabled).toBe(false); // a picked one can still be unpicked
  click('[data-id="r10"] input');
  expect(checkbox("r10").checked).toBe(false);
  expect($(".approve-selected")?.textContent).toBe("Approve selected (10)");
  expect($(".list-note")?.textContent).toContain("At most 10");
});

test("alone_rule_selects_only_itself", async () => {
  const api = fakeApi();
  mountRules(root(), api);
  await settle();
  expect($('[data-id="n3"]')?.textContent).toContain("approve by itself");
  click('[data-id="n3"] input');
  expect(checkbox("n3").checked).toBe(true);
  expect(checkbox("n1").disabled).toBe(true);
  expect(checkbox("n2").disabled).toBe(true);
  expect($(".list-note")?.textContent).toContain("This rule can only be approved by itself: it reads like an instruction to Claude.");
  click('[data-id="n3"] input'); // unpick: the others are free again
  click('[data-id="n1"] input');
  expect(checkbox("n3").disabled).toBe(true);
  expect($(".list-note")?.textContent).toContain("cannot join a group");
});

test("note_changed_reloads_and_explains", async () => {
  const api = fakeApi({ acts: { approve: refusal("note_changed", "n1 changed") } });
  mountRules(root(), api);
  await settle();
  click(".detail button.approve");
  await settle();
  expect(api.reads.filter(r => r[0] === "rules").length).toBe(2);
  expect(status()).toContain(en.err_note_changed);
  // said once, on the card next to Approve (a live region), without keepsake's repeating English tail
  expect(onCard()).toBe(en.err_note_changed);
  expect($(".list-pane .status")?.textContent).toBe("");
  // spoken by the view's persistent live region (the card's line is drawn again with the card)
  expect($(".detail .card-status")?.getAttribute("role")).toBeNull();
  expect($(".card-announcer")?.getAttribute("role")).toBe("status");
  expect($(".card-announcer")?.textContent).toBe(en.err_note_changed);
  expect(document.body.textContent).not.toContain("n1 changed");
});

test("a_group_approve_that_hit_a_changed_note_says_so_in_the_list", async () => {
  const api = fakeApi({ acts: { approve: refusal("note_changed", "n1 changed") } });
  mountRules(root(), api);
  await settle();
  click('[data-id="n1"] input');
  click("button.approve-selected");
  await settle();
  expect($(".list-pane .status")?.textContent).toBe(en.err_note_changed);
  expect(onCard()).toBe("");
});

test("cancelled_changes_nothing_on_screen", async () => {
  const api = fakeApi({ acts: { approve: { cancelled: true } } });
  mountRules(root(), api);
  await settle();
  click('[data-id="n1"] input');
  click("button.approve-selected");
  await settle();
  expect(api.acts.length).toBe(1);
  expect($('[data-id="n1"]')).not.toBeNull();
  expect(checkbox("n1").checked).toBe(true); // the pick is kept for another try
  expect(status()).toBe("");
  expect(api.reads.filter(r => r[0] === "rules").length).toBe(1);
  expect($<HTMLButtonElement>("button.approve-selected")!.disabled).toBe(false);
});

test("diff_rows_render_as_text", async () => {
  const api = fakeApi();
  mountRules(root(), api);
  await settle();
  click('[data-id="n2"] .row-body');
  expect($(".detail")?.textContent).toContain("<script>alert(1)</script>");
  expect(document.querySelector("script")).toBeNull();
  expect($(".detail .diff-row.add .diff-text")?.textContent).toBe("<script>alert(1)</script>");
});

test("in_app_change_shows_card_confirm_before_act", async () => { // owner decision Q2, ruling R7
  const api = fakeApi();
  mountRules(root(), api);
  await settle();
  click(".detail button.reject");
  await settle();
  expect(dialog()?.textContent).toContain("Always answer in English in chat");
  expect(dialog()?.querySelector("bdi")?.textContent).toBe("Always answer in English in chat"); // title isolated
  expect(api.acts).toEqual([]);
  escape();
  await settle();
  expect(dialog()).toBeNull();
  expect(api.acts).toEqual([]);
  click(".detail button.reject");
  await settle();
  click('[role="alertdialog"] .cancel');
  await settle();
  expect(api.acts).toEqual([]);
  click(".detail button.reject");
  await settle();
  confirmOk();
  await settle();
  expect(api.acts).toEqual([["reject", { items: [{ id: "n1", sha: "a".repeat(64) }] }]]);
  expect(status()).toBe("Put 1 in the trash.");
});

test("change_buttons_disabled_while_act_runs_and_all_back_after", async () => {
  let release!: (v: unknown) => void;
  const api = fakeApi({ acts: { approve: () => new Promise(r => { release = r; }) } });
  mountRules(root(), api);
  await settle();
  click(".detail button.approve");
  await settle();
  const all = () => [...document.querySelectorAll<HTMLButtonElement>("button[data-change]")];
  expect(all().length).toBeGreaterThan(0);
  expect(all().every(b => b.disabled)).toBe(true);
  click('[data-id="n2"] .row-body'); // a card drawn while the change runs draws its buttons disabled
  expect($<HTMLButtonElement>(".detail button.approve")!.disabled).toBe(true);
  release({ cancelled: true });
  await settle();
  expect($<HTMLButtonElement>(".detail button.approve")!.disabled).toBe(false);
  expect($<HTMLButtonElement>(".detail button.reject")!.disabled).toBe(false);
  expect($<HTMLButtonElement>("button.approve-selected")!.disabled).toBe(true); // nothing picked: stays blocked
});

test("app_busy_is_said_plainly", async () => {
  const api = fakeApi({ acts: { approve: new KeepsakeError("busy", "another change is still running", "app") } });
  mountRules(root(), api);
  await settle();
  click(".detail button.approve");
  await settle();
  expect(status()).toBe(en.err_app_busy);
});

test("a_group_that_stopped_part_way_reloads_and_shows_keepsakes_words_isolated", async () => {
  const api = fakeApi({ acts: { reject: refusal("refused", "1 of 2 moved to the trash, then: disk full") } });
  mountRules(root(), api);
  await settle();
  click('[data-id="n1"] input'); click('[data-id="n2"] input');
  click("button.reject-selected");
  await settle();
  expect(dialog()?.textContent).toContain("Put 2 rules in the trash?");
  confirmOk();
  await settle();
  expect(api.reads.filter(r => r[0] === "rules").length).toBe(2);
  // one was done: said first, and never "keepsake did not make this change"
  expect(status()).toContain("1 of 2 were done before it stopped. The rest were not done.");
  expect(status()).not.toContain(en.err_refused);
  const theirs = $(".status .from-keepsake");
  expect(theirs?.textContent).toBe("1 of 2 moved to the trash, then: disk full");
  expect(theirs?.getAttribute("dir")).toBe("auto");
});

test("primary_button_prefers_the_selection", async () => {
  const api = fakeApi();
  mountRules(root(), api);
  await settle();
  expect(primaryButton(document)?.classList.contains("approve")).toBe(true);
  click('[data-id="n1"] input');
  expect(primaryButton(document)?.classList.contains("approve-selected")).toBe(true);
});

// ------------------------------------------------------------------------------------------------- Changed

test("undo_disabled_with_reason", async () => {
  const api = fakeApi();
  mountChanged(root(), api);
  await settle();
  click('[data-id="c2"] .row-body');
  const b = $<HTMLButtonElement>(".detail button.undo")!;
  expect(b.disabled).toBe(true);
  expect($(".detail .why-not")?.textContent).toBe(en.why_not_newer_first);
  expect(checkbox("c2").disabled).toBe(true);
});

test("undo_confirms_then_sends_change_and_sha", async () => {
  const api = fakeApi();
  mountChanged(root(), api);
  await settle();
  expect(api.reads[0][0]).toBe("changed");
  click(".detail button.undo");
  await settle();
  expect(api.acts).toEqual([]);
  confirmOk();
  await settle();
  expect(api.acts).toEqual([["undo", { items: [{ change: "c1", sha: "d".repeat(64) }] }]]);
});

// ------------------------------------------------------------------------------------------------- Inbox

test("inbox_keep_sends_ids_and_edits_without_card_confirm", async () => {
  const api = fakeApi();
  mountInbox(root(), api);
  await settle();
  click(".detail button.edit-claim");
  const ta = $<HTMLTextAreaElement>(".detail textarea.claim-edit")!;
  expect(ta.value).toBe("Keep chat replies short");
  ta.value = "Keep chat replies very short";
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  click(".detail button.keep");
  await settle();
  expect(dialog()).toBeNull();
  expect(api.acts).toEqual([["inbox-keep", { ids: ["101"], edits: { "101": "Keep chat replies very short" } }]]);
  expect(status()).toBe("Saved 1 as notes.");
});

test("inbox_keep_selected_sends_only_picked_edits", async () => {
  const api = fakeApi();
  mountInbox(root(), api);
  await settle();
  click('[data-id="101"] input'); click('[data-id="103"] input');
  click("button.keep-selected");
  await settle();
  expect(api.acts).toEqual([["inbox-keep", { ids: ["101", "103"] }]]);
});

test("inbox_drop_confirms_then_sends_ids", async () => {
  const api = fakeApi();
  mountInbox(root(), api);
  await settle();
  click(".detail button.drop");
  await settle();
  expect(dialog()?.querySelector("bdi")?.textContent).toBe("Keep chat replies short");
  expect(api.acts).toEqual([]);
  confirmOk();
  await settle();
  expect(api.acts).toEqual([["inbox-drop", { ids: ["101"] }]]);
});

test("claim_edit_blocked_when_code_marker", async () => { // R11: drawn text is never written back
  const inbox = fixture("inbox") as { items: { claim_text: string | null }[] };
  inbox.items[1].claim_text = null; // an older keepsake, or a claim with no raw text
  const api = fakeApi({ data: { inbox } });
  mountInbox(root(), api);
  await settle();
  click('[data-id="102"] .row-body');
  const b = $<HTMLButtonElement>(".detail button.edit-claim")!;
  expect(b.disabled).toBe(true);
  expect($(".detail")?.textContent).toContain(en.edit_blocked_codes);
});

test("claim_edit_starts_from_the_raw_claim_text", async () => { // R11 closed: claim_text is the editor's start
  const api = fakeApi();
  mountInbox(root(), api);
  await settle();
  click('[data-id="102"] .row-body');
  const b = $<HTMLButtonElement>(".detail button.edit-claim")!;
  expect(b.disabled).toBe(false);
  expect($(".detail")?.textContent).not.toContain(en.edit_blocked_codes);
  expect($(".detail .card-title")?.textContent).toBe("Tests run with vitest<U+000A>and cargo"); // drawn, never raw
  b.click();
  const ta = $<HTMLTextAreaElement>(".detail textarea.claim-edit")!;
  expect(ta.value).toBe("Tests run with vitest\nand cargo");
  ta.dispatchEvent(new Event("input", { bubbles: true })); // unchanged raw text is not an edit
  click(".detail button.keep");
  await settle();
  expect(api.acts).toEqual([["inbox-keep", { ids: ["102"] }]]);
  click('[data-id="102"] .row-body');
  click(".detail button.edit-claim");
  const ta2 = $<HTMLTextAreaElement>(".detail textarea.claim-edit")!;
  ta2.value = "Tests run with vitest and cargo";
  ta2.dispatchEvent(new Event("input", { bubbles: true }));
  click(".detail button.keep");
  await settle();
  expect(api.acts[1]).toEqual(["inbox-keep", { ids: ["102"], edits: { "102": "Tests run with vitest and cargo" } }]);
});

test("inbox_keep_never_sends_a_digest", async () => { // Rust takes it from keepsake's preview
  const api = fakeApi();
  mountInbox(root(), api);
  await settle();
  click(".detail button.keep");
  await settle();
  expect(api.acts).toEqual([["inbox-keep", { ids: ["101"] }]]);
});

test("a_suggestion_that_changed_reloads_and_says_so", async () => { // Task 11: note_changed from inbox-keep
  const api = fakeApi({ acts: { "inbox-keep": refusal("note_changed", "#101 changed since preview; nothing saved") } });
  mountInbox(root(), api);
  await settle();
  click(".detail button.keep");
  await settle();
  expect(api.acts.length).toBe(1); // never retried
  expect(api.reads.filter(r => r[0] === "inbox").length).toBe(2);
  expect(onCard()).toBe(en.err_suggestion_changed);
  expect(status()).not.toContain(en.err_note_changed);
});

test("scope_unknown_explains", async () => {
  const api = fakeApi({ acts: { "inbox-keep": refusal("scope_unknown", "#103 has no known scope; pick a project first") } });
  mountInbox(root(), api);
  await settle();
  click('[data-id="103"] .row-body');
  expect($(".detail")?.textContent).toContain(en.scope_unknown_hint);
  click(".detail button.keep");
  await settle();
  expect(status()).toContain(en.err_scope_unknown);
  expect(api.reads.filter(r => r[0] === "inbox").length).toBe(2);
});

// ------------------------------------------------------------------------------------------------- All notes

test("search_debounced", async () => {
  vi.useFakeTimers();
  const api = fakeApi();
  mountNotes(root(), api);
  await vi.advanceTimersByTimeAsync(0);
  const box = $<HTMLInputElement>('input[type="search"]')!;
  for (const q of ["p", "po", "por"]) {
    box.value = q;
    box.dispatchEvent(new Event("input", { bubbles: true }));
    await vi.advanceTimersByTimeAsync(100);
  }
  expect(api.reads.filter(r => r[0] === "search").length).toBe(0);
  await vi.advanceTimersByTimeAsync(250);
  expect(api.reads.filter(r => r[0] === "search")).toEqual([["search", { q: "por" }]]);
  expect([...document.querySelectorAll("[data-id]")].map(e => e.getAttribute("data-id"))).toEqual(["n5"]);
  box.value = "";
  box.dispatchEvent(new Event("input", { bubbles: true }));
  await vi.advanceTimersByTimeAsync(300);
  expect(api.reads.filter(r => r[0] === "search").length).toBe(1); // an empty box shows all, no read
  expect(document.querySelectorAll("[data-id]").length).toBe(4);
});

test("project_and_type_filters_narrow_the_list", async () => {
  const api = fakeApi();
  mountNotes(root(), api);
  await settle();
  const project = $<HTMLSelectElement>("select.project-filter")!;
  project.value = "keepsake";
  project.dispatchEvent(new Event("change", { bubbles: true }));
  expect([...document.querySelectorAll("[data-id]")].map(e => e.getAttribute("data-id"))).toEqual(["n7", "n8"]);
  const type = $<HTMLSelectElement>("select.type-filter")!;
  type.value = "project";
  type.dispatchEvent(new Event("change", { bubbles: true }));
  expect(document.querySelectorAll("[data-id]").length).toBe(0);
  expect($(".list-body")?.textContent).toContain(en.no_match);
});

test("note_detail_shows_history_and_edit_saves_through_preview_and_card_confirm", async () => {
  const api = fakeApi();
  mountNotes(root(), api);
  await settle();
  click('[data-id="n5"] .row-body');
  await settle();
  expect(api.reads).toContainEqual(["note", { id: "n5" }]);
  expect($(".detail .history")?.textContent).toContain("2026-12-09");
  click(".detail button.edit");
  const ta = $<HTMLTextAreaElement>(".detail textarea.note-edit")!;
  expect(ta.value).toBe("---\nname: Ports in use\ntype: project\n---\nPort 3100 is taken.\n"); // note.text
  expect(ta.childNodes.length).toBe(0); // set through .value, never as markup or child text
  ta.value = ta.value.replace("3100", "3200");
  click(".detail button.save");
  await settle();
  const text = "---\nname: Ports in use\ntype: project\n---\nPort 3200 is taken.\n";
  expect(api.reads).toContainEqual(["preview", { action: "edit", id: "n5", sha: "d".repeat(64), text }]);
  expect($(".detail .edit-preview")?.textContent).toContain("Port 3200 is taken.");
  expect(dialog()).not.toBeNull(); // a fact edit: in-app level, the card confirm
  expect(api.acts).toEqual([]);
  confirmOk();
  await settle();
  expect(api.acts).toEqual([["edit", { id: "n5", sha: "d".repeat(64), text }]]);
  expect(status()).toBe("Saved.");
});

test("strong_edit_skips_card_confirm", async () => { // a rule edit: Touch ID is the confirmation
  const api = fakeApi({ data: { preview: { count: 1, reason: "Save 1 edit: Ports", strong: true, diff: [] } } });
  mountNotes(root(), api);
  await settle();
  click('[data-id="n5"] .row-body');
  await settle();
  click(".detail button.edit");
  click(".detail button.save");
  await settle();
  expect(dialog()).toBeNull();
  expect(api.acts.map(a => a[0])).toEqual(["edit"]);
});

test("edit_disabled_with_code_marker", async () => { // R11: no raw text (older keepsake, or not UTF-8)
  const api = fakeApi({ data: { note: { ...(fixture("note") as object), id: "n8", lines: ["a <U+200F> b"], text: null } } });
  mountNotes(root(), api);
  await settle();
  click('[data-id="n8"] .row-body');
  await settle();
  expect($<HTMLButtonElement>(".detail button.edit")!.disabled).toBe(true);
  expect($(".detail")?.textContent).toContain(en.edit_blocked_codes);
});

test("edit_starts_from_note_text_when_lines_hold_a_code", async () => { // R11 closed by Plan 1's note.text
  const raw = "a \u200F b\n";
  const api = fakeApi({ data: { note: { ...(fixture("note") as object), id: "n8", lines: ["a <U+200F> b"], text: raw } } });
  mountNotes(root(), api);
  await settle();
  click('[data-id="n8"] .row-body');
  await settle();
  const b = $<HTMLButtonElement>(".detail button.edit")!;
  expect(b.disabled).toBe(false);
  expect($(".detail")?.textContent).not.toContain(en.edit_blocked_codes);
  b.click();
  expect($<HTMLTextAreaElement>(".detail textarea.note-edit")!.value).toBe(raw);
});

test("delete_confirms_then_sends_id_and_sha", async () => {
  const api = fakeApi();
  mountNotes(root(), api);
  await settle();
  click('[data-id="n5"] .row-body');
  await settle();
  click(".detail button.delete");
  await settle();
  expect(dialog()?.querySelector("bdi")?.textContent).toBe("Ports in use");
  confirmOk();
  await settle();
  expect(api.acts).toEqual([["delete", { id: "n5", sha: "d".repeat(64) }]]);
  expect(status()).toBe("Put in the trash.");
});

// ------------------------------------------------------------------------------------------------- Settings

const withApproval = (wait_for: string[]) => ({ ui_language: null, app_notifications: true, approval: { wait_for } });

test("settings_loosening_goes_through_act", async () => {
  const api = fakeApi({ data: { settings: withApproval(["user", "feedback", "project", "reference"]) } });
  mountSettings(root(), api);
  await settle();
  const radio = $<HTMLInputElement>('input[name="what-waits"][value="rules"]')!;
  radio.click();
  await settle();
  expect(dialog()).toBeNull(); // strong in keepsake: Touch ID, no card first (Task 4 carry)
  // Task 11: alone in its call, with the setting the window showed
  expect(api.acts).toEqual([["settings-set", {
    approval_wait_for: ["feedback", "user"], expect_wait_for: ["user", "feedback", "project", "reference"],
  }]]);
});

test("settings_tightening_sends_the_setting_shown_too", async () => {
  const api = fakeApi({ data: { settings: withApproval(["feedback", "user"]) } });
  mountSettings(root(), api);
  await settle();
  $<HTMLInputElement>('input[name="what-waits"][value="all"]')!.click();
  await settle();
  expect(api.acts).toEqual([["settings-set", {
    approval_wait_for: ["user", "feedback", "project", "reference"], expect_wait_for: ["feedback", "user"],
  }]]);
});

test("policy_changed_reloads_settings_and_says_so", async () => {
  const api = fakeApi({
    data: { settings: withApproval(["user", "feedback", "project", "reference"]) },
    acts: { "settings-set": refusal("policy_changed", "what waits changed; nothing changed") },
  });
  mountSettings(root(), api);
  await settle();
  $<HTMLInputElement>('input[name="what-waits"][value="rules"]')!.click();
  await settle();
  expect(api.acts.length).toBe(1); // never retried with a fresh setting
  expect(api.reads.filter(r => r[0] === "settings").length).toBeGreaterThanOrEqual(2); // read again
  expect(status()).toContain(en.err_policy_changed);
  expect($<HTMLInputElement>('input[name="what-waits"][value="all"]')!.checked).toBe(true); // as keepsake has it
});

test("what_waits_hidden_without_approval_setting", async () => { // R10
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  expect($('input[name="what-waits"]')).toBeNull();
  expect(document.body.textContent).not.toContain(en.what_waits);
});

test("health_fix_button_only_when_fix_present", async () => {
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  const items = document.querySelectorAll(".health-item");
  expect(items.length).toBe(2);
  expect(items[0].querySelector("button.fix")).not.toBeNull();
  expect(items[1].querySelector("button.fix")).toBeNull();
  click(".health-item button.fix");
  await settle();
  expect(api.acts).toEqual([]); // a fix asks the card confirm first
  confirmOk();
  await settle();
  expect(api.acts).toEqual([["fix", { fix: "reindex" }]]);
  expect(document.querySelectorAll(".health-item").length).toBe(0); // fresh health from the fix's answer
  expect(document.body.textContent).toContain(en.health_empty);
  expect($(".health .health-status")?.textContent).toBe(en.done_fixed); // said in the Health group, by its button
  expect($(".list-pane .status")?.textContent).toBe("");
});

test("language_change_goes_through_settings_set_without_confirm", async () => {
  const seen: Lang[] = [];
  const api = fakeApi({ acts: { "settings-set": { done: { ui_language: "ar", app_notifications: true } } } });
  mountSettings(root(), api, { onLang: l => { seen.push(l); } });
  await settle();
  const sel = $<HTMLSelectElement>("select.language")!;
  sel.value = "ar";
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  await settle();
  expect(dialog()).toBeNull();
  expect(api.acts).toEqual([["settings-set", { ui_language: "ar" }]]);
  expect(seen).toEqual(["ar"]);
  expect(document.documentElement.dir).toBe("rtl");
});

test("notifications_toggle_goes_through_settings_set", async () => {
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  const box = $<HTMLInputElement>("input.notifications")!;
  expect(box.checked).toBe(true);
  box.click();
  await settle();
  expect(api.acts).toEqual([["settings-set", { app_notifications: false }]]);
});

test("start_at_login_uses_rust_and_says_autostart_failures", async () => {
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  const box = $<HTMLInputElement>("input.start-login")!;
  expect(box.checked).toBe(true);
  box.click();
  await settle();
  expect(api.calls).toContain("setStartAtLogin:false");
  api.setStartAtLogin = (async () => { throw new KeepsakeError("autostart", "x", "app"); }) as Api["setStartAtLogin"];
  box.click();
  await settle();
  expect(document.body.textContent).toContain(en.err_app_autostart);
  expect(box.checked).toBe(false); // back to the state Rust last reported
});

test("look_again_asks_rust_to_search_now", async () => {
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  expect($(".where")?.textContent).toContain("/x/mind.py");
  expect($(".where")?.textContent).toContain(en.err_app_not_found_keepsake);
  click("button.look-again");
  await settle();
  expect(api.calls).toContain("lookAgain");
  expect($(".where")?.textContent).toContain("keepsake 1.2.3");
  expect($(".where")?.textContent).toContain("/k/mind.py");
});

test("ollama_state_is_plain_words", async () => {
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  expect($(".ollama")?.textContent).toContain(en.ollama_not_running);
});

// ------------------------------------------------------------------------------------------------- all views

const EMPTY: [string, (r: HTMLElement, a: Api) => unknown, Record<string, unknown>, keyof typeof en][] = [
  ["rules", mountRules, { rules: { items: [], ledger: "ok", max: 10 } }, "rules_empty"],
  ["changed", mountChanged, { changed: { items: [] } }, "changed_empty"],
  ["inbox", mountInbox, { inbox: { items: [], projects: [], max: 10 } }, "inbox_empty"],
  ["notes", mountNotes, { notes: { items: [] } }, "notes_empty"],
  ["settings", mountSettings, { health: { items: [], ollama: "off", summary: "All good" } }, "health_empty"],
];

test("every_view_has_empty_state_in_both_languages", async () => {
  for (const lang of ["en", "ar"] as const) {
    setLang(lang);
    for (const [name, mount, data, key] of EMPTY) {
      document.body.replaceChildren();
      mount(root(), fakeApi({ data }));
      await settle();
      const words = (lang === "en" ? en : ar)[key];
      expect([name, lang, document.body.textContent?.includes(words)]).toEqual([name, lang, true]);
    }
  }
});

test("unknown_command_shows_update_message", async () => { // R10: an older keepsake, no crash
  for (const [name, mount] of EMPTY) {
    document.body.replaceChildren();
    const cmd = name === "settings" ? "health" : name;
    mount(root(), fakeApi({ data: { [cmd]: refusal("unknown_command", "unknown command") } }));
    await settle();
    expect([name, document.body.textContent?.includes(en.err_unknown_command)]).toEqual([name, true]);
  }
});

test("load_failure_isolates_keepsakes_message", async () => {
  mountRules(root(), fakeApi({ data: { rules: refusal("ledger", "the approval ledger is corrupt") } }));
  await settle();
  expect(document.body.textContent).toContain(en.err_ledger);
  const span = $(".error .from-keepsake");
  expect(span?.textContent).toBe("the approval ledger is corrupt");
  expect(span?.getAttribute("dir")).toBe("auto");
});

test("refused_under_claude_code_is_said_plainly", async () => { // Task 11: a Claude Code ancestor refuses changes
  const api = fakeApi({ acts: { approve: refusal("refused", MAPP_UNDER_CLAUDE_CODE) } });
  mountRules(root(), api);
  await settle();
  click(".detail button.approve");
  await settle();
  expect(status()).toContain(en.err_refused_under_claude_code);
  expect(status()).not.toContain(en.err_refused);
  setLang("ar");
  expect(ar.err_refused_under_claude_code).toMatch(/[\u0600-\u06FF]/);
});

test("mapp_still_says_the_claude_code_refusal_the_app_knows", () => {
  const mapp = readFileSync(fileURLToPath(new NodeURL("../../../mapp.py", import.meta.url)), "utf8");
  expect(mapp).toContain(`raise AppError("refused", "${MAPP_UNDER_CLAUDE_CODE}")`);
});

test("view_specific_messages_have_both_languages", () => {
  for (const k of ["err_suggestion_changed", "err_policy_changed", "err_refused_under_claude_code"]) {
    expect([k, typeof (en as Record<string, string>)[k]]).toEqual([k, "string"]);
    expect([k, (ar as Record<string, string>)[k]]).toEqual([k, expect.stringMatching(/[\u0600-\u06FF]/)]);
  }
});

test("every_error_code_has_en_and_ar_message", () => { // R2: no raw code is ever shown to the person
  const keys = [...KEEPSAKE_CODES.map(c => `err_${c}`), ...APP_SAYS.map(c => `err_app_${c}`)];
  expect(keys.length).toBe(19 + 9);
  for (const k of keys) {
    expect([k, typeof (en as Record<string, string>)[k]]).toEqual([k, "string"]);
    expect([k, typeof (ar as Record<string, string>)[k]]).toEqual([k, "string"]);
  }
});

test("changed_hidden_while_b26_false", () => { // R10: the count is dropped; the sidebar hides the entry (layout test)
  const counts = { rules: 2, changed: 5, inbox: 1, notes: 7, ledger: "ok", policy: "everything" };
  expect(visibleCounts(counts, false)).toEqual({ rules: 2, inbox: 1, notes: 7 });
  expect(visibleCounts(counts, true)).toEqual({ rules: 2, changed: 5, inbox: 1, notes: 7 });
  expect(visibleCounts(undefined, true)).toBeUndefined();
});

test("views_never_build_markup", () => { // the five views build DOM with h() only
  for (const f of ["rules", "changed", "inbox", "notes", "settings"]) {
    const src = readFileSync(fileURLToPath(new NodeURL(`./${f}.ts`, import.meta.url)), "utf8");
    expect([f, /innerHTML|outerHTML|insertAdjacentHTML|textContent\s*=\s*[^;]*</.test(src)]).toEqual([f, false]);
  }
});

// ------------------------------------------------------------------------------------------------- fix round 1

const counts = (o: Partial<Record<"rules" | "changed" | "inbox" | "notes", number>>) =>
  ({ rules: 2, changed: 0, inbox: 1, notes: 7, ledger: "ok", policy: "everything", ...o });
const navFor = (section: Section, view: Unmount, shown: string[] = []): Nav => ({
  sections: () => ["rules", "inbox", "notes", "settings"], current: () => section,
  show: s => { shown.push(s); }, view: () => view,
});
const press = (nav: Nav, key: string, mod = false) => {
  const e = new KeyboardEvent("keydown", { key, metaKey: mod, bubbles: true, cancelable: true });
  handleKey(e, nav);
  return e.defaultPrevented;
};
const rulesWithout = (...ids: string[]) => {
  const r = fixture("rules") as { items: { id: string }[] };
  return { ...r, items: r.items.filter(x => !ids.includes(x.id)) };
};

test("success_status_survives_a_counts_event", async () => {
  let approved = false;
  const api = fakeApi({
    data: { rules: () => (approved ? rulesWithout("n1") : fixture("rules")) },
    acts: { approve: () => { approved = true; return { done: { approved: ["n1"] } }; } },
  });
  const view = mountRules(root(), api);
  await settle();
  const pane = $(".list-pane");
  click(".detail button.approve");
  await settle();
  expect(status()).toBe("Approved 1.");
  const reads = api.reads.length;
  onCounts(counts({ rules: 3 }), counts({ rules: 2 }), navFor("rules", view)); // Rust's poke after the change
  await settle();
  expect(api.reads.length).toBe(reads + 1); // read again in place...
  expect($(".list-pane")).toBe(pane); // ...not remounted
  expect(status()).toBe("Approved 1.");
  expect($(".status")?.getAttribute("role")).toBe("status");
});

test("ticked_rows_and_the_open_card_survive_a_counts_event_from_elsewhere", async () => {
  let more = false;
  const extra = { ...(fixture("rules") as { items: Record<string, unknown>[] }).items[0], id: "n4", n: 4, sha: "4".repeat(64), title: "New one" };
  const api = fakeApi({ data: { rules: () => {
    const r = fixture("rules") as { items: unknown[] };
    return more ? { ...r, items: [...r.items, extra] } : r;
  } } });
  const view = mountRules(root(), api);
  await settle();
  click('[data-id="n1"] input'); click('[data-id="n2"] input');
  click('[data-id="n2"] .row-body');
  const cardBefore = $(".detail .card");
  more = true;
  onCounts(counts({ rules: 3 }), counts({ rules: 4 }), navFor("rules", view));
  await settle();
  expect($('[data-id="n4"]')).not.toBeNull();
  expect(checkbox("n1").checked).toBe(true);
  expect(checkbox("n2").checked).toBe(true);
  expect($("button.approve-selected")?.textContent).toBe("Approve selected (2)");
  expect($('[data-id="n2"]')?.getAttribute("aria-current")).toBe("true");
  expect($(".detail .card")).toBe(cardBefore); // the open card is not drawn again
});

test("inbox_picks_and_typed_wording_survive_a_counts_event", async () => {
  let more = false;
  const api = fakeApi({ data: { inbox: () => {
    const r = fixture("inbox") as { items: Record<string, unknown>[] };
    return more ? { ...r, items: [...r.items, { ...r.items[0], id: "104", claim: "Another one" }] } : r;
  } } });
  const view = mountInbox(root(), api);
  await settle();
  click('[data-id="103"] input');
  click(".detail button.edit-claim");
  const ta = $<HTMLTextAreaElement>("textarea.claim-edit")!;
  ta.value = "Keep chat repl"; // half typed
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  more = true;
  onCounts(counts({ inbox: 3 }), counts({ inbox: 4 }), navFor("inbox", view));
  await settle();
  expect($('[data-id="104"]')).not.toBeNull();
  expect(checkbox("103").checked).toBe(true);
  expect($<HTMLTextAreaElement>("textarea.claim-edit")?.value).toBe("Keep chat repl");
  click(".detail button.keep");
  await settle();
  expect(api.acts).toEqual([["inbox-keep", { ids: ["101"], edits: { "101": "Keep chat repl" } }]]);
});

test("a_counts_event_for_another_section_or_during_a_change_reads_nothing", async () => {
  const api = fakeApi();
  const view = mountRules(root(), api);
  await settle();
  const reads = api.reads.length;
  onCounts(counts({}), counts({ inbox: 5 }), navFor("rules", view)); // not this list's count
  onCounts(undefined, counts({ rules: 9 }), navFor("rules", view)); // the first counts
  await settle();
  expect(api.reads.length).toBe(reads);
});

test("esc_closes_the_open_card_in_list_views_and_keeps_picks", async () => {
  const api = fakeApi();
  const view = mountRules(root(), api);
  await settle();
  click('[data-id="n2"] input');
  expect(press(navFor("rules", view), "Escape")).toBe(true);
  expect($(".detail")?.textContent).toBe(en.pick_one);
  expect(document.querySelector('[aria-current="true"]')).toBeNull();
  expect(checkbox("n2").checked).toBe(true);
  expect(press(navFor("rules", view), "Escape")).toBe(false); // nothing left to close
  onCounts(counts({ rules: 3 }), counts({ rules: 2 }), navFor("rules", view)); // a refresh keeps it closed
  await settle();
  expect($(".detail")?.textContent).toBe(en.pick_one);
});

test("esc_is_ignored_while_typing_or_while_an_editor_is_open", async () => {
  const api = fakeApi();
  const view = mountInbox(root(), api);
  await settle();
  click(".detail button.edit-claim");
  const ta = $<HTMLTextAreaElement>("textarea.claim-edit")!;
  ta.value = "typed";
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  expect(document.activeElement).toBe(ta);
  expect(press(navFor("inbox", view), "Escape")).toBe(false);
  ta.blur();
  expect(press(navFor("inbox", view), "Escape")).toBe(false); // the editor is still open
  expect($<HTMLTextAreaElement>("textarea.claim-edit")?.value).toBe("typed");
});

test("esc_keeps_the_notes_editor", async () => {
  const api = fakeApi();
  const view = mountNotes(root(), api);
  await settle();
  click('[data-id="n5"] .row-body');
  await settle();
  click(".detail button.edit");
  const ta = $<HTMLTextAreaElement>("textarea.note-edit")!;
  ta.value = "mine";
  ta.blur();
  expect(press(navFor("notes", view), "Escape")).toBe(false);
  expect($<HTMLTextAreaElement>("textarea.note-edit")?.value).toBe("mine");
});

test("esc_never_blanks_settings", async () => {
  const api = fakeApi();
  const view = mountSettings(root(), api);
  await settle();
  expect(press(navFor("settings", view), "Escape")).toBe(false);
  expect($(".detail .settings")).not.toBeNull();
  expect(document.querySelectorAll(".health-item").length).toBe(2);
});

test("keys_switch_sections_and_run_the_primary_change", async () => {
  const api = fakeApi();
  const view = mountRules(root(), api);
  await settle();
  const went: string[] = [];
  expect(press(navFor("rules", view, went), "2", true)).toBe(true);
  expect(went).toEqual(["inbox"]);
  press(navFor("rules", view, went), "Enter", true);
  await settle();
  expect(api.acts).toEqual([["approve", { items: [{ id: "n1", sha: "a".repeat(64) }] }]]);
});

test("settings_controls_are_off_during_a_change_and_back_as_keepsake_has_them_after_a_refusal", async () => {
  let answer!: (v: unknown) => void;
  const api = fakeApi({ acts: { "settings-set": () => new Promise((_, no) => { answer = no; }) } });
  mountSettings(root(), api);
  await settle();
  const sel = $<HTMLSelectElement>("select.language")!;
  sel.value = "ar";
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  await settle();
  expect(sel.disabled).toBe(true);
  expect($<HTMLInputElement>("input.notifications")!.disabled).toBe(true);
  answer(refusal("refused", "no"));
  await settle();
  expect($<HTMLSelectElement>("select.language")!.value).toBe("en");
  expect($<HTMLSelectElement>("select.language")!.disabled).toBe(false);
  expect($<HTMLInputElement>("input.notifications")!.disabled).toBe(false);
  expect(document.documentElement.dir).toBe("ltr");
  expect(status()).toContain(en.err_refused);
});

test("a_busy_language_change_puts_the_select_back", async () => {
  const api = fakeApi({ acts: { "settings-set": new KeepsakeError("busy", "x", "app") } });
  mountSettings(root(), api);
  await settle();
  const sel = $<HTMLSelectElement>("select.language")!;
  sel.value = "ar";
  sel.dispatchEvent(new Event("change", { bubbles: true }));
  await settle();
  expect($<HTMLSelectElement>("select.language")!.value).toBe("en");
  expect(status()).toBe(en.err_app_busy);
});

test("save_double_click_makes_one_preview_one_edit_and_no_busy", async () => {
  let release!: (v: unknown) => void;
  const api = fakeApi({ data: { preview: () => new Promise(r => { release = r; }) } });
  mountNotes(root(), api);
  await settle();
  click('[data-id="n5"] .row-body');
  await settle();
  click(".detail button.edit");
  click(".detail button.save");
  click(".detail button.save"); // the second click finds the button off
  release(fixture("preview"));
  await settle();
  confirmOk();
  await settle();
  expect(api.reads.filter(r => r[0] === "preview").length).toBe(1);
  expect(api.acts.map(a => a[0])).toEqual(["edit"]);
  expect(status()).toBe("Saved.");
});

// ------------------------------------------------------------------------------------------------- fix round 2

const NEW = "9".repeat(64);
const rulesWithSha = (id: string, sha: string, extra: Record<string, unknown> = {}) => {
  const r = fixture("rules") as { items: Record<string, unknown>[] };
  return { ...r, items: r.items.map(x => (x.id === id ? { ...x, sha, ...extra } : x)) };
};
const sentShas = (api: Fake) => JSON.stringify(api.acts);

test("a_picked_rule_that_changed_on_refresh_is_never_approved_with_its_new_sha", async () => {
  let changed = false;
  const api = fakeApi({ data: { rules: () => (changed ? rulesWithSha("n1", NEW, { lines: ["something else"] }) : fixture("rules")) } });
  const view = mountRules(root(), api);
  await settle();
  click('[data-id="n2"] .row-body');
  click('[data-id="n1"] input');
  changed = true;
  onCounts(counts({ rules: 3 }), counts({ rules: 4 }), navFor("rules", view));
  await settle();
  expect(status()).toContain(en.err_note_changed);
  click("button.approve-selected");
  await settle();
  expect(sentShas(api)).not.toContain(NEW);
});

test("an_open_rule_that_changed_on_refresh_says_so", async () => {
  let changed = false;
  const api = fakeApi({ data: { rules: () => (changed ? rulesWithSha("n1", NEW, { lines: ["something else"] }) : fixture("rules")) } });
  const view = mountRules(root(), api);
  await settle(); // n1 is open
  changed = true;
  onCounts(counts({ rules: 3 }), counts({ rules: 4 }), navFor("rules", view));
  await settle();
  expect(status()).toContain(en.err_note_changed);
});

test("a_picked_change_that_changed_on_refresh_is_never_undone_with_its_new_sha", async () => {
  let changed = false;
  const api = fakeApi({ data: { changed: () => {
    const r = fixture("changed") as { items: Record<string, unknown>[] };
    return changed ? { items: r.items.map(x => (x.change === "c1" ? { ...x, sha: NEW } : x)) } : r;
  } } });
  const view = mountChanged(root(), api);
  await settle();
  click('[data-id="c1"] input');
  changed = true;
  onCounts(counts({ changed: 1 }), counts({ changed: 2 }), navFor("rules", view)); // section name irrelevant here
  await view.refresh?.();
  await settle();
  expect(status()).toContain(en.err_note_changed);
  click("button.undo-selected");
  await settle();
  if (dialog()) confirmOk();
  await settle();
  expect(sentShas(api)).not.toContain(NEW);
});

test("typed_wording_is_dropped_when_the_claim_changed_on_refresh", async () => {
  let changed = false;
  const api = fakeApi({ data: { inbox: () => {
    const r = fixture("inbox") as { items: Record<string, unknown>[] };
    return changed ? { ...r, items: r.items.map(x => (x.id === "101" ? { ...x, claim: "Keep replies to one line" } : x)) } : r;
  } } });
  const view = mountInbox(root(), api);
  await settle();
  click('[data-id="101"] input');
  click(".detail button.edit-claim");
  const ta = $<HTMLTextAreaElement>("textarea.claim-edit")!;
  ta.value = "Keep chat replies very short";
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  changed = true;
  onCounts(counts({ inbox: 3 }), counts({ inbox: 4 }), navFor("inbox", view));
  await settle();
  expect(status()).toContain(en.err_suggestion_changed);
  expect($("textarea.claim-edit")).toBeNull();
  expect($(".detail .card-title")?.textContent).toBe("Keep replies to one line");
  expect(checkbox("101").checked).toBe(false);
  click(".detail button.keep");
  await settle();
  expect(api.acts).toEqual([["inbox-keep", { ids: ["101"] }]]); // no wording written against the old claim
});

test("an_older_list_read_answering_late_never_draws_over_a_newer_one", async () => {
  const answers: ((v: unknown) => void)[] = [];
  let n = 0;
  const api = fakeApi({ data: { rules: () => (n++ === 0 ? fixture("rules") : new Promise(r => { answers.push(r); })) } });
  const view = mountRules(root(), api);
  await settle();
  void view.refresh?.(); // older: answers last
  void view.refresh?.(); // newer
  answers[1](rulesWithout("n3"));
  await settle();
  answers[0](fixture("rules"));
  await settle();
  expect($('[data-id="n3"]')).toBeNull();
});

// ------------------------------------------------------------------------------------- Arabic display (fix wave)

test("health_summary_is_the_apps_own_words_in_arabic_and_keepsakes_lines_stay_ltr", async () => {
  setLang("ar");
  mountSettings(root(), fakeApi());
  await settle();
  const summary = $(".health .summary")?.textContent ?? "";
  expect(summary).toBe(ar.health_look.replace("{n}", "1")); // counted from the levels (1 warn, 1 info)
  expect(summary).not.toContain("thing(s)");
  expect($(".health .health-details")?.textContent).toBe(ar.health_details);
  const line = $(".health-text")!;
  expect(line.getAttribute("dir")).toBe("ltr");
  expect(line.getAttribute("lang")).toBe("en");
});

test("health_summary_in_english_and_all_good", async () => {
  mountSettings(root(), fakeApi({ data: { health: { items: [{ level: "info", text: "12 notes", fix: null }], ollama: "off", summary: "x" } } }));
  await settle();
  expect($(".health .summary")?.textContent).toBe(en.health_ok);
  expect($(".health .health-details")).toBeNull(); // English: keepsake's words need no label
});

test("paths_show_label_then_an_isolated_ltr_value", async () => {
  setLang("ar");
  const api = fakeApi();
  mountSettings(root(), api);
  await settle();
  click("button.look-again");
  await settle();
  const paths = [...document.querySelectorAll(".where .path")];
  expect(paths.map(p => p.querySelector(".path-label")?.textContent)).toEqual([ar.mind_label, ar.python_label]);
  const values = paths.map(p => p.querySelector("bdi.path-value")!);
  expect(values.map(v => [v.getAttribute("dir"), v.textContent])).toEqual([["ltr", "/k/mind.py"], ["ltr", "/usr/bin/python3"]]);
  expect($(".where")?.textContent).not.toContain(":"); // no colon left to land on the wrong side
});

test("cards_say_global_type_and_why_in_the_apps_words", async () => {
  const base = (fixture("rules") as { items: Record<string, unknown>[] }).items[0];
  const api = fakeApi({ data: { rules: { items: [{ ...base, why: "rule" }], ledger: "ok", max: 10 } } });
  setLang("ar");
  mountRules(root(), api);
  await settle();
  expect($(".detail .meta")?.textContent).toContain(ar.scope_global);
  expect($(".detail .meta")?.textContent).not.toContain("global");
  expect($(".detail .why")?.textContent).toBe(`${ar.why_label}: ${ar.why_rule}`);
  expect($('[data-id="n1"]')?.textContent).toContain(ar.scope_global);
});

test("every_why_key_keepsake_knows_has_words", () => {
  const mapproved = readFileSync(fileURLToPath(new NodeURL("../../../mapproved.py", import.meta.url)), "utf8");
  const block = mapproved.slice(mapproved.indexOf("WHY = {"), mapproved.indexOf("}", mapproved.indexOf("WHY = {")));
  const keys = [...block.matchAll(/"(\w+)":/g)].map(m => m[1]).sort();
  expect([...WHY_KEYS].sort()).toEqual(keys);
  for (const k of keys) expect([k, typeof (ar as Record<string, string>)[`why_${k}`]]).toEqual([k, "string"]);
});

test("a_setting_change_is_answered_inside_the_settings_group", async () => {
  const api = fakeApi({ acts: { "settings-set": refusal("busy", "x") } });
  mountSettings(root(), api);
  await settle();
  const box = $<HTMLInputElement>("input.notifications")!;
  box.click();
  await settle();
  expect($(".prefs .prefs-status")?.textContent).toContain(en.err_busy);
  expect($(".list-pane .status")?.textContent).toBe("");
});

test("a_refusal_for_a_card_whose_item_went_away_is_said_in_the_list_not_on_the_next_card", async () => {
  let gone = false;
  const api = fakeApi({
    data: { rules: () => (gone ? rulesWithout("n1") : fixture("rules")) },
    acts: { approve: () => { gone = true; throw refusal("not_waiting", "n1 no longer waits"); } },
  });
  mountRules(root(), api);
  await settle(); // n1 is open
  click(".detail button.approve");
  await settle();
  expect($(".detail article.card")?.getAttribute("data-id")).toBe("n2"); // the next rule took the pane
  expect(onCard()).toBe("");
  expect($(".list-pane .status")?.textContent).toContain(en.err_not_waiting);
});

test("starting_a_settings_change_clears_an_old_message", async () => {
  const api = fakeApi({ acts: { "settings-set": refusal("busy", "x") } });
  mountSettings(root(), api);
  await settle();
  $<HTMLInputElement>("input.notifications")!.click();
  await settle();
  expect($(".prefs-status")?.textContent).toContain(en.err_busy);
  api.acts.length = 0;
  $<HTMLInputElement>("input.notifications")!.click();
  expect($(".prefs-status")?.textContent).toBe(""); // cleared as the new change starts
});

test("arabic_shows_only_the_apps_sentence_for_a_refusal", async () => {
  setLang("ar");
  const api = fakeApi({ acts: { reject: refusal("refused", "1 of 2 moved to the trash, then: disk full") } });
  mountRules(root(), api);
  await settle();
  click('[data-id="n1"] input'); click('[data-id="n2"] input');
  click("button.reject-selected");
  await settle();
  confirmOk();
  await settle();
  // no English tail in Arabic, and the one already done is said: never "nothing changed"
  expect(status()).toBe(`${ar.partly_done.replace("{done}", "1").replace("{total}", "2")} ${ar.partly_rest}`);
  expect(status()).toContain("تم تنفيذ 1 من 2");
  expect(status()).not.toContain(ar.err_refused);
  expect($(".from-keepsake")).toBeNull();
  setLang("en");
});

test("an_error_without_a_sentence_says_the_general_one_with_technical_detail_apart", async () => {
  for (const [lang, words] of [["ar", ar], ["en", en]] as const) {
    document.body.replaceChildren();
    setLang(lang);
    mountRules(root(), fakeApi({ data: { rules: refusal("brand_new_code" as ErrorCode, "something keepsake says") } }));
    await settle();
    const p = $(".error")!;
    expect(p.textContent).toContain(words.err_unknown);
    expect(p.textContent).not.toContain("undefined");
    const detail = p.querySelector(".tech-detail bdi")!;
    expect([detail.getAttribute("dir"), detail.textContent]).toEqual(["ltr", "brand_new_code: something keepsake says"]);
    expect(p.querySelector(".tech-label")?.textContent).toBe(words.tech_detail);
  }
  setLang("en");
});

test("a_changed_note_in_a_group_says_how_many_were_done_first", async () => {
  for (const [lang, words] of [["en", en], ["ar", ar]] as const) {
    document.body.replaceChildren();
    setLang(lang);
    const api = fakeApi({ acts: { reject: refusal("note_changed", "1 of 2 moved to the trash, then: n2 changed since the app showed it") } });
    mountRules(root(), api);
    await settle();
    click('[data-id="n1"] input'); click('[data-id="n2"] input');
    click("button.reject-selected");
    await settle();
    confirmOk();
    await settle();
    const said = status();
    expect([lang, said.startsWith(words.partly_done.replace("{done}", "1").replace("{total}", "2"))]).toEqual([lang, true]);
    expect(said).toContain(words.err_note_changed); // about the note that changed
    expect(said).not.toContain("changed since the app showed it"); // the race tail stays hidden in both languages
  }
  setLang("en");
});

test("a_single_refusal_naming_a_note_like_1_of_5_steps_claims_no_progress", async () => {
  for (const [lang, words] of [["en", en], ["ar", ar]] as const) {
    document.body.replaceChildren();
    setLang(lang);
    mountRules(root(), fakeApi({ acts: { approve: refusal("note_changed", "1 of 5 steps changed since the app showed it; look again") } }));
    await settle();
    click(".detail button.approve");
    await settle();
    const said = status();
    expect([lang, said]).toEqual([lang, words.err_note_changed]); // no "1 of 5 were done"
  }
  setLang("en");
});

test("mapp_still_starts_a_part_way_group_message_the_way_the_app_reads_it", () => {
  const mapp = readFileSync(fileURLToPath(new NodeURL("../../../mapp.py", import.meta.url)), "utf8");
  const forms = [...mapp.matchAll(/f"\{len\(done\)\} of \{len\((\w+)\)\} ([^"]*?)"/g)].map(m => m[2]);
  expect(forms).toEqual(["moved to the trash, then: ", "{verb}, then: {_message(err)}"]);
  // the verbs: the literal one, plus every verb _partly is called with
  const verbs = [forms[0].replace(", then: ", ""),
    ...[...mapp.matchAll(/_partly\(inbox, ids, before, "\w+", "(\w+)", err\)/g)].map(m => m[1])];
  expect(verbs.sort()).toEqual([...PARTLY_VERBS].sort());
  for (const v of verbs) {
    const sample = `2 of 3 ${v}, then: disk full`;
    expect([sample, PARTLY.exec(sample)?.slice(1)]).toEqual([sample, ["2", "3"]]);
  }
  expect(PARTLY.exec("1 of 5 steps changed since the app showed it")).toBeNull();
});
