#!/usr/bin/env node
// 跨平台调用 sync_web_page.py --check：Windows 下通常只有 python / py，
// 直接写死 python3 会以 9009 退出。优先尊重 PYTHON 环境变量。
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const script = path.join(root, "scripts", "sync_web_page.py");
const candidates = process.env.PYTHON
  ? [process.env.PYTHON]
  : process.platform === "win32"
    ? ["python", "py"]
    : ["python3", "python"];

for (const cmd of candidates) {
  const args = cmd === "py" ? ["-3", script, "--check"] : [script, "--check"];
  const result = spawnSync(cmd, args, { cwd: root, stdio: "inherit" });
  if (result.error && result.error.code === "ENOENT") continue;
  process.exit(result.status ?? 1);
}
console.error("未找到可用的 Python 解释器，请设置 PYTHON 环境变量");
process.exit(1);
