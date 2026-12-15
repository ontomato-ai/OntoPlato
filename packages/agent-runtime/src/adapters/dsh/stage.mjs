import { execFileSync } from "node:child_process";
import { appendFileSync, cpSync, mkdirSync, readdirSync, readFileSync, realpathSync, symlinkSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const [target, licenses, notices] = process.argv.slice(2);
const root = dirname(fileURLToPath(import.meta.url));
const { version, npmPackage, targetDir } = JSON.parse(readFileSync(join(root, "assembly.json"), "utf8"));
const { dependencies } = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
const modules = join(root, "node_modules");
const store = fileURLToPath(new URL("../../../../../node_modules/.pnpm", import.meta.url));
const targetModules = join(target, "node_modules");
const targetStore = join(targetModules, ".pnpm");
const visited = new Set();
const recorded = new Set();

function recordLicense(path) {
  const upstream = JSON.parse(readFileSync(join(path, "package.json"), "utf8"));
  const id = `${upstream.name}@${upstream.version}`;
  if (recorded.has(id)) return;
  recorded.add(id);
  const prefix = "dsh-" + id.replace(/^@/, "").replaceAll("/", "-");
  const entries = readdirSync(path, { withFileTypes: true })
    .filter(entry => entry.isFile() && /^(LICEN[CS]E|COPYING|NOTICE)([._-]|$)/i.test(entry.name));
  const files = [];
  for (const entry of entries) {
    const filename = `${prefix}-${entry.name}`;
    cpSync(join(path, entry.name), join(licenses, filename));
    files.push(`/app/licenses/${filename}`);
  }
  const manifestPath = `/usr/local/lib/${targetDir}/node_modules/.pnpm/${relative(store, join(path, "package.json"))}`;
  const links = (upstream.license ?? "").match(/[A-Za-z0-9][A-Za-z0-9.-]*/g) ?? [];
  const references = links.filter(id => id !== "AND" && id !== "OR" && id !== "WITH")
    .map(id => `https://spdx.org/licenses/${id}.html`);
  const attribution = files.length ? files : [manifestPath, ...references];
  appendFileSync(notices, `${id} (${upstream.license}): ${attribution.join(", ")}\n`);
}

// Copy only the installed closure, preserving pnpm's peer snapshots and
// architecture-specific packages. Every link is relative to the staged tree.
function copyLink(source, destination) {
  const path = relative(store, realpathSync(source));
  if (path.startsWith(".." + sep)) throw new Error(`DSH dependency is outside the pnpm store: ${source}`);
  copySnapshot(path.split(sep)[0]);
  mkdirSync(dirname(destination), { recursive: true });
  symlinkSync(relative(dirname(destination), join(targetStore, path)), destination);
}

function copyPackages(source, destination) {
  for (const entry of readdirSync(source, { withFileTypes: true })) {
    const from = join(source, entry.name);
    const to = join(destination, entry.name);
    if (entry.name.startsWith("@")) copyPackages(from, to);
    else if (entry.isSymbolicLink()) copyLink(from, to);
    else {
      mkdirSync(dirname(to), { recursive: true });
      cpSync(from, to, { recursive: true, verbatimSymlinks: true });
      if (entry.name !== ".bin") recordLicense(from);
    }
  }
}

function copySnapshot(snapshot) {
  if (visited.has(snapshot)) return;
  visited.add(snapshot);
  const path = join(snapshot, "node_modules");
  copyPackages(join(store, path), join(targetStore, path));
}

for (const name of Object.keys(dependencies)) copyLink(join(modules, name), join(targetModules, name));

const actual = execFileSync(process.execPath, [join(targetModules, npmPackage, "lib/bin.js"), "--version"], { encoding: "utf8" }).trim();
if (actual !== version) throw new Error(`DSH CLI version mismatch: expected ${version}, got ${actual}`);
