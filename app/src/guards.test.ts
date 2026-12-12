// Safety guards that every later task must keep green (plan Review Focus 1, Global Constraints, ruling R1).
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { h } from "./dom";
import { CHANGE, CONTRACT, READ } from "./contract";

const here = (rel: string): string => fileURLToPath(new URL(rel, import.meta.url));
const SRC = here(".");
const files = (d: string): string[] =>
  readdirSync(d, { withFileTypes: true }).flatMap(e => (e.isDirectory() ? files(join(d, e.name)) : [join(d, e.name)]));

test("no_html_sinks_in_src", () => { // Review Focus 1
  const sources = files(SRC).filter(f => /\.ts$/.test(f) && !f.endsWith(".test.ts"));
  expect(sources.length).toBeGreaterThan(0);
  for (const f of sources)
    expect(readFileSync(f, "utf8")).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|\beval\(|new Function\(/);
});

// Global Constraints, verbatim: nothing leaves the computer, no inline or eval'd script, no plugins, no framing.
const CSP = "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; " +
  "connect-src ipc: http://ipc.localhost; object-src 'none'; base-uri 'none'; frame-ancestors 'none'";

test("csp_is_strict", () => {
  const c = JSON.parse(readFileSync(here("../src-tauri/tauri.conf.json"), "utf8")).app.security.csp as string;
  expect(c).toBe(CSP);
  expect(c).not.toMatch(/unsafe-(inline|eval)|https?:\/\/(?!ipc\.localhost)/);
});

// No core:default: in tauri 2.13 it lets page script make trays, set the tray title and menu (fake the count Rust
// owns), pop up menus, emit events to Rust, load images from any disk path and resolve home folders. The app's own
// #[tauri::command]s need no core permission. A later task that needs one adds that exact id here and in main.json.
// Task 5: listen/unlisten only, so the page can hear the events Rust emits to it ("counts" every poll, "navigate"
// from the tray menu). Not emit/emit-to: page script cannot send events to Rust or to other windows.
const WEB_VIEW_PERMISSIONS: string[] = ["core:event:allow-listen", "core:event:allow-unlisten"];

test("web_view_gets_no_plugin_permissions", () => {
  const cap = JSON.parse(readFileSync(here("../src-tauri/capabilities/main.json"), "utf8"));
  expect(Object.keys(cap).sort()).toEqual(["identifier", "permissions", "windows"]);
  expect(cap.identifier).toBe("main");
  expect(cap.windows).toEqual(["main"]);
  expect(cap.permissions).toEqual(WEB_VIEW_PERMISSIONS);
  expect(readdirSync(here("../src-tauri/capabilities"))).toEqual(["main.json"]);
});

test("h_sets_text_never_markup", () => {
  const el = h("div", {}, "<b>x</b>");
  expect(el.textContent).toBe("<b>x</b>");
  expect(el.children.length).toBe(0);
});

test("h_refuses_on_attributes_outside_the_on_map", () => {
  expect(() => h("button", { onclick: "alert(1)" })).toThrow();
  expect(() => h("img", { ONERROR: "alert(1)" })).toThrow();
  let clicked = 0;
  const b = h("button", { "on:click": () => { clicked++; } }, "ok");
  b.click();
  expect(clicked).toBe(1);
  expect(b.getAttribute("on:click")).toBeNull();
});

test("h_sets_plain_and_boolean_attributes_and_skips_null_children", () => {
  const el = h("input", { type: "checkbox", disabled: true, hidden: false });
  expect(el.getAttribute("type")).toBe("checkbox");
  expect(el.hasAttribute("disabled")).toBe(true);
  expect(el.hasAttribute("hidden")).toBe(false);
  const p = h("p", {}, "a", null, h("span", {}, "b"));
  expect(p.textContent).toBe("ab");
  expect(p.children.length).toBe(1);
});

// R1: one source of truth. keepsake's mapp.py owns the command lists; the app's copies must equal them.
const mapp = readFileSync(here("../../mapp.py"), "utf8");
const pyTuple = (name: string): string[] => {
  const m = mapp.match(new RegExp(`^${name} = \\(([^)]*)\\)`, "m"));
  if (!m) throw new Error(`mapp.py has no ${name} tuple`);
  return [...m[1].matchAll(/"([^"]+)"/g)].map(x => x[1]);
};

test("contract_lists_match_plan_1", () => {
  expect(CONTRACT).toBe(1);
  expect(mapp).toMatch(new RegExp(`^CONTRACT = ${CONTRACT}$`, "m"));
  expect(CHANGE).toContain("inbox-keep");
  expect([...READ]).toEqual(pyTuple("READ"));
  expect([...CHANGE]).toEqual(pyTuple("CHANGE"));
});
