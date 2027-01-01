import { execFileSync } from "node:child_process";
import { appendFileSync, chmodSync, cpSync, mkdirSync, readdirSync, readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const [targetDir, licensesDir, noticesFile] = process.argv.slice(2);
if (!targetDir || !licensesDir || !noticesFile) {
  throw new Error("Usage: node stage.mjs <targetDir> <licensesDir> <noticesFile>");
}

const adapterDir = dirname(fileURLToPath(import.meta.url));
const adapterManifest = JSON.parse(readFileSync(join(adapterDir, "package.json"), "utf8"));
const expectedVersion = adapterManifest.dependencies["@earendil-works/pi-coding-agent"];

const piRoot = realpathSync(join(adapterDir, "node_modules/@earendil-works/pi-coding-agent"));
const piPackageJson = join(piRoot, "package.json");

mkdirSync(join(targetDir, "node_modules/@earendil-works"), { recursive: true });
cpSync(piRoot, join(targetDir, "node_modules/@earendil-works/pi-coding-agent"), {
  recursive: true,
  dereference: true,
});

// The bundled PI CLI resolves its extension loader and image-resize worker externally.
// Stage them in the PI tree under /usr so they remain visible inside nsjail, and record their licenses.
const piRequire = createRequire(piPackageJson);
const licensePattern = /^(LICEN[CS]E|COPYING|NOTICE)/i;
mkdirSync(licensesDir, { recursive: true });

for (const name of ["jiti", "@silvia-odwyer/photon-node"]) {
  const depPackageJson = piRequire.resolve(`${name}/package.json`);
  const source = dirname(depPackageJson);
  const target = join(targetDir, "node_modules", name);
  mkdirSync(dirname(target), { recursive: true });
  cpSync(source, target, { recursive: true, dereference: true });

  const depManifest = JSON.parse(readFileSync(depPackageJson, "utf8"));
  const safeName = name.replace(/^@/, "").replaceAll("/", "-");
  const licenseFiles = readdirSync(source, { withFileTypes: true })
    .filter((entry) => entry.isFile() && licensePattern.test(entry.name))
    .map((entry) => entry.name)
    .sort();
  if (licenseFiles.length === 0) {
    throw new Error(`No license file found for PI runtime dependency ${name}`);
  }
  const destPaths = [];
  for (const file of licenseFiles) {
    const destName = `pi-${safeName}-${file}`;
    cpSync(join(source, file), join(licensesDir, destName));
    destPaths.push(`/app/licenses/${destName}`);
  }
  appendFileSync(noticesFile, `${name} ${depManifest.version} (${depManifest.license}): ${destPaths.join(", ")}\n`);
}

for (const file of ["import.mjs", "extension.mjs"]) {
  const target = join(targetDir, file);
  cpSync(join(adapterDir, file), target);
  // The PI harness runs as an unprivileged nsjail user. Do not inherit a
  // restrictive build-checkout umask (for example 0600) onto staged modules.
  chmodSync(target, 0o644);
}

const actualVersion = execFileSync(
  process.execPath,
  [join(targetDir, "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js"), "--version"],
  { encoding: "utf8" },
).trim();
if (actualVersion !== expectedVersion) {
  throw new Error(`PI CLI version mismatch: expected ${expectedVersion}, got ${actualVersion}`);
}
