// The web view's only way to read from keepsake: Rust's `read` command (commands.rs), which runs `mind app`.
// Changes go through Rust's `act`, which owns the confirmation (gate/mod.rs). Error messages are plain text: show them only through text nodes (dom.ts h()).
import { invoke } from "@tauri-apps/api/core";
import { CHANGE, READ } from "./contract";
import type { AppErrorCode, ArgsOf, ChangeCommand, DataOf, ErrorCode, ReadCommand } from "./contract";

export type ErrorSource = "keepsake" | "app";

export const KEEPSAKE_CODES: readonly string[] = [
  "bad_request", "unknown_command", "contract", "inside_claude_code", "gate_required", "not_found", "not_waiting",
  "note_changed", "too_many", "duplicate", "alone", "too_long", "busy", "ledger", "needs_user", "scope_unknown",
  "not_pending", "policy_changed", "refused",
] satisfies readonly ErrorCode[];
const APP_CODES: readonly string[] = [
  "not_found_keepsake", "timeout", "bad_output", "spawn", "not_allowed", "bad_request", "autostart", "busy",
] satisfies readonly AppErrorCode[];
/** Every code the app itself says (source "app"). Rust's discovery also says "contract" when the keepsake it found
 *  speaks another contract; `busy` is Rust's change lock (one change at a time, never queued). */
export const APP_SAYS: readonly string[] = [...APP_CODES, "contract"];

/** A failed call. `source` tells keepsake's refusal ("keepsake") from the app's own failure ("app"), so the two
 *  `bad_request`s stay apart. `message` is text from keepsake or Rust, never markup. */
export class KeepsakeError extends Error {
  constructor(readonly code: ErrorCode | AppErrorCode, message: string, readonly source: ErrorSource) {
    super(message);
    this.name = "KeepsakeError";
  }
}

/** Rust's UiError {code, message, source} -> KeepsakeError; any other shape is the app's bad_output. */
function toError(e: unknown): KeepsakeError {
  if (typeof e === "object" && e !== null) {
    const { code, message, source } = e as Record<string, unknown>;
    const msg = typeof message === "string" ? message : "";
    if (source === "keepsake" && typeof code === "string" && KEEPSAKE_CODES.includes(code))
      return new KeepsakeError(code as ErrorCode, msg, "keepsake");
    if (source === "app" && typeof code === "string" && APP_SAYS.includes(code))
      return new KeepsakeError(code as AppErrorCode | "contract", msg, "app");
  }
  return new KeepsakeError("bad_output", "the app could not understand the answer", "app");
}

type ArgsParam<C extends ReadCommand> = {} extends ArgsOf<C> ? [args?: ArgsOf<C>] : [args: ArgsOf<C>];

/** Read one thing from keepsake. Only READ names are sent; anything else rejects with not_allowed, no IPC. */
export async function read<C extends ReadCommand>(cmd: C, ...[args]: ArgsParam<C>): Promise<DataOf<C>> {
  if (!(READ as readonly string[]).includes(cmd))
    throw new KeepsakeError("not_allowed", "the app may only read through this command", "app");
  try {
    return await invoke<DataOf<C>>("read", { cmd, args: args ?? {} });
  } catch (e) {
    throw toError(e);
  }
}

export type WhereIs =
  | { python: string; mind: string; version: string }
  | { looked: string[]; code: string; message: string };

/** Which keepsake the app uses, or where it looked (Settings, the "Install keepsake" empty state). */
export async function whereIsKeepsake(): Promise<WhereIs> {
  try {
    return await invoke<WhereIs>("where_is_keepsake");
  } catch (e) {
    throw toError(e);
  }
}

/** Settings' "Look again": Rust forgets the keepsake it knows (or the failure it remembers) and searches now. */
export async function lookAgain(): Promise<WhereIs> {
  try {
    return await invoke<WhereIs>("look_again");
  } catch (e) {
    throw toError(e);
  }
}

/** Whether the app starts at login (kept by the OS; Rust's own command, no plugin permission in the web view). */
export async function startAtLogin(): Promise<boolean> {
  try {
    return await invoke<boolean>("start_at_login");
  } catch (e) {
    throw toError(e);
  }
}

/** Turn start at login on or off at once (ruling R14: no confirm); answers the state after the change. */
export async function setStartAtLogin(on: boolean): Promise<boolean> {
  try {
    return await invoke<boolean>("set_start_at_login", { on });
  } catch (e) {
    throw toError(e);
  }
}

export type ActResult<C extends ChangeCommand> = { done: DataOf<C> } | { cancelled: true };

/** True when `v` has a key named `confirmed` at any depth (Rust refuses it too: commands.rs check_act). */
function hasConfirmed(v: unknown): boolean {
  if (Array.isArray(v)) return v.some(hasConfirmed);
  if (typeof v === "object" && v !== null)
    return Object.entries(v).some(([k, x]) => k === "confirmed" || hasConfirmed(x));
  return false;
}

/** Make one change. The web view names the change and its args; Rust decides how the person confirms it (Touch ID /
 *  Windows Hello / password / keepsake's own dialog for strong changes, nothing more for the rest: the card confirm
 *  is the view's job and comes BEFORE this call). `{cancelled: true}` = the person said no at the gate, nothing
 *  changed. After ANY rejection reload the lists: a group change may have stopped part way ("k of n ..."). */
export async function act<C extends ChangeCommand>(cmd: C, args: ArgsOf<C>): Promise<ActResult<C>> {
  if (!(CHANGE as readonly string[]).includes(cmd))
    throw new KeepsakeError("not_allowed", "the app may only change through this command", "app");
  if (hasConfirmed(args))
    throw new KeepsakeError("bad_request", "the app decides how a change is confirmed", "app");
  let res: unknown;
  try {
    res = await invoke<unknown>("act", { cmd, args });
  } catch (e) {
    throw toError(e);
  }
  if (typeof res === "object" && res !== null && !Array.isArray(res)) {
    const r = res as Record<string, unknown>;
    if (r.cancelled === true) return { cancelled: true };
    if ("done" in r && r.done !== undefined) return { done: r.done as DataOf<C> };
  }
  throw new KeepsakeError("bad_output", "the app could not understand the answer", "app");
}
