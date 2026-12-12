// keepsake's `mind app` JSON contract v1 (mapp.py). The lists must equal mapp.py's READ and CHANGE (guards.test.ts).

export const CONTRACT = 1;

export const READ = ["version", "counts", "rules", "changed", "inbox", "notes", "search", "note", "preview", "settings", "health"] as const;
export const CHANGE = ["approve", "reject", "inbox-keep", "inbox-drop", "undo", "edit", "delete", "settings-set", "fix"] as const;

export type ReadCommand = (typeof READ)[number];
export type ChangeCommand = (typeof CHANGE)[number];

/** mapp.ERRORS verbatim: keepsake's closed set of refusal codes (ruling R2). */
export type ErrorCode =
  | "bad_request" | "unknown_command" | "contract" | "inside_claude_code" | "gate_required" | "not_found"
  | "not_waiting" | "note_changed" | "too_many" | "duplicate" | "alone" | "too_long" | "busy" | "ledger"
  | "needs_user" | "scope_unknown" | "not_pending" | "policy_changed" | "refused";

/** Codes the app itself raises when keepsake could not answer (ruling R2). */
export type AppErrorCode =
  | "not_found_keepsake" | "timeout" | "bad_output" | "spawn" | "not_allowed" | "bad_request" | "autostart" | "busy";

export type Envelope<T> =
  | { v: 1; ok: true; data: T }
  | { v: 1; ok: false; error: { code: ErrorCode; message: string } };

/** One line drawn by keepsake's display_lines (no \n; characters outside the allow-list shown as <U+XXXX>). */
export type Line = string;

export type DiffRow = { op: "@" | "-" | "+"; text: Line };

export type RuleItem = {
  id: string; n: number; title: Line; project: Line; type: string | null; kind: "new" | "changed";
  modified: string; sha: string; lines: Line[]; diff: DiffRow[] | null;
  alone: null | "too_long" | "injection" | "secret" | "not_utf8" | "hidden" | "too_many";
  why: string | null;
};

/** Plan 1 B26 shape; keepsake does not answer `changed` yet (version.b26 false, ruling R10). */
export type ChangeItem = {
  change: string; id: string | null; title: Line; project: Line; type: string | null; kind: "new" | "changed";
  date: string; sha: string; lines: Line[]; diff: DiffRow[] | null; undoable: boolean;
  why_not: null | "newer_first" | "changed_again" | "undone";
};

export type InboxItem = {
  id: string; op: string | null; type: string | null; scope: Line; claim: Line;
  /** The raw claim (R11): what the editor starts from; never drawn. Absent or null from an older keepsake. */
  claim_text?: string | null;
  quote: Line[]; paragraph: Line[];
  problem: string | null; target: null | { id: string | null; title: Line }; created: string | null;
  age_days: number | null;
};

export type NoteRow = {
  id: string; title: Line; type: string | null; project: Line; description: Line; waiting: boolean; muted: boolean;
  modified: string;
};

export type NoteDetail = {
  id: string; title: Line; type: string | null; project: Line; file: Line; sha: string; lines: Line[];
  waiting: boolean; why: string | null; diff: DiffRow[] | null;
  /** The raw UTF-8 text (R11): what the editor starts from; never drawn. Null when not UTF-8, absent before Task 11. */
  text?: string | null;
  history: { date: string; what: Line; via: string | null }[];
};

export type HealthItem = { level: string | null; text: Line; fix: "reindex" | "migrate" | null };

/** mapp's preview args are the change's args plus `action` (ruling R6). */
export type PreviewArgs =
  | { action: "approve"; items: { id: string; sha: string }[] }
  | { action: "keep"; ids: string[]; edits?: Record<string, string> }
  | { action: "edit"; id: string; sha: string; text: string };

type NoArgs = Record<string, never>;

/** Each READ command's args (mapp.py handlers). */
export type ReadArgs = {
  version: NoArgs; counts: NoArgs; rules: NoArgs; changed: NoArgs; inbox: NoArgs; notes: NoArgs;
  search: { q: string }; note: { id: string }; preview: PreviewArgs; settings: NoArgs; health: NoArgs;
};

/** Each READ command's `data` (mapp.py handlers; `changed` is Plan 1 B26's shape, unanswered while b26 is false). */
export type ReadData = {
  version: { contract: number; keepsake: string; commands: string[]; b26: boolean };
  counts: { rules: number; changed: number; inbox: number; notes: number; ledger: string; policy: string };
  rules: { items: RuleItem[]; ledger: string; max: number };
  changed: { items: ChangeItem[] };
  inbox: { items: InboxItem[]; projects: Line[]; max: number };
  notes: { items: NoteRow[] };
  search: { mode: string; ids: string[] };
  note: NoteDetail;
  /** keep adds `digest`: Rust passes it to inbox-keep unchanged; the web view never sends or reads one. */
  preview: { count: number; reason: string; strong?: boolean; diff?: DiffRow[]; digest?: string };
  /** `approval` is Plan 1 B26's policy (which note types wait); absent or null until keepsake has it (ruling R10). */
  settings: { ui_language: "en" | "ar" | null; app_notifications: boolean; approval?: { wait_for: string[]; name?: string } | null };
  health: { items: HealthItem[]; ollama: "off" | "running" | "not_running"; summary: string };
};

type Item = { id: string; sha: string };

/** Each CHANGE command's args (mapp.py handlers). Never a `confirmed`: Rust alone decides how a change is confirmed. */
export type ChangeArgs = {
  approve: { items: Item[] }; reject: { items: Item[] };
  "inbox-keep": { ids: string[]; edits?: Record<string, string> }; "inbox-drop": { ids: string[] };
  undo: { items: { change: string; sha: string }[] }; // Plan 1 B26 shape; not answered while version.b26 is false
  edit: { id: string; sha: string; text: string }; delete: Item;
  "settings-set": {
    ui_language?: "en" | "ar" | null; app_notifications?: boolean;
    /** Plan 1 B26: alone in its call with `expect_wait_for` = the `settings.approval.wait_for` the window showed
     *  (keepsake answers policy_changed when it moved); a loosening is strong (Rust's gate). */
    approval_wait_for?: string[]; expect_wait_for?: string[];
  };
  fix: { fix: "reindex" | "migrate" };
};

/** Each CHANGE command's `data` (mapp.py handlers). `decision` is keepsake's decision id, opaque to the app. */
export type ChangeData = {
  approve: { approved: string[] };
  reject: { trashed: { id: string; trash: string }[] };
  "inbox-keep": { decision: unknown; saved: { cid: string; id: string | null; title: Line }[]; skipped: string[] };
  "inbox-drop": { decision: unknown; rejected: string[]; skipped: string[] };
  undo: Record<string, unknown>;
  edit: { id: string; sha: string; changed: boolean };
  delete: { trash: string };
  "settings-set": ReadData["settings"];
  fix: { fix: "reindex" | "migrate"; done: true; health: ReadData["health"] };
};

export type ArgsOf<C extends ReadCommand | ChangeCommand> = (ReadArgs & ChangeArgs)[C];
export type DataOf<C extends ReadCommand | ChangeCommand> = (ReadData & ChangeData)[C];
