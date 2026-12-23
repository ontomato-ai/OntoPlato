import { cpSync, mkdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  buildStamp,
  docker,
  imageBuildArgs,
  imageCacheArgs,
  imageLabels,
  parseOptions,
  readRevision,
  sourceIdentity,
  stagingDirectory,
} from "../../scripts/build-support.mjs";

const EXCLUDED_DIRS = new Set([
  ".git",
  ".pytest_cache",
  "__pycache__",
  "storage",
]);

function copyTree(source, destination) {
  cpSync(source, destination, {
    recursive: true,
    filter(src) {
      const name = src.split(/[\\/]/).pop();
      if (EXCLUDED_DIRS.has(name)) return false;
      if (name === ".DS_Store" || name === ".env" || (name.startsWith(".env.") && name !== ".env.example")) {
        return false;
      }
      if (name.endsWith(".pyc") || name.endsWith(".log") || name.endsWith(".sqlite") || name.endsWith(".sqlite3")) {
        return false;
      }
      return true;
    },
  });
}

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const args = parseOptions(process.argv.slice(2), { "--arch": "value", "--image": "value" });
const arch = args["--arch"];
const imageKey = args["--image"] ?? "sync-engine";
const imageSpecs = {
  "sync-engine": { target: "sync-engine", image: "ontoplato-sync-engine" },
  "data-gov-dag": { target: "data-gov-dag", image: "ontoplato-data-gov-dag" },
};
const imageSpec = imageSpecs[imageKey];
if (!imageSpec) throw new Error(`Unknown image: ${imageKey}`);
const version = readRevision(readFileSync(join(root, "pom.xml"), "utf8"));
const stamp = buildStamp(version, sourceIdentity(root));
const context = stagingDirectory(root, imageKey, arch);

copyTree(join(root, "services/sync-engine/backend"), join(context, "backend"));

mkdirSync(join(context, "tools"), { recursive: true });
cpSync(join(root, "scripts/apt-install.sh"), join(context, "tools/apt-install.sh"));
for (const name of ["LICENSE", "NOTICE"]) {
  cpSync(join(root, name), join(context, name));
}

const dockerfile = join(root, "services/sync-engine/backend/Dockerfile");
docker([
  "buildx",
  "build",
  "--provenance=false",
  "--platform",
  `linux/${arch}`,
  "--load",
  "--target",
  imageSpec.target,
  ...imageCacheArgs(),
  ...imageBuildArgs(),
  ...imageLabels(imageSpec.image, version, stamp),
  "-t",
  `${imageSpec.image}:${stamp}-${arch}`,
  "-t",
  `${imageSpec.image}:deploy-${arch}`,
  "-f",
  dockerfile,
  context,
]);
