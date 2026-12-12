// CI diagnostics after a failed WebDriver smoke: start the `e2e` build directly (no WebDriver) against the fake
// keepsake, as tauri-driver's native driver would, and print what it writes and whether it stays up. A crash or exit
// at start shows here with its output, which the native drivers do not pass on.
//
// keepsake is ONLY the fake: like wdio.conf.ts, the binary must first answer `--self-test` with the fake's version,
// or nothing is started.
import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { appBinary, fakeEnv } from "./fake-env.mjs";

const SECONDS = 20;
const dir = mkdtempSync(join(tmpdir(), "keepsake-launch-"));
// TAURI_WEBVIEW_AUTOMATION as tauri-driver sets it for the native driver (and so for the app).
const env = { ...process.env, ...fakeEnv(join(dir, "requests.jsonl")), TAURI_WEBVIEW_AUTOMATION: "true" };
const application = appBinary();

let keepsake;
try {
  const out = execFileSync(application, ["--self-test"], { env, encoding: "utf8", timeout: 60_000 });
  keepsake = JSON.parse(out.trim().split("\n").pop() ?? "{}").keepsake;
} catch (e) {
  console.error(`launch-check: --self-test of ${application} failed (${String(e)})`);
}
if (keepsake !== "0.0.0-fake") {
  console.error(`launch-check: ${application} did not answer from the fake (${JSON.stringify(keepsake)}); not starting it`);
  rmSync(dir, { recursive: true, force: true });
  process.exit(1);
}

console.log(`launch-check: starting ${application} for ${SECONDS} s`);
const child = spawn(application, [], { env, stdio: ["ignore", "pipe", "pipe"] });
child.stdout.on("data", d => process.stdout.write(`[app stdout] ${d}`));
child.stderr.on("data", d => process.stderr.write(`[app stderr] ${d}`));
let exited = false;
child.on("exit", (code, signal) => {
  exited = true;
  console.error(`launch-check: the app exited by itself (code ${code}, signal ${signal}). A quick code 0 can mean a`
    + " running instance took over (single instance).");
  rmSync(dir, { recursive: true, force: true });
  process.exit(1);
});
child.on("error", e => {
  console.error("launch-check: could not start the app:", e);
  process.exit(1);
});
setTimeout(() => {
  if (exited) return;
  console.log(`launch-check: the app was still running after ${SECONDS} s; stopping it`);
  child.removeAllListeners("exit");
  child.kill();
  rmSync(dir, { recursive: true, force: true });
}, SECONDS * 1000);
