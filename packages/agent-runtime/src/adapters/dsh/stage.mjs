import { appendFileSync, cpSync, mkdirSync, readdirSync, readFileSync, realpathSync, symlinkSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const [target, licenses, notices] = process.argv.slice(2);
const root = dirname(fileURLToPath(import.meta.url));
const { version, npmPackage } = JSON.parse(readFileSync(join(root, "assembly.json"), "utf8"));
const { dependencies } = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
const modules = join(root, "node_modules");
const store = fileURLToPath(new URL("../../../../../node_modules/.pnpm", import.meta.url));
const targetModules = join(target, "node_modules");
const targetStore = join(targetModules, ".pnpm");
const visited = new Set();
const recorded = new Set();
const missing = [];
const licenseDirectory = join(root, "licenses");
const supplements = JSON.parse(readFileSync(join(licenseDirectory, "sources.json"), "utf8"))
  .map(entry => ({ ...entry, package: new RegExp(entry.package) }));

function licenseFiles(path, subdirectory = "") {
  return readdirSync(join(path, subdirectory), { withFileTypes: true }).flatMap(entry => {
    const relativePath = join(subdirectory, entry.name);
    if (entry.isDirectory() && entry.name !== "node_modules") return licenseFiles(path, relativePath);
    return entry.isFile() && /^(LICEN[CS]E|COPYING|NOTICE)/i.test(entry.name) ? [relativePath] : [];
  });
}

function recordLicense(path) {
  const upstream = JSON.parse(readFileSync(join(path, "package.json"), "utf8"));
  const id = `${upstream.name}@${upstream.version}`;
  if (recorded.has(id)) return;
  recorded.add(id);
  const name = id.replace(/^@/, "").replaceAll("/", "-");
  const sources = licenseFiles(path).map(file => [path, file]);
  const supplement = supplements.find(entry => entry.package.test(id));
  if (supplement) sources.push(...supplement.files.map(file => [licenseDirectory, file]));
  if (!sources.length) {
    missing.push(id);
    return;
  }
  // libvips publishes the licenses of its bundled libraries in this README.
  if (supplement?.packageNotice) sources.push([path, supplement.packageNotice]);
  const paths = sources.map(([directory, file]) => {
    const dest = join(`dsh-${name}`, file);
    mkdirSync(dirname(join(licenses, dest)), { recursive: true });
    cpSync(join(directory, file), join(licenses, dest));
    return `/app/licenses/${dest}`;
  });
  const source = supplement ? ` (upstream source: ${supplement.source})` : "";
  appendFileSync(notices, `${id} (${upstream.license}): ${paths.join(", ")}${source}\n`);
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

if (missing.length) throw new Error(`Missing upstream DSH dependency licenses:\n${missing.sort().join("\n")}`);
const actual = JSON.parse(readFileSync(join(targetModules, npmPackage, "package.json"), "utf8")).version;
if (actual !== version) throw new Error(`DSH SDK version mismatch: expected ${version}, got ${actual}`);
