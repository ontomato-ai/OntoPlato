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
  sampleSources,
  stagingDirectory,
} from "../../../ontomato/scripts/build-support.mjs";
import {
  collectMetadataContext,
  copyWorkspaceWithInstallMetadata,
} from "../../../ontomato/scripts/pnpm-workspace-context.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const app = {
  repoRoot: root,
  publicRoot: resolve(root, "../ontomato"),
  workspaceId: "enterprise",
  appImporter: "plugins/identity-plugin-ldap",
  sources: [
    { id: "enterprise", root },
    { id: "ontomato", root: resolve(root, "../ontomato") },
  ],
};
const arch = parseOptions(process.argv.slice(2), { "--arch": "value" })["--arch"];
const version = readRevision(readFileSync(join(app.publicRoot, "pom.xml"), "utf8"));
const stamp = buildStamp(version, root, sampleSources(app));
const context = stagingDirectory(root, "identity-plugin-ldap", arch, "image");
const record = collectMetadataContext({ ...app, destination: context });
copyWorkspaceWithInstallMetadata(app, context, record);

// pnpm-workspace-context.mjs only mirrors apps/ and packages/ into workspace/.
// Stage this plugin's full manifest + src/ under workspace/ and the SDK bin script
// under sources/ so pnpm install has no missing-bin warning and pnpm deploy emits /out/src.
const pluginWorkspaceDir = join(context, "workspace", "enterprise", "plugins", "identity-plugin-ldap");
mkdirSync(pluginWorkspaceDir, { recursive: true });
cpSync(
  join(root, "plugins", "identity-plugin-ldap", "package.json"),
  join(pluginWorkspaceDir, "package.json")
);
cpSync(join(root, "plugins", "identity-plugin-ldap", "src"), join(pluginWorkspaceDir, "src"), {
  recursive: true,
});
const sdkBinTarget = join(
  context,
  "sources",
  "enterprise",
  "packages",
  "identity-plugin-sdk",
  "bin",
  "ontomato-identity-plugin.mjs"
);
mkdirSync(dirname(sdkBinTarget), { recursive: true });
cpSync(
  join(root, "packages", "identity-plugin-sdk", "bin", "ontomato-identity-plugin.mjs"),
  sdkBinTarget
);

docker([
  "buildx",
  "build",
  "--provenance=false",
  "--platform",
  `linux/${arch}`,
  ...imageCacheArgs(),
  ...imageBuildArgs(),
  "--load",
  ...imageLabels("ontomato-identity-plugin-ldap", version, stamp),
  "-t",
  `ontomato-identity-plugin-ldap:${stamp}-${arch}`,
  "-t",
  `ontomato-identity-plugin-ldap:deploy-${arch}`,
  "-f",
  join(root, "plugins/identity-plugin-ldap/Dockerfile"),
  context,
]);
