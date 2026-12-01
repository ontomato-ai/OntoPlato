// Print an action's files (or a specific file) with line numbers.
import { api } from "./e2e-client.mjs";

const id = process.argv[2];
const focus = Number(process.argv[3] ?? 0);
const targetFile = process.argv[4] ?? null;
if (!id) {
  console.error("usage: node e2e-action-code.mjs <actionId> [focusLine] [filePath]");
  process.exit(1);
}

const action = await api("/action/queryById", { id }, "test");
const files = Array.isArray(action.function?.files) ? action.function.files : [];
if (files.length === 0) {
  console.log("no files; codeSegments:", JSON.stringify(action.codeSegments ?? []).slice(0, 400));
  process.exit(0);
}

const selected = targetFile ? files.filter((f) => f.path === targetFile) : files;
for (const file of selected) {
  console.log(`=== ${file.path} ===`);
  const lines = String(file.content ?? "").split("\n");
  lines.forEach((line, index) => {
    const n = index + 1;
    const mark = focus && Math.abs(n - focus) <= 8 ? ">>" : "  ";
    console.log(`${mark} ${String(n).padStart(3)} | ${line}`);
  });
}
