// Starts the real app for end-to-end tests: a clean data folder, a synthetic
// sheet made in code, and the built frontend served by the backend.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..", "..");
const backend = path.join(root, "backend");
const work = path.join(here, "..", "test-results", "e2e-work");
const python =
  process.env.HWN_PYTHON ??
  path.join(backend, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const port = process.env.E2E_PORT ?? "8799";

rmSync(work, { recursive: true, force: true });
mkdirSync(path.join(work, "data"), { recursive: true });
const sheet = spawnSync(python, ["tests/make_sheet_cli.py", path.join(work, "sheet.png"), "3"], { cwd: backend, stdio: "inherit" });
if (sheet.status !== 0) process.exit(1);
const written = spawnSync(python, ["tests/make_page_cli.py", path.join(work, "notes-page.png")], { cwd: backend, stdio: "inherit" });
if (written.status !== 0) process.exit(1);
const args = ["--no-browser", "--port", port, "--data-dir", path.join(work, "data"), "--idle-exit", "0"];
// HWN_APP_EXE: test the packaged app (it serves its own bundled frontend).
const exe = process.env.HWN_APP_EXE;
let child;
if (exe) {
  child = spawn(exe, args, { stdio: "inherit" });
} else {
  const dist = path.join(here, "..", "dist");
  if (!existsSync(path.join(dist, "index.html"))) {
    console.error("Build the frontend first: npm run build");
    process.exit(1);
  }
  child = spawn(python, ["-m", "handwriting_notes", ...args], {
    cwd: backend,
    env: { ...process.env, HWN_STATIC_DIR: dist, PYTHONUNBUFFERED: "1" },
    stdio: "inherit",
  });
}
const stop = () => child.kill();
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
child.on("exit", (code) => process.exit(code ?? 0));
