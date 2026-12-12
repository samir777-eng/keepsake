// The read path from the web view to Rust's `read` command (Task 3). IPC is mocked: no Rust, no keepsake.
import { clearMocks, mockIPC } from "@tauri-apps/api/mocks";
import { readFileSync } from "node:fs";
import { fileURLToPath, URL as NodeURL } from "node:url";
import { act, KEEPSAKE_CODES, KeepsakeError, read, whereIsKeepsake } from "./api";
import type { ChangeCommand, ReadCommand } from "./contract";

afterEach(() => clearMocks());

test("read_passes_command_and_args", async () => {
  const seen: unknown[] = [];
  mockIPC((cmd, a) => { seen.push([cmd, a]); return { items: [] }; });
  await read("rules");
  expect(seen[0]).toEqual(["read", { cmd: "rules", args: {} }]);
});

test("read_passes_given_args_and_returns_data", async () => {
  const seen: unknown[] = [];
  mockIPC((cmd, a) => { seen.push([cmd, a]); return { mode: "text", ids: ["n1"] }; });
  const data = await read("search", { q: "ledger" });
  expect(seen).toEqual([["read", { cmd: "search", args: { q: "ledger" } }]]);
  expect(data).toEqual({ mode: "text", ids: ["n1"] });
});

test("read_passes_preview_action", async () => { // R6: mapp's preview needs args.action
  const seen: unknown[] = [];
  mockIPC((cmd, a) => { seen.push([cmd, a]); return { count: 1, reason: "Approve 1 rule: x" }; });
  await read("preview", { action: "approve", items: [{ id: "a", sha: "s" }] });
  expect(seen[0]).toEqual(["read", { cmd: "preview", args: { action: "approve", items: [{ id: "a", sha: "s" }] } }]);
});

test("read_maps_errors_to_KeepsakeError", async () => {
  mockIPC(() => { throw { code: "inside_claude_code", message: "m", source: "keepsake" }; });
  const err = await read("rules").catch(e => e);
  expect(err).toBeInstanceOf(KeepsakeError);
  expect(err).toBeInstanceOf(Error);
  expect(err).toMatchObject({ code: "inside_claude_code", message: "m", source: "keepsake" });
});

test("keepsake_and_app_bad_request_stay_distinguishable", async () => {
  mockIPC(() => { throw { code: "bad_request", message: "from keepsake", source: "keepsake" }; });
  await expect(read("rules")).rejects.toMatchObject({ code: "bad_request", source: "keepsake" });
  mockIPC(() => { throw { code: "bad_request", message: "args must be an object", source: "app" }; });
  await expect(read("rules")).rejects.toMatchObject({ code: "bad_request", source: "app" });
});

test("app_codes_pass_through", async () => {
  for (const code of ["not_found_keepsake", "timeout", "bad_output", "spawn", "not_allowed", "contract", "autostart", "busy"]) {
    mockIPC(() => { throw { code, message: "x", source: "app" }; });
    await expect(read("counts")).rejects.toMatchObject({ code, source: "app" });
  }
});

test("unknown_rejection_shapes_become_bad_output", async () => {
  for (const thrown of ["a plain string", null, { code: 7 }, { code: "made_up_code", message: "x", source: "app" },
    { code: "timeout", message: "x" }, { code: "not_found_keepsake", message: "x", source: "keepsake" },
    { code: "made_up_code", message: "x", source: "keepsake" }]) {
    mockIPC(() => { throw thrown; });
    const err = await read("counts").catch(e => e);
    expect(err).toBeInstanceOf(KeepsakeError);
    expect(err).toMatchObject({ code: "bad_output", source: "app" });
  }
});

test("read_refuses_change_names_without_ipc", async () => {
  let calls = 0;
  mockIPC(() => { calls++; return {}; });
  await expect(read("approve" as ReadCommand)).rejects.toMatchObject({ code: "not_allowed", source: "app" });
  expect(calls).toBe(0);
});

test("where_is_keepsake_calls_its_command", async () => {
  const seen: unknown[] = [];
  mockIPC((cmd, a) => { seen.push([cmd, a]); return { looked: ["/x/mind.py"], code: "not_found_keepsake", message: "m" }; });
  const w = await whereIsKeepsake();
  expect(seen).toEqual([["where_is_keepsake", {}]]);
  expect(w).toEqual({ looked: ["/x/mind.py"], code: "not_found_keepsake", message: "m" });
});

test("keepsake_codes_equal_mapp_errors", () => { // R2: the closed set, from keepsake's own source
  const mapp = readFileSync(fileURLToPath(new NodeURL("../../mapp.py", import.meta.url)), "utf8");
  const m = mapp.match(/^ERRORS = frozenset\(\{([^}]*)\}\)/m);
  expect(m).not.toBeNull();
  const errors = [...m![1].matchAll(/"([^"]+)"/g)].map(x => x[1]).sort();
  expect(errors.length).toBe(19); // Plan 1 Task 11 added policy_changed
  expect([...KEEPSAKE_CODES].sort()).toEqual(errors);
});

test("read_types_require_args_where_mapp_does", () => { // compile-time only: tsc checks the expect-errors
  const never = (): void => {
    // @ts-expect-error search needs {q}
    void read("search");
    // @ts-expect-error preview needs an action (R6)
    void read("preview", { items: [{ id: "a", sha: "s" }] });
    // @ts-expect-error rules takes no args
    void read("rules", { q: "x" });
  };
  expect(typeof never).toBe("function");
});

// ---- act (Task 4): changes go to Rust's `act`, which owns the confirmation. The web view never sends a method.

test("act_passes_command_and_args_only", async () => {
  const seen: unknown[] = [];
  mockIPC((cmd, a) => { seen.push([cmd, a]); return { done: { approved: ["feedback/a"] } }; });
  const r = await act("approve", { items: [{ id: "feedback/a", sha: "s" }] });
  expect(seen).toEqual([["act", { cmd: "approve", args: { items: [{ id: "feedback/a", sha: "s" }] } }]]);
  expect(r).toEqual({ done: { approved: ["feedback/a"] } });
});

test("act_reports_a_cancel", async () => {
  mockIPC(() => ({ cancelled: true }));
  expect(await act("inbox-keep", { ids: ["c1"] })).toEqual({ cancelled: true });
});

test("act_refuses_read_names_without_ipc", async () => {
  let calls = 0;
  mockIPC(() => { calls++; return {}; });
  await expect(act("rules" as ChangeCommand, {} as never)).rejects.toMatchObject({ code: "not_allowed", source: "app" });
  expect(calls).toBe(0);
});

test("act_never_sends_a_confirmed_method", async () => { // Review Focus 1: refused before IPC, Rust refuses too
  let calls = 0;
  mockIPC(() => { calls++; return { done: {} }; });
  const forged = { items: [{ id: "a", sha: "s" }], confirmed: { method: "in_app" } };
  await expect(act("approve", forged as never)).rejects.toMatchObject({ code: "bad_request", source: "app" });
  expect(calls).toBe(0);
});

test("act_maps_errors_like_read", async () => {
  mockIPC(() => { throw { code: "note_changed", message: "look again", source: "keepsake" }; });
  await expect(act("reject", { items: [{ id: "a", sha: "s" }] }))
    .rejects.toMatchObject({ code: "note_changed", message: "look again", source: "keepsake" });
});

test("act_unknown_answer_shapes_are_bad_output", async () => {
  for (const answer of [null, {}, { cancelled: false }, { done: undefined }, "done", [1]]) {
    mockIPC(() => answer);
    await expect(act("delete", { id: "a", sha: "s" })).rejects.toMatchObject({ code: "bad_output", source: "app" });
  }
});

test("act_types_follow_mapp", () => { // compile-time only: tsc checks the expect-errors
  const never = (): void => {
    // @ts-expect-error approve needs items
    void act("approve", { ids: ["c1"] });
    // @ts-expect-error a read command is not a change
    void act("rules", {});
    // @ts-expect-error edit needs id, sha and the whole text
    void act("edit", { id: "a", sha: "s" });
    // @ts-expect-error the web view cannot name a method
    void act("delete", { id: "a", sha: "s", confirmed: { method: "in_app" } });
  };
  expect(typeof never).toBe("function");
});
