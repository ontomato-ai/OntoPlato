import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { applicationSourceManifestSchema } from "@ontomato/contracts/application-catalogue";
import { readBuiltinApplication, readBuiltinApplications } from "./fixtures";

it("disables standalone open for the permissions built-in and omits the retired external data-governance link", () => {
  expect(readBuiltinApplication("permissions").allowStandalone).toBe(false);
  expect(readBuiltinApplications().some(app => app.id === "data-governance")).toBe(false);
});

it("declares the source data-governance application under the build category with the governance icon", () => {
  const sourcePath = new URL("../../../../../../applications/data-governance/application.json", import.meta.url);
  const manifest = applicationSourceManifestSchema.parse(JSON.parse(readFileSync(sourcePath, "utf8")));
  expect(manifest.category).toBe("build");
  expect(manifest.declaration.icon).toBe("governance");
});
