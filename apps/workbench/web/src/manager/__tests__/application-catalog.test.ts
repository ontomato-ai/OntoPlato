import { expect, it } from "vitest";
import { applicationPermissionCodes, builtinEntryDefaults, enterpriseApplicationCatalog } from "./application-catalog";

it("resolves every default policy entry to a registered built-in application entry", () => {
  const catalog = enterpriseApplicationCatalog(applicationPermissionCodes);
  const entryIds = new Set(catalog.flatMap(app => (app.panelUses ?? []).map(use => `${app.id}/${use.id}`)));
  const missing = Object.values(builtinEntryDefaults).flatMap(rule => rule.keys).filter(key => !entryIds.has(key));
  expect(missing).toEqual([]);
});
