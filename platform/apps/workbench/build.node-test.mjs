// The private workbench entry's delivery identity; build mechanics are covered by
// the public builder's fake-Docker tests. Nothing here runs Docker.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildInfoSources, sampleSources } from "../../../ontomato/scripts/build-support.mjs";
import { app } from "./build.mjs";
import { workbenchBrowserPlugins } from "./node_modules/@ontomato/apps-sdk/workbench-web-plugins.mjs";

const ENTRY = fileURLToPath(new URL("./build.mjs", import.meta.url));
const REPO = resolve(dirname(ENTRY), "../..");

test("the enterprise entry builds from both checkouts", () => {
  const roots = app.sources.map((source) => source.root);
  assert.ok(roots.includes(REPO), "the enterprise checkout is one of the sources");
  assert.ok(
    roots.includes(resolve(REPO, "../ontomato")),
    "the public checkout is one of the sources"
  );
});

test("the entry runs only when executed and answers help without building", () => {
  const help = spawnSync(process.execPath, [ENTRY, "--help"], { encoding: "utf8" });
  assert.equal(help.status, 0);
  assert.match(help.stdout, /--arch/);
  const bad = spawnSync(process.execPath, [ENTRY, "all", "--arch", "arm64"], { encoding: "utf8" });
  assert.equal(bad.status, 1);
  assert.match(bad.stderr, /^\[build\] Unknown argument: all/);
  const missing = spawnSync(process.execPath, [ENTRY], { encoding: "utf8" });
  assert.equal(missing.status, 1);
  assert.match(missing.stderr, /^\[build\] Required --arch/);
});
test("enterprise web consumes the shared browser plugin chain", async () => {
  const config = readFileSync(new URL("./web/vite.config.ts", import.meta.url), "utf8");
  assert.equal(config.includes("workbenchBrowserPlugins"), true);
  const edition = fileURLToPath(new URL("./web/src/sdk-edition.ts", import.meta.url));
  const plugins = (await workbenchBrowserPlugins(edition)).flat(Infinity);
  assert.ok(plugins.some((plugin) => plugin?.name === "vite-plugin-static-copy:build"));
});

test("monorepo workbench build reports a single ontoplato source revision", () => {
  const head = execFileSync("git", ["-C", app.repoRoot, "rev-parse", "HEAD"], {
    encoding: "utf8",
  }).trim();
  const sources = buildInfoSources(sampleSources(app), {
    monorepoId: app.buildSourceId,
  });
  assert.deepEqual(sources, [{ id: "ontoplato", revision: head }]);
});
