// `keepsake-app --self-test` of an `e2e` build against the fake keepsake (every system; on macOS this stands in for
// the WebDriver smoke, which macOS cannot run). Checks the printed JSON and that the fake got version then counts.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { appBinary, fakeEnv } from "./fake-env.mjs";

const dir = mkdtempSync(join(tmpdir(), "keepsake-selftest-"));
const logPath = join(dir, "requests.jsonl");
try {
  const out = execFileSync(appBinary(), ["--self-test"], { env: { ...process.env, ...fakeEnv(logPath) }, encoding: "utf8", timeout: 60_000 });
  const v = JSON.parse(out.trim().split("\n").pop());
  const cmds = readFileSync(logPath, "utf8").split("\n").filter(Boolean).map(l => JSON.parse(l).cmd);
  const fail = [];
  if (v.keepsake !== "0.0.0-fake") fail.push(`keepsake ${v.keepsake}, want 0.0.0-fake`);
  if (v.contract !== 1) fail.push(`contract ${v.contract}`);
  if (v.counts?.rules !== 2 || v.counts?.inbox !== 1 || v.counts?.notes !== 3) fail.push(`counts ${JSON.stringify(v.counts)}`);
  if (cmds.join(",") !== "version,version,counts") fail.push(`requests ${cmds.join(",")}, want version (find), version, counts`);
  if (fail.length) { console.error("self-test FAILED:", fail.join("; "), "\n", out); process.exitCode = 1; }
  else console.log("self-test ok:", JSON.stringify(v));
} finally {
  rmSync(dir, { recursive: true, force: true });
}
