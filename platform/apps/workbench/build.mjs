import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { buildWorkbenchImage } from "../../../ontomato/scripts/workbench/build-images.mjs";

const appRoot = resolve(dirname(fileURLToPath(import.meta.url)));
const repoRoot = resolve(appRoot, "../..");
const publicRoot = resolve(repoRoot, "../ontomato");

export const app = {
  repoRoot,
  publicRoot,
  component: "data-agent",
  workspaceId: "enterprise",
  appImporter: "apps/workbench",
  buildSourceId: "ontoplato",
  sources: [
    { id: "ontomato", root: publicRoot },
    { id: "enterprise", root: repoRoot },
  ],
};

if (process.argv[1] === fileURLToPath(import.meta.url))
  buildWorkbenchImage(app, process.argv.slice(2)).catch((error) => {
    console.error(`[build] ${error.message}`);
    process.exitCode = 1;
  });
