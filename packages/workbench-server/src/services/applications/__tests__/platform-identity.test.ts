import { expect, it } from "vitest";
import { readBuiltinApplication, readBuiltinApplications } from "./fixtures";

it("disables standalone open for the permissions built-in and omits the retired external data-governance link", () => {
  expect(readBuiltinApplication("permissions").allowStandalone).toBe(false);
  expect(readBuiltinApplications().some(app => app.id === "data-governance")).toBe(false);
});

it("declares the built-in Metron data-governance application under the build category with the governance icon", () => {
  const manifest = readBuiltinApplication("app-datagov-workbench");
  expect(manifest.category).toBe("build");
  expect(manifest.declaration.icon).toBe("governance");
});
