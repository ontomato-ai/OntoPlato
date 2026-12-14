import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { listBuiltinPanels } from "../../packages/builtin-panels/index.mjs";
import { describe as describeDataEngineBuild } from "../../apps/data-engine/build.mjs";
import { javaBuiltinApplications } from "./builtin-panels.mjs";
import {
  BUILTIN_CATALOG_PATH,
  BUILTIN_CATALOG_RELATIVE_PATH,
} from "./generate-builtin-product-catalog.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "../..");
const TSX_LOADER = join(REPO_ROOT, "packages/contracts/node_modules/tsx/dist/loader.mjs");
const GENERATOR_SCRIPT = join(HERE, "generate-builtin-product-catalog.mjs");
const BUILTIN_PREFIX = "builtin-product-";

function compareAscii(left, right) {
  return left < right ? -1 : left > right ? 1 : 0;
}

function runGenerator(args = []) {
  return execFileSync(process.execPath, ["--import", TSX_LOADER, GENERATOR_SCRIPT, ...args], {
    cwd: REPO_ROOT,
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
  });
}

test("builtin-product-catalog.generated.json matches live scan byte-for-byte (drift guard)", () => {
  assert.equal(
    existsSync(BUILTIN_CATALOG_PATH),
    true,
    `Expected generated catalog at ${BUILTIN_CATALOG_RELATIVE_PATH}`,
  );
  const onDisk = readFileSync(BUILTIN_CATALOG_PATH, "utf8");
  const freshlyGenerated = runGenerator(["--stdout"]);
  assert.equal(
    onDisk,
    freshlyGenerated,
    `Catalog drift detected in ${BUILTIN_CATALOG_RELATIVE_PATH}; run 'pnpm build:builtin-catalog'`,
  );
  // --check mode must exit 0 cleanly when synchronized.
  assert.doesNotThrow(() => runGenerator(["--check"]));
});

test("builtin catalog covers all shipped panels and projections with unique builtin-product-* IDs and deterministic ordering", () => {
  const catalog = JSON.parse(readFileSync(BUILTIN_CATALOG_PATH, "utf8"));
  assert.equal(catalog.schemaVersion, 2);
  assert.ok(Array.isArray(catalog.items));

  const shippedPanels = listBuiltinPanels();
  const panels = catalog.items.filter((item) => item.kind === "PANEL");
  const projections = catalog.items.filter((item) => item.kind === "PROJECTION");
  const components = catalog.items.filter((item) => item.kind === "COMPONENT");

  assert.equal(panels.length, shippedPanels.length, "Expected one catalog PANEL item per shipped builtin panel");
  assert.equal(panels.length + projections.length + components.length, catalog.items.length);
  assert.ok(projections.length > 0, "Expected expanded builtin projections in catalog");
  assert.ok(components.length > 0, "Expected built-in SDK components in catalog");

  const seenIds = new Set();
  for (let index = 0; index < catalog.items.length; index++) {
    const item = catalog.items[index];
    if (item.kind === "COMPONENT") {
      assert.ok(
        typeof item.id === "string" && item.id.startsWith("@ontomato/sdk:") && item.id.length > "@ontomato/sdk:".length,
        `Expected @ontomato/sdk:* ID, got '${item.id}'`,
      );
    } else {
      assert.ok(
        typeof item.id === "string" && item.id.startsWith(BUILTIN_PREFIX) && item.id.length > BUILTIN_PREFIX.length,
        `Expected builtin-product-* ID, got '${item.id}'`,
      );
    }
    assert.equal(seenIds.has(item.id), false, `Duplicate builtin ID '${item.id}' across catalog items`);
    seenIds.add(item.id);

    if (index > 0) {
      const prev = catalog.items[index - 1];
      const order = compareAscii(prev.kind, item.kind) || compareAscii(prev.id, item.id);
      assert.ok(order < 0, `Catalog items not strictly sorted at '${prev.kind}:${prev.id}' -> '${item.kind}:${item.id}'`);
    }

    for (let edgeIndex = 1; edgeIndex < item.references.length; edgeIndex++) {
      const prev = item.references[edgeIndex - 1];
      const curr = item.references[edgeIndex];
      const edgeOrder = compareAscii(prev.targetKind, curr.targetKind)
        || compareAscii(prev.targetId, curr.targetId)
        || compareAscii(prev.usage, curr.usage);
      assert.ok(
        edgeOrder < 0,
        `References not strictly sorted/deduplicated on ${item.id}`,
      );
    }
  }

  const panelIds = new Set(panels.map((item) => item.id));
  const projectionIds = new Set(projections.map((item) => item.id));
  const componentIds = new Set(components.map((item) => item.id));

  for (const projection of projections) {
    for (const ref of projection.references) {
      if (ref.targetKind === "COMPONENT") {
        assert.ok(
          componentIds.has(ref.targetId),
          `Builtin projection '${projection.id}' references missing SDK component '${ref.targetId}'`,
        );
      }
    }
  }

  for (const panel of panels) {
    assert.equal(typeof panel.template, "boolean");
    for (const ref of panel.references) {
      if (ref.usage === "member.panel") {
        assert.ok(panelIds.has(ref.targetId), `Builtin panel '${panel.id}' references missing panel '${ref.targetId}'`);
      } else if (ref.usage === "member.projection") {
        assert.ok(
          projectionIds.has(ref.targetId),
          `Builtin panel '${panel.id}' references missing projection '${ref.targetId}'`,
        );
      }
    }
  }

  // Every builtin application panelId and framePanelId (Java JSON + Workbench builtins.ts) must exist in the catalog.
  const applications = javaBuiltinApplications(REPO_ROOT);
  assert.ok(applications.length > 0, "Expected built-in applications to validate against catalog");
  for (const application of applications) {
    if (application.framePanelId !== undefined) {
      assert.ok(
        panelIds.has(application.framePanelId),
        `Built-in application '${application.id}' framePanelId '${application.framePanelId}' is missing from catalog`,
      );
    }
    for (const use of application.declaration?.panelUses ?? []) {
      if (use.kind === "native" || use.kind === "frame-conversation") continue;
      assert.ok(
        panelIds.has(use.panelId),
        `Built-in application '${application.id}' entry '${use.id}' panelId '${use.panelId}' is missing from catalog`,
      );
    }
  }
});

test("apps/data-engine/build.mjs contextPaths includes builtin-product-catalog.generated.json for pure JDK builds", () => {
  const buildSpec = describeDataEngineBuild();
  const included = buildSpec.contextPaths.some((contextPath) =>
    BUILTIN_CATALOG_RELATIVE_PATH === contextPath
    || BUILTIN_CATALOG_RELATIVE_PATH.startsWith(`${contextPath.replace(/\/+$/u, "")}/`),
  );
  assert.equal(
    included,
    true,
    `Expected apps/data-engine/build.mjs contextPaths to cover ${BUILTIN_CATALOG_RELATIVE_PATH}`,
  );
});
