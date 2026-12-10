import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  APPLICATION_ICONS_CATALOG_PATH,
  APPLICATION_ICONS_CATALOG_RELATIVE_PATH,
} from "./generate-application-icons-catalog.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "../..");
const TSX_LOADER = join(REPO_ROOT, "packages/contracts/node_modules/tsx/dist/loader.mjs");
const GENERATOR_SCRIPT = join(HERE, "generate-application-icons-catalog.mjs");

function runGenerator(args = []) {
  return execFileSync(process.execPath, ["--import", TSX_LOADER, GENERATOR_SCRIPT, ...args], {
    cwd: REPO_ROOT,
    encoding: "utf8",
  });
}

test("application-icons.generated.json matches packages/contracts/src/application-icons.ts byte-for-byte", () => {
  assert.equal(
    existsSync(APPLICATION_ICONS_CATALOG_PATH),
    true,
    `Expected generated catalog at ${APPLICATION_ICONS_CATALOG_RELATIVE_PATH}`,
  );
  const onDisk = readFileSync(APPLICATION_ICONS_CATALOG_PATH, "utf8");
  const freshlyGenerated = runGenerator(["--stdout"]);
  assert.equal(
    onDisk,
    freshlyGenerated,
    `Catalog drift detected in ${APPLICATION_ICONS_CATALOG_RELATIVE_PATH}; run 'pnpm build:application-icons'`,
  );
  assert.doesNotThrow(() => runGenerator(["--check"]));
});

test("application-icons.generated.json has unique non-empty icon keys", () => {
  const catalog = JSON.parse(readFileSync(APPLICATION_ICONS_CATALOG_PATH, "utf8"));
  assert.equal(catalog.schemaVersion, 1);
  assert.ok(Array.isArray(catalog.icons) && catalog.icons.length > 0);
  const seen = new Set();
  for (const icon of catalog.icons) {
    assert.equal(typeof icon, "string");
    assert.ok(icon.trim().length > 0);
    assert.equal(seen.has(icon), false, `Duplicate icon key '${icon}'`);
    seen.add(icon);
  }
});
