import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../../../../..");
const loader = "./packages/contracts/node_modules/tsx/dist/loader.mjs";
const build = "applications/data-governance/component-package/modeling/build.mjs";
const output = resolve(root, "packages/apps-sdk/src/generated/gewu-modeling.js");

execFileSync(process.execPath, ["applications/data-governance/component-package/sync/build.mjs", "--sdk"], {
  cwd: root,
  stdio: "inherit",
});

execFileSync(process.execPath, ["--import", loader, build], {
  cwd: root,
  env: { ...process.env, MODELING_SDK_COMPONENT_OUT: output },
  stdio: "inherit",
});
