import { cpSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildStamp, docker, imageBuildArgs, imageCacheArgs, imageLabels, parseOptions, readRevision, sourceIdentity, stagingDirectory } from "../../scripts/build-support.mjs";
import { collectMetadataContext, copyWorkspaceWithInstallMetadata, workspaceOwners } from "../../scripts/pnpm-workspace-context.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const arch = parseOptions(process.argv.slice(2), { "--arch": "value" })["--arch"];
const version = readRevision(readFileSync(join(root, "pom.xml"), "utf8"));
const stamp = buildStamp(version, sourceIdentity(root));
const context = stagingDirectory(root, "praxis", arch, "image");
const record = collectMetadataContext({ root, appImporter: "apps/praxis", destination: context });
copyWorkspaceWithInstallMetadata(root, context, record, workspaceOwners(context, record));
for (const name of ["LICENSE", "NOTICE"]) cpSync(join(root, name), join(context, name));
docker([
  "buildx", "build", "--provenance=false", "--platform", `linux/${arch}`,
  ...imageCacheArgs(), ...imageBuildArgs(), "--load",
  ...imageLabels("ontomato-praxis", version, stamp),
  "-t", `ontomato-praxis:${stamp}-${arch}`,
  "-t", `ontomato-praxis:deploy-${arch}`,
  "-f", join(root, "apps/praxis/Dockerfile"),
  context,
]);
