import { cp, mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const [address, origin, destination, ...extra] = process.argv.slice(2);
if (!address || !origin || !destination || extra.length) {
  throw new Error("Usage: node render-preview.mjs <workbench-url> <platform-origin> <new-output-directory>");
}

const workbench = new URL(address);
const platform = new URL(origin);
if (![workbench, platform].every(url => ["http:", "https:"].includes(url.protocol) && !url.username && !url.password)) {
  throw new Error("The workbench and platform require HTTP(S) URLs without credentials.");
}
if (workbench.origin === platform.origin || workbench.search || workbench.hash || platform.href !== `${platform.origin}/`) {
  throw new Error("Use a separate workbench origin, an unparameterized workbench URL, and a platform origin.");
}

const source = fileURLToPath(new URL("./", import.meta.url));
const output = resolve(destination);
const templatePath = "panels/datagov-workbench/panel.html";
const placeholder = "__DATAGOV_WORKBENCH_URL__";
const template = await readFile(resolve(source, templatePath), "utf8");
if (template.split(placeholder).length !== 2) throw new Error("Expected a single workbench URL placeholder.");
const escapedUrl = workbench.href.replaceAll("&", "&amp;").replaceAll('"', "&quot;");

await mkdir(output);
await cp(resolve(source, "application.json"), resolve(output, "application.json"));
await cp(resolve(source, "panels"), resolve(output, "panels"), { recursive: true });
await cp(resolve(source, "projections"), resolve(output, "projections"), { recursive: true });
await writeFile(resolve(output, templatePath), template.replace(placeholder, escapedUrl));
