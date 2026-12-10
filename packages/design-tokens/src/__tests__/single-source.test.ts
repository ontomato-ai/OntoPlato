// @vitest-environment node
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";
import { findBrandDeclarations } from "..";

/*
 * Every brand colour comes from src/brand.ts through the generator in this package. No stylesheet, component or
 * presentation file in the apps and packages may declare a generated brand variable again (that is how a second
 * hand-kept copy of theme.css and presentation.ts would come back).
 */
const repository = fileURLToPath(new URL("../../../../", import.meta.url));
const BRAND_SOURCE = "packages/design-tokens/src";

/** Tracked sources only: local build output (for example a development data-engine's static files) is not source. */
function sources(directory: string) {
  const paths = execFileSync("git", ["ls-files", "-z", "--", directory], { cwd: repository, encoding: "utf8" })
    .split("\0")
    .filter((path) => /\.(css|vue|ts)$/.test(path) && !path.startsWith(`${BRAND_SOURCE}/`) && !path.includes("/__tests__/"));
  return Object.fromEntries(paths.filter((path) => existsSync(join(repository, path))).map((path) => [path, readFileSync(join(repository, path), "utf8")]));
}

it("no source declares a generated brand variable outside the brand source", () => {
  const files = { ...sources("apps"), ...sources("packages") };
  expect(Object.keys(files)).toContain("packages/platform-admin/src/styles/platform.css");
  expect(findBrandDeclarations(files)).toEqual([]);
});
