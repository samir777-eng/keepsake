// The environment that points an `e2e` build of the app at the fake keepsake (shared by wdio.conf.ts and
// self-test.mjs). KEEPSAKE_PYTHON must be an absolute path (the app checks the file exists), so the python on PATH
// is asked for its own sys.executable.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { join, resolve } from "node:path";

const here = fileURLToPath(new URL(".", import.meta.url));
const app = resolve(here, "..", "..");

function python() {
  if (process.env.KEEPSAKE_PYTHON) return process.env.KEEPSAKE_PYTHON;
  for (const name of process.platform === "win32" ? ["python", "py"] : ["python3", "python"]) {
    try {
      return execFileSync(name, ["-c", "import sys; print(sys.executable)"], { encoding: "utf8" }).trim();
    } catch { /* try the next name */ }
  }
  throw new Error("the e2e smoke needs python3 on PATH (or KEEPSAKE_PYTHON)");
}

/** KEEPSAKE_MIND / KEEPSAKE_PYTHON for the fake, plus its fixture folder and request log. */
export function fakeEnv(logPath) {
  return {
    KEEPSAKE_MIND: join(app, "tests", "fixtures", "fake_mind.py"),
    KEEPSAKE_PYTHON: python(),
    FAKE_MIND_FIXTURES: join(here, "fixtures"),
    FAKE_MIND_LOG: logPath,
  };
}

/** The debug build `npx tauri build --debug --no-bundle --features e2e` makes. */
export function appBinary() {
  const exe = process.platform === "win32" ? "keepsake-app.exe" : "keepsake-app";
  return join(app, "src-tauri", "target", "debug", exe);
}
