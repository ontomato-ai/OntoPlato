import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";
import { findBrandDeclarations } from "@ontomato/design-tokens";

const repository = fileURLToPath(new URL("../../../../", import.meta.url));
const BRAND_SOURCES = ["packages/brand-enterprise/src/", "packages/design-tokens/src/"];

/**
 * Tracked sources only: local build output (for example a development data-engine's static files) is not source, and
 * conf-defaults holds the data engine's prebuilt static page, which is not maintained here.
 */
function sources(directory: string) {
  const paths = execFileSync("git", ["ls-files", "-z", "--", directory], { cwd: repository, encoding: "utf8" })
    .split("\0")
    .filter((path) => /\.(css|vue|ts)$/.test(path) && !BRAND_SOURCES.some((prefix) => path.startsWith(prefix)) && !path.includes("/__tests__/") && !path.includes("/conf-defaults/"));
  return Object.fromEntries(paths.filter((path) => existsSync(join(repository, path)))
    .map((path) => [path, readFileSync(join(repository, path), "utf8")]));
}

/*
 * 企业版颜色只有 packages/brand-enterprise 这一个来源：企业仓的 apps 与 packages 里不允许再声明生成的品牌变量
 * （手工维护的 theme.css 与 presentation.ts 副本就是这样回来的）。
 */
it("is the only place in the enterprise repository that declares brand variables", () => {
  const files = { ...sources("apps"), ...sources("packages") };
  expect(Object.keys(files)).toContain("apps/workbench/web/src/manager/presentation.ts");
  expect(findBrandDeclarations(files)).toEqual([]);
});
