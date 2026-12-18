// Repository layout and admission rules for fused content.
// See docs/architecture/2026-12-08-repository-layout-and-admission-rules.md.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync, existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

// Adding a top-level directory requires updating AGENTS.md and the layout doc first.
const allowedRoots = new Set([
  ".build", ".github", ".mvn", "applications", "apps", "deploy", "dev", "docker",
  "docs", "examples", "packages", "scripts", "services", "skills", "artifacts",
]);
const forbiddenDirNames = new Set(["node_modules", "dist", ".vite", "__pycache__", ".pytest_cache", "test-results", "playwright-report"]);
const privateAddress = /(?<![\w.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?![\w.])/g;

/** A CIDR such as ``10.0.0.0/8`` classifies address space rather than naming a host. */
function hostLikeAddresses(text) {
  const hits = [];
  for (const match of text.matchAll(privateAddress)) {
    if (text[match.index + match[0].length] === "/") continue;
    hits.push(match[0]);
  }
  return hits;
}

/** Tracked paths only: a dependency directory on disk is not a repository-layout problem. */
function trackedPaths() {
  return execFileSync("git", ["ls-files", "-z"], { cwd: root, encoding: "utf8" })
    .split("\0")
    .filter(Boolean);
}

function topLevelDirectories() {
  return [...new Set(trackedPaths().filter(file => file.includes("/")).map(file => file.split("/")[0]))]
    .filter(name => name && !name.startsWith("."));
}

function walk(directory, visit) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    if (entry.name === ".git") continue;
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      visit(full, entry.name, true);
      if (!forbiddenDirNames.has(entry.name)) walk(full, visit);
    } else {
      visit(full, entry.name, false);
    }
  }
}

test("top-level directories stay inside the documented set", () => {
  const unexpected = topLevelDirectories().filter(name => !allowedRoots.has(name));
  assert.deepEqual(unexpected, [], `NEW top-level directories need AGENTS.md and the layout doc updated first: ${unexpected.join(", ")}`);
});

test("every application declares itself and its UI follows the shape", () => {
  const applications = path.join(root, "applications");
  const builtinApps = path.join(root, "packages/data-engine-core/src/main/resources/applications");
  for (const name of readdirSync(applications)) {
    const directory = path.join(applications, name);
    if (!statSync(directory).isDirectory()) continue;
    const hasLocalDeclaration = existsSync(path.join(directory, "application.json"));
    const hasBuiltinDeclaration = name === "data-governance"
      && existsSync(path.join(builtinApps, "app-datagov-workbench.json"));
    assert.ok(hasLocalDeclaration || hasBuiltinDeclaration, `${name} needs application.json or a built-in application declaration`);
    const ui = path.join(directory, "ui");
    if (!existsSync(ui)) continue;
    assert.ok(existsSync(path.join(ui, "package.json")), `${name}/ui needs package.json`);
    assert.ok(existsSync(path.join(ui, "README.md")), `${name}/ui needs README.md describing its source and build`);
  }
});

test("every service is documented and listed in the index", () => {
  const services = path.join(root, "services");
  const index = readFileSync(path.join(services, "README.md"), "utf8");
  for (const name of readdirSync(services)) {
    const directory = path.join(services, name);
    if (!statSync(directory).isDirectory()) continue;
    assert.ok(existsSync(path.join(directory, "README.md")), `${name} needs README.md with its boundary and retirement condition`);
    assert.match(index, new RegExp(`\\|\\s*\`${name}/\``), `${name} must be listed in services/README.md`);
  }
});

test("no build output, dependency or report directories are tracked", () => {
  const offenders = trackedPaths().filter(file => file.split("/").some(segment => forbiddenDirNames.has(segment)));
  assert.deepEqual(offenders, [], `remove generated directories before committing: ${offenders.join(", ")}`);
});

test("fused directories carry no private network addresses", () => {
  const scoped = ["applications", "services"];
  const offenders = [];
  for (const relative of scoped) {
    const target = path.join(root, relative);
    if (!existsSync(target)) continue;
    const files = [];
    walk(target, (full, _name, isDirectory) => { if (!isDirectory) files.push(full); });
    for (const file of files) {
      if (!/\.(md|json|js|mjs|cjs|ts|vue|css|html|py|ya?ml)$/.test(file)) continue;
      const text = readFileSync(file, "utf8");
      const hits = hostLikeAddresses(text);
      if (hits.length) offenders.push(`${path.relative(root, file)}: ${hits[0]}`);
    }
  }
  assert.deepEqual(offenders, [], `replace private addresses with RFC 5737/2606 placeholders: ${offenders.join(", ")}`);
});
