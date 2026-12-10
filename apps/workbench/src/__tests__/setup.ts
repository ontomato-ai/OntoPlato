import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll } from "vitest";
import { overrideContentPaths } from "@ontomato/workbench-server/content/layout";

// Isolate runtime data written by shared route tests to a per-worker temp directory.
const runtimeRoot = fs.mkdtempSync(path.join(os.tmpdir(), "workbench-test-"));
overrideContentPaths({ runtimeRoot });

afterAll(() => {
  overrideContentPaths(null);
  fs.rmSync(runtimeRoot, { recursive: true, force: true });
});
