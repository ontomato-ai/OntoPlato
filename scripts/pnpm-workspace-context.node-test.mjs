import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import {
  collectMetadataContext,
  copyWorkspace,
  copyWorkspaceWithInstallMetadata,
  workspaceOwners,
} from "./pnpm-workspace-context.mjs";

// Local identity only; the user's Git configuration and real repositories are never touched.
const GIT = ["-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid"];

function git(root, ...args) {
  return execFileSync("git", ["-C", root, ...GIT, ...args], { encoding: "utf8" });
}

function text(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, value);
}

function json(path, value) {
  text(path, `${JSON.stringify(value, null, 2)}\n`);
}

function digest(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

function repository(root, name = "ontoplato", { lock = true } = {}) {
  mkdirSync(root, { recursive: true });
  git(root, "init", "-q", "-b", "main");
  text(join(root, ".gitignore"), "node_modules/\n.build/\n");
  json(join(root, "package.json"), { name, private: true });
  text(join(root, "pnpm-workspace.yaml"), 'packages:\n  - "packages/*"\n  - "apps/*"\n');
  if (lock) text(join(root, "pnpm-lock.yaml"), "lockfileVersion: '9.0'\n");
}

function commit(root, message) {
  git(root, "add", "-A");
  git(root, "commit", "-qm", message);
}

function workspaceFixture(t) {
  const dir = mkdtempSync(join(tmpdir(), "p4-n4a-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const root = join(dir, "ontoplato");
  repository(root, "ontoplato");
  json(join(root, "apps/workbench/package.json"), { name: "@ontomato/workbench" });
  json(join(root, "packages/core/package.json"), { name: "@ontomato/core" });
  text(join(root, "src/index.ts"), "export {};\n");
  text(join(root, ".env"), "SECRET=1\n");
  text(join(root, ".npmrc"), "strict=true\n");
  json(join(root, "node_modules/left/package.json"), { name: "left" });
  json(join(root, ".build/cache/package.json"), { name: "cache" });
  commit(root, "fixture");
  git(root, "add", "-f", "node_modules/left/package.json", ".build/cache/package.json");
  git(root, "commit", "-qm", "force-tracked dependency and build directories");
  return { dir, root };
}

const collect = (root, destination, appImporter = "apps/workbench") =>
  collectMetadataContext({ root, appImporter, destination });

test("collects only package metadata from the Git root", (t) => {
  const fixture = workspaceFixture(t);
  const destination = join(fixture.dir, "context");
  const record = collect(fixture.root, destination);

  assert.deepEqual(
    readFileSync(join(destination, "sources/package.json")),
    readFileSync(join(fixture.root, "package.json")),
  );
  assert.equal(existsSync(join(destination, "sources/pnpm-workspace.yaml")), true);
  assert.equal(existsSync(join(destination, "sources/pnpm-lock.yaml")), true);
  assert.equal(existsSync(join(destination, "sources/packages/core/package.json")), true);
  assert.equal(existsSync(join(destination, "sources/apps/workbench/package.json")), true);
  for (const absent of ["node_modules", ".build", "src", ".env", ".npmrc"])
    assert.equal(existsSync(join(destination, "sources", absent)), false, absent);
  assert.equal(record.appImporter, "apps/workbench");
  assert.equal(record.application, "@ontomato/workbench");
});

test("records content hashes for tracked and untracked metadata", (t) => {
  const fixture = workspaceFixture(t);
  json(join(fixture.root, "apps/new-app/package.json"), { name: "@ontomato/new-app" });
  const destination = join(fixture.dir, "context");
  const record = collect(fixture.root, destination);

  const paths = record.candidates.map((candidate) => candidate.path);
  assert.deepEqual(paths, [...paths].sort());
  assert.equal(paths.includes("apps/new-app/package.json"), true);
  assert.equal(
    record.candidates.find((candidate) => candidate.path === "pnpm-lock.yaml").sha256,
    digest(join(fixture.root, "pnpm-lock.yaml")),
  );
  assert.deepEqual(JSON.parse(readFileSync(join(destination, "inputs.json"), "utf8")), record);
  assert.equal(record.application, "@ontomato/workbench");
});

test("source edits and commits preserve dependency inputs", (t) => {
  const fixture = workspaceFixture(t);
  const before = collect(fixture.root, join(fixture.dir, "before"));
  text(join(fixture.root, "src/index.ts"), "export const changed = true;\n");
  assert.deepEqual(collect(fixture.root, join(fixture.dir, "edited")), before);
  commit(fixture.root, "source-only change");
  assert.deepEqual(collect(fixture.root, join(fixture.dir, "committed")), before);
});

test("build context reuses install metadata for test script edits and keeps complete build manifests", (t) => {
  const fixture = workspaceFixture(t);
  const relative = "packages/core/package.json";
  const manifest = {
    name: "@ontomato/core",
    dependencies: { yaml: "2.8.3" },
    scripts: { test: "node --test first.test.mjs" },
  };
  const hookManifest = {
    name: "@ontomato/workbench",
    scripts: { prepare: "pnpm run generate", generate: "node -e 'process.exit(0)'" },
  };
  json(join(fixture.root, "apps/workbench/package.json"), hookManifest);
  const build = (label) => {
    const context = join(fixture.dir, label);
    json(join(fixture.root, relative), manifest);
    const record = collect(fixture.root, context);
    copyWorkspaceWithInstallMetadata(fixture.root, context, record);
    return {
      inputs: readFileSync(join(context, "inputs.json"), "utf8"),
      install: JSON.parse(readFileSync(join(context, "sources", relative), "utf8")),
      workspace: JSON.parse(readFileSync(join(context, "workspace", relative), "utf8")),
      hook: JSON.parse(readFileSync(join(context, "sources/apps/workbench/package.json"), "utf8")),
    };
  };
  const before = build("before");
  manifest.scripts.test = "node --test first.test.mjs second.test.mjs";
  const scriptOnly = build("script-only");
  assert.equal(scriptOnly.inputs, before.inputs);
  assert.deepEqual(scriptOnly.install, { name: manifest.name, dependencies: manifest.dependencies });
  assert.deepEqual(scriptOnly.workspace, manifest);
  assert.deepEqual(scriptOnly.hook, hookManifest);

  manifest.dependencies.yaml = "2.8.4";
  const dependencyChange = build("dependency-change");
  assert.notEqual(dependencyChange.inputs, before.inputs);
  assert.deepEqual(dependencyChange.install.dependencies, manifest.dependencies);
});

test("copies the current bytes of modified dependency metadata", (t) => {
  const fixture = workspaceFixture(t);
  text(join(fixture.root, "pnpm-lock.yaml"), "lockfileVersion: '9.0'\n# edited\n");
  const destination = join(fixture.dir, "context");
  const record = collect(fixture.root, destination);

  assert.equal(record.application, "@ontomato/workbench");
  assert.deepEqual(
    readFileSync(join(destination, "sources/pnpm-lock.yaml")),
    readFileSync(join(fixture.root, "pnpm-lock.yaml")),
  );
});

test("rejects a root without the three root metadata files", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "p4-n4a-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const root = join(dir, "ontoplato");
  repository(root, "ontoplato", { lock: false });
  commit(root, "fixture without lock");
  assert.throws(
    () => collect(root, join(dir, "context")),
    /missing root metadata pnpm-lock\.yaml/,
  );
});

test("rejects a root outside Git and a subdirectory without root metadata", (t) => {
  const fixture = workspaceFixture(t);
  const outside = mkdtempSync(join(tmpdir(), "p4-n4a-nogit-"));
  t.after(() => rmSync(outside, { recursive: true, force: true }));
  assert.throws(() => collect(outside, join(fixture.dir, "c-outside")));
  const nested = join(fixture.root, "apps");
  assert.throws(
    () => collect(nested, join(fixture.dir, "c-nested")),
    /missing root metadata/,
  );
});

test("rejects a metadata symlink that leaves the source root", (t) => {
  const fixture = workspaceFixture(t);
  json(join(fixture.dir, "outside-package.json"), { name: "@outside/escape" });
  mkdirSync(join(fixture.root, "apps/evil"), { recursive: true });
  symlinkSync(join(fixture.dir, "outside-package.json"), join(fixture.root, "apps/evil/package.json"));
  assert.throws(
    () => collect(fixture.root, join(fixture.dir, "context")),
    /escapes its source root/,
  );
});

test("refuses a non-empty destination without touching existing files", (t) => {
  const fixture = workspaceFixture(t);
  const destination = join(fixture.dir, "context");
  mkdirSync(destination, { recursive: true });
  writeFileSync(join(destination, "keep.txt"), "keep\n");
  assert.throws(
    () => collect(fixture.root, destination),
    /destination must be empty/,
  );
  assert.deepEqual(readdirSync(destination), ["keep.txt"]);
  assert.equal(readFileSync(join(destination, "keep.txt"), "utf8"), "keep\n");
});

test("fails and keeps outputs when candidates change between the two passes", (t) => {
  const fixture = workspaceFixture(t);
  // Output written inside the source root is one deterministic way candidates change mid-collection.
  const destination = join(fixture.root, "context-out");
  assert.throws(
    () => collect(fixture.root, destination),
    /changed while collecting metadata/,
  );
  assert.equal(existsSync(join(destination, "sources/package.json")), true);
  assert.deepEqual(
    readFileSync(join(destination, "sources/package.json")),
    readFileSync(join(fixture.root, "package.json")),
  );
});

// Scoped copyWorkspace selection: only Git-visible inputs of the named owners
// enter the workspace, while other packages keep only their captured metadata.
function scopedFixture(t) {
  const fixture = workspaceFixture(t);
  const { root } = fixture;
  json(join(root, "apps/agent-runtime/package.json"), { name: "@ontomato/agent-runtime-app" });
  text(join(root, "apps/agent-runtime/src/main.ts"), "export const app = 1;\n");
  text(join(root, "apps/agent-runtime/src/__tests__/main.test.ts"), "test;\n");
  text(join(root, "apps/agent-runtime/.env.local"), "TOKEN=1\n");
  text(join(root, "apps/agent-runtime/README.md"), "# doc\n");
  json(join(root, "packages/agent-runtime/package.json"), { name: "@ontomato/agent-runtime" });
  text(join(root, "packages/agent-runtime/src/index.ts"), "export {};\n");
  text(join(root, "packages/core/src/core.ts"), "export {};\n");
  text(join(root, "packages/core/chart-maps/README.md"), "# provenance\n");
  json(join(root, "packages/builtin-panels/package.json"), { name: "@ontomato/builtin-panels" });
  text(join(root, "packages/builtin-panels/ontology/actions/recipes.md"), "# recipes\n");
  text(join(root, "apps/workbench/src/server.ts"), "export {};\n");
  commit(root, "scoped fixture");
  return fixture;
}

function stage(fixture, owners) {
  const context = join(fixture.dir, "context");
  const record = collectMetadataContext({
    root: fixture.root,
    appImporter: "apps/agent-runtime",
    destination: context,
  });
  return { context, record, copy: () => copyWorkspace(fixture.root, context, record, owners) };
}

function filesUnder(root, prefix = "") {
  return readdirSync(join(root, prefix), { withFileTypes: true })
    .flatMap((entry) => {
      const rel = prefix === "" ? entry.name : `${prefix}/${entry.name}`;
      return entry.isDirectory() ? filesUnder(root, rel) : [rel];
    })
    .sort();
}

const RUNTIME_OWNERS = ["apps/agent-runtime", "packages/agent-runtime"];

test("unstaged source deletions stay absent from the build context", (t) => {
  const fixture = scopedFixture(t);
  rmSync(join(fixture.root, "apps/agent-runtime/src/main.ts"));
  const { context, copy } = stage(fixture, RUNTIME_OWNERS);
  copy();
  assert.equal(existsSync(join(context, "workspace/apps/agent-runtime/src/main.ts")), false);
});

test("named owners get their sources; every other package keeps only captured metadata", (t) => {
  const fixture = scopedFixture(t);
  const { context, record, copy } = stage(fixture, RUNTIME_OWNERS);
  // A manifest edited after collection must not reach the context: metadata
  // comes only from the captured bytes.
  json(join(fixture.root, "packages/core/package.json"), { name: "@ontomato/core", edited: true });
  copy();
  const files = filesUnder(join(context, "workspace"));
  for (const required of [
    "apps/agent-runtime/package.json",
    "apps/agent-runtime/src/main.ts",
    "apps/workbench/package.json",
    "package.json",
    "packages/agent-runtime/package.json",
    "packages/agent-runtime/src/index.ts",
    "packages/core/package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
  ]) assert.ok(files.includes(required), required);
  for (const omitted of [
    "apps/agent-runtime/.env.local",
    "apps/agent-runtime/README.md",
    "apps/agent-runtime/src/__tests__/main.test.ts",
    "apps/workbench/src/server.ts",
    "packages/core/src/core.ts",
  ]) assert.equal(files.includes(omitted), false, omitted);
  for (const candidate of record.candidates) {
    const copied = join(context, "workspace", candidate.path);
    if (!existsSync(copied)) continue;
    assert.equal(digest(copied), candidate.sha256, candidate.path);
  }
  assert.equal(record.application, "@ontomato/agent-runtime-app");
});

test("without owners the workbench keeps every JS owner of the record", (t) => {
  const fixture = scopedFixture(t);
  const { context, copy } = stage(fixture, undefined);
  copy();
  for (const rel of [
    "packages/core/src/core.ts",
    "packages/core/chart-maps/README.md",
    "packages/builtin-panels/ontology/actions/recipes.md",
    "apps/workbench/src/server.ts",
    "packages/agent-runtime/src/index.ts",
  ])
    assert.equal(existsSync(join(context, "workspace", rel)), true, rel);
});

test("an owner that is not a package in the workspace is rejected", (t) => {
  const fixture = scopedFixture(t);
  const wrong = stage(fixture, ["packages/nonexistent"]);
  assert.throws(wrong.copy, /workspace has no package packages\/nonexistent/);
});

test("workspaceOwners derives transitive workspace dependencies and scopes install-metadata copy", (t) => {
  const dir = mkdtempSync(join(tmpdir(), "p4-owners-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const root = join(dir, "ontoplato");
  repository(root, "ontoplato");
  json(join(root, "apps/praxis/package.json"), {
    name: "@ontomato/praxis",
    dependencies: { "@ontomato/contracts": "workspace:*" },
  });
  text(join(root, "apps/praxis/src/index.ts"), "export const praxis = 1;\n");
  json(join(root, "packages/contracts/package.json"), {
    name: "@ontomato/contracts",
    dependencies: { "@ontomato/shared": "workspace:*" },
  });
  text(join(root, "packages/contracts/src/index.ts"), "export const contracts = 1;\n");
  text(join(root, "packages/contracts/src/index.node-test.ts"), "export const t = 1;\n");
  text(join(root, "packages/contracts/src/index.spec.ts"), "export const s = 1;\n");
  text(join(root, "packages/contracts/gateway/test_helper.py"), "assert True\n");
  text(join(root, "apps/praxis/test/server.test.ts"), "export const pt = 1;\n");
  json(join(root, "packages/shared/package.json"), { name: "@ontomato/shared" });
  text(join(root, "packages/shared/src/index.ts"), "export const shared = 1;\n");
  json(join(root, "apps/workbench/package.json"), { name: "@ontomato/workbench" });
  text(join(root, "apps/workbench/src/index.ts"), "export const workbench = 1;\n");
  commit(root, "owners fixture");

  const context = join(dir, "context");
  const record = collectMetadataContext({
    root,
    appImporter: "apps/praxis",
    destination: context,
  });
  const owners = workspaceOwners(context, record);
  assert.deepEqual(owners, ["apps/praxis", "packages/contracts", "packages/shared"]);
  copyWorkspaceWithInstallMetadata(root, context, record, owners);
  assert.equal(existsSync(join(context, "workspace/apps/praxis/src/index.ts")), true);
  assert.equal(existsSync(join(context, "workspace/packages/contracts/src/index.ts")), true);
  assert.equal(existsSync(join(context, "workspace/packages/contracts/src/index.node-test.ts")), false);
  assert.equal(existsSync(join(context, "workspace/packages/contracts/src/index.spec.ts")), false);
  assert.equal(existsSync(join(context, "workspace/packages/contracts/gateway/test_helper.py")), false);
  assert.equal(existsSync(join(context, "workspace/apps/praxis/test/server.test.ts")), false);
  assert.equal(existsSync(join(context, "workspace/packages/shared/src/index.ts")), true);
  assert.equal(existsSync(join(context, "workspace/apps/workbench/package.json")), true);
  assert.equal(existsSync(join(context, "workspace/apps/workbench/src/index.ts")), false);
});
