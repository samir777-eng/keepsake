// WebdriverIO through tauri-driver (Windows: Edge WebDriver; Linux: WebKitWebDriver under xvfb-run). macOS has no
// WebDriver for its web view, so on macOS CI runs `npm run self-test` (tests/e2e/self-test.mjs) and Vitest instead.
//
// Build first, from app/: `npx tauri build --debug --no-bundle --features e2e` (a debug build with the page inside;
// never a release build). Then `npm run e2e`. tauri-driver must be on PATH or in ~/.cargo/bin
// (`cargo install tauri-driver --locked --version 2.2.0`).
//
// keepsake is ONLY app/tests/fixtures/fake_mind.py (KEEPSAKE_MIND), answering from tests/e2e/fixtures first; every
// request it gets is written to FAKE_MIND_LOG, which the spec reads.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { fakeEnv, appBinary } from "./fake-env.mjs";

const here = fileURLToPath(new URL(".", import.meta.url));

// Set once in the launcher; the worker inherits it (so both read the same log file).
if (!process.env.FAKE_MIND_LOG) process.env.FAKE_MIND_LOG = join(mkdtempSync(join(tmpdir(), "keepsake-e2e-")), "requests.jsonl");
Object.assign(process.env, fakeEnv(process.env.FAKE_MIND_LOG));

const application = appBinary();
let driver: ChildProcess | undefined;
let stopping = false;

function stopDriver(): void {
  stopping = true;
  driver?.kill();
}

export const config: WebdriverIO.Config = {
  runner: "local",
  hostname: "127.0.0.1",
  port: 4444,
  specs: [resolve(here, "smoke.e2e.ts")],
  maxInstances: 1,
  capabilities: [{ maxInstances: 1, browserName: "wry", "tauri:options": { application } } as WebdriverIO.Capabilities],
  logLevel: "warn",
  reporters: ["spec"],
  framework: "mocha",
  mochaOpts: { ui: "bdd", timeout: 120_000 },
  waitforTimeout: 10_000,

  onPrepare() {
    if (!existsSync(application)) {
      throw new Error(`no app at ${application}: run \`npx tauri build --debug --no-bundle --features e2e\` first`);
    }
    // The binary must answer from the fake before any session starts: `--self-test` with the fake's environment has
    // to report the fake's version, so a build that would reach anything else never gets driven. WebdriverIO only
    // logs an error thrown here and goes on, so a refusal exits the launcher, and the worker checks the flag too.
    const refuse = (why: string): never => {
      console.error(`e2e: ${why}; refusing to run the smoke`);
      process.exit(1);
    };
    let keepsake: unknown;
    try {
      const out = execFileSync(application, ["--self-test"], { env: process.env, encoding: "utf8", timeout: 60_000 });
      keepsake = (JSON.parse(out.trim().split("\n").pop() ?? "{}") as { keepsake?: unknown }).keepsake;
    } catch (e) {
      refuse(`--self-test of ${application} failed (${String(e)})`);
    }
    if (keepsake !== "0.0.0-fake") refuse(`${application} answered keepsake ${JSON.stringify(keepsake)}, not the fake 0.0.0-fake`);
    process.env.KEEPSAKE_E2E_FAKE_CHECKED = "1"; // the workers start after this, with this environment
    writeFileSync(process.env.FAKE_MIND_LOG!, ""); // a fresh log for this run (the self-test's requests dropped)
  },

  beforeSession() {
    if (process.env.KEEPSAKE_E2E_FAKE_CHECKED !== "1") {
      console.error("e2e: the launcher did not confirm the app answers from the fake; refusing to start a session");
      process.exit(1);
    }
    const name = process.platform === "win32" ? "tauri-driver.exe" : "tauri-driver";
    const cargo = join(homedir(), ".cargo", "bin", name);
    // the app inherits this environment through tauri-driver and the native driver
    driver = spawn(existsSync(cargo) ? cargo : "tauri-driver", [], { stdio: [null, process.stdout, process.stderr], env: process.env });
    driver.on("error", e => { console.error("tauri-driver:", e); process.exit(1); });
    driver.on("exit", code => { if (!stopping) { console.error("tauri-driver exited:", code); process.exit(1); } });
  },

  afterSession() {
    stopDriver();
  },
};

for (const sig of ["exit", "SIGINT", "SIGTERM"] as const) process.on(sig, stopDriver);
