import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildStamp, docker, imageBuildArgs, imageCacheArgs, imageLabels, parseOptions, readRevision, sampleSources, stagingDirectory } from "../../scripts/build-support.mjs";
import { collectMetadataContext, copyWorkspaceWithInstallMetadata, workspaceOwners } from "../../scripts/pnpm-workspace-context.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const app = {
  repoRoot: root,
  publicRoot: root,
  workspaceId: "ontoplato",
  appImporter: "apps/praxis",
  sources: [{ id: "ontoplato", root }],
};
const arch = parseOptions(process.argv.slice(2), { "--arch": "value" })["--arch"];
const version = readRevision(readFileSync(join(app.publicRoot, "pom.xml"), "utf8"));
const stamp = buildStamp(version, root, sampleSources(app));
const context = stagingDirectory(root, "praxis", arch, "image");
const record = collectMetadataContext({ ...app, destination: context });
copyWorkspaceWithInstallMetadata(app, context, record, workspaceOwners(context, record));
docker([
  "buildx", "build", "--provenance=false", "--platform", `linux/${arch}`,
  ...imageCacheArgs(), ...imageBuildArgs(), "--load",
  ...imageLabels("ontomato-praxis", version, stamp),
  "-t", `ontomato-praxis:${stamp}-${arch}`,
  "-t", `ontomato-praxis:deploy-${arch}`,
  "-f", join(root, "apps/praxis/Dockerfile"),
  context,
]);
