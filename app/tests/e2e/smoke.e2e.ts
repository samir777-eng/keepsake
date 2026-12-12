// End-to-end smoke of the real app (an `e2e` build) against fake_mind.py, driven through tauri-driver. keepsake is
// the fake only (R15: an e2e build finds keepsake only through KEEPSAKE_MIND, and its gate passes only for the fake's
// version), so nothing here can reach a person's real notes. Every request the app sends is in FAKE_MIND_LOG.
import { readFileSync } from "node:fs";
import { $, $$, browser, expect } from "@wdio/globals";

type Req = { cmd: string; args?: any; confirmed?: { method: string }; lang?: string };

const SHA1 = "a".repeat(64);
const SHA2 = "b".repeat(64);

/** Every request the fake received so far, in order. */
function log(): Req[] {
  const text = readFileSync(process.env.FAKE_MIND_LOG!, "utf8");
  // only whole lines: a fake may be writing the next one right now
  return text.slice(0, text.lastIndexOf("\n") + 1).split("\n").filter(Boolean).map(l => JSON.parse(l) as Req);
}

const rulesCount = () => $("nav [data-section=rules] .count");

describe("keepsake app with a fake mind", () => {
  before(async () => {
    // the window is drawn once boot has read counts: the drawer shows the two waiting rules
    await rulesCount().waitForExist({ timeout: 30_000 });
  });

  it("approves two rules through the gate and shows the count drop", async () => {
    expect(await rulesCount().getText()).toBe("2");
    await $("nav [data-section=rules]").click();
    await $(".row[data-id=n1] input.check").click();
    await $(".row[data-id=n2] input.check").click();
    await $("button.approve-selected").click();
    await browser.waitUntil(async () => log().some(r => r.cmd === "approve"), { timeout: 20_000, timeoutMsg: "no approve sent" });
    const all = log();
    const req = all.find(r => r.cmd === "approve")!;
    expect(req.confirmed!.method).toBe("biometric"); // the e2e gate, chosen by Rust (the web view never picks it)
    expect(req.args.items.map((x: any) => x.sha)).toEqual([SHA1, SHA2]);
    const preview = all.findIndex(r => r.cmd === "preview");
    expect(preview).toBeGreaterThanOrEqual(0);
    expect(all[preview].args.action).toBe("approve"); // R6
    expect(all[preview].confirmed).toBeUndefined();
    expect(preview).toBeLessThan(all.findIndex(r => r.cmd === "approve"));
    // the fake now answers counts.rules = 0: the drawer's red count goes away
    await rulesCount().waitForExist({ reverse: true, timeout: 30_000, timeoutMsg: "the rules count did not drop" });
  });

  it("keeps a suggestion with keepsake's preview digest, passed back unchanged", async () => {
    await $("nav [data-section=inbox]").click();
    await $(".row[data-id='101']").click();
    const keep = $(".detail button.keep");
    await keep.waitForClickable({ timeout: 10_000 });
    await keep.click();
    await browser.waitUntil(async () => log().some(r => r.cmd === "inbox-keep"), { timeout: 20_000, timeoutMsg: "no inbox-keep sent" });
    const all = log();
    const p = all.findIndex(r => r.cmd === "preview" && r.args?.action === "keep");
    const k = all.findIndex(r => r.cmd === "inbox-keep");
    expect(p).toBeGreaterThanOrEqual(0);
    expect(p).toBeLessThan(k);
    expect(all[p].args).toEqual({ ids: ["101"], action: "keep" });
    // the fake refuses a digest that is not its preview's (note_changed) or none (bad_request): this one was accepted
    expect(all[k].args.ids).toEqual(["101"]);
    expect(typeof all[k].args.digest).toBe("string");
    expect(all[k].confirmed!.method).toBe("biometric");
    await browser.waitUntil(async () => (await $(".status").getText()).length > 0, { timeout: 10_000 });
    expect(await $(".status .error").isExisting()).toBe(false);
    expect(await $(".card-status .error").isExisting()).toBe(false); // a refusal of a card's change shows on the card
  });

  it("an in-app change waits for the card confirm: cancel sends nothing, confirm sends it in_app", async () => {
    await $("nav [data-section=inbox]").click(); // Changed stays hidden: version.b26 is false (R10)
    await $(".row[data-id='101']").click();
    const drop = () => $(".detail button.drop");
    await drop().waitForClickable({ timeout: 10_000 });
    const drops = () => log().filter(r => r.cmd === "inbox-drop");
    const previews = log().filter(r => r.cmd === "preview").length;

    await drop().click();
    const card = () => $("[role=alertdialog].confirm"); // looked up afresh: each click draws a new card
    await card().waitForDisplayed({ timeout: 10_000 });
    await card().$("button.cancel").click();
    await card().waitForExist({ reverse: true, timeout: 10_000 });
    await browser.pause(1_000); // a request sent anyway would be in the log by now
    expect(drops()).toHaveLength(0);

    await drop().click();
    await card().waitForDisplayed({ timeout: 10_000 });
    await card().$("button.ok").click();
    await browser.waitUntil(async () => drops().length > 0, { timeout: 20_000, timeoutMsg: "no inbox-drop sent" });
    const [req] = drops();
    expect(drops()).toHaveLength(1);
    expect(req.args).toEqual({ ids: ["101"] });
    expect(req.confirmed).toEqual({ method: "in_app" }); // Rust sends in_app for ANY-gate commands (R12)
    expect(log().filter(r => r.cmd === "preview").length).toBe(previews); // no preview for an in-app change
  });

  it("making only rules wait sends the setting shown and goes through the gate", async () => {
    await $("nav [data-section=settings]").click();
    const rules = $('input[name="what-waits"][value="rules"]');
    await rules.waitForEnabled({ timeout: 10_000 });
    await rules.click();
    const sets = () => log().filter(r => r.cmd === "settings-set" && r.args?.approval_wait_for);
    await browser.waitUntil(async () => sets().length > 0, { timeout: 20_000, timeoutMsg: "no settings-set sent" });
    const [req] = sets();
    expect(req.args).toEqual({
      approval_wait_for: ["feedback", "user"], expect_wait_for: ["feedback", "project", "reference", "user"],
    });
    expect(req.confirmed).toEqual({ method: "biometric" }); // a loosening: Rust's strong gate, never in_app first
  });

  it("arabic mirrors the sidebar", async () => {
    await $("nav [data-section=settings]").click();
    const lang = $("select.language");
    await lang.waitForEnabled({ timeout: 10_000 });
    // The window's three columns are the drawer, the list pane and the detail pane (.view is display: contents and
    // has no box of its own, so it has no location: WebKitWebDriver refuses its rect, WebView2 answers 0).
    const x = async (sel: string) => (await $(sel).getLocation()).x;
    expect(await x("nav.sidebar")).toBeLessThan(await x(".list-pane")); // LTR first: drawer on the left
    expect(await x(".list-pane")).toBeLessThan(await x(".detail"));
    await lang.selectByAttribute("value", "ar");
    await browser.waitUntil(async () => (await $("html").getAttribute("dir")) === "rtl", { timeout: 10_000, timeoutMsg: "no rtl" });
    expect(await $("html").getAttribute("lang")).toBe("ar");
    const set = log().filter(r => r.cmd === "settings-set").pop()!;
    expect(set.args).toEqual({ ui_language: "ar" });
    expect(set.confirmed).toEqual({ method: "in_app" }); // R14: no card confirm, still in_app
    // RTL mirrors the columns: drawer on the right, then the list, the detail on the left
    expect(await x("nav.sidebar")).toBeGreaterThan(await x(".list-pane"));
    expect(await x(".list-pane")).toBeGreaterThan(await x(".detail"));
  });

  it("note text with markup stays text", async () => {
    await $("nav [data-section=notes]").click();
    await $(".row[data-id=n5]").click();
    const body = $(".detail .card-body");
    await browser.waitUntil(async () => (await body.getText()).includes("<img"), { timeout: 10_000, timeoutMsg: "note not shown" });
    expect(await $$("img").length).toBe(0);
    expect(await browser.getTitle()).not.toBe("pwned");
  });
});
