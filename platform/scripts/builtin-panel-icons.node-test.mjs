import assert from "node:assert/strict";
import test from "node:test";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { builtinPanelIconReport } from "../../ontomato/scripts/builtin-panel-icons.mjs";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PUBLIC_ROOT = resolve(ROOT, "../ontomato");
const { hasAppIcon } = await import(pathToFileURL(join(PUBLIC_ROOT, "packages/platform-shell/src/icons.ts")).href);

test("every enterprise builtin panel static icon is in the platform icon set", () => {
  const report = builtinPanelIconReport({
    root: ROOT,
    hasAppIcon,
  });
  assert.ok(report.panels > 0, "expected enterprise builtin panels to be scanned");
  assert.deepEqual(report.violations, []);
});
