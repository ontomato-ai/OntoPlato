import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { applicationCatalogSchema } from "@ontomato/contracts/platform-identity";
import { catalogFixture } from "../../../../../../packages/platform-web/src/__tests__/fixtures";

const resources = join(__dirname, "../../../../../../packages/data-engine-core/src/main/resources");
const extensionDirectory = join(resources, "application-permissions");
const extensions = new Map(readdirSync(extensionDirectory).map(file => [
  file.replace(/\.json$/, ""), JSON.parse(readFileSync(join(extensionDirectory, file), "utf8")),
]));
const domainDefaultObjectGrants: { entries: Record<string, { keys: string[] }> } = JSON.parse(
  readFileSync(join(resources, "authorization/domain-default-object-grants.json"), "utf8"),
);
export const builtinEntryDefaults: Record<string, { keys: string[] }> = domainDefaultObjectGrants.entries;
export const applicationPermissionCodes = Object.keys(builtinEntryDefaults);

export function productApplicationCatalog(granted: readonly string[]) {
  const enabled = new Set([...granted, "domain-member"]);
  const keys = new Set(Object.entries(builtinEntryDefaults).flatMap(([code, rule]) => enabled.has(code) ? rule.keys : []));
  const applications = catalogFixture().flatMap(app => {
    const extension = extensions.get(app.id);
    const entries = applicationCatalogSchema.element.shape.panelUses.parse([
      ...(app.panelUses ?? []), ...(extension?.panelUses ?? []),
    ])!;
    const panelUses = entries.filter(use => {
      const authUseId = "detailOf" in use && typeof use.detailOf === "string" && use.detailOf ? use.detailOf : use.id;
      return keys.has(`${app.id}/${authUseId}`);
    });
    const entryPaths = entries.length ? panelUses.map(use => use.path)
      : keys.has(`${app.id}/${app.entry.entryKey}`) ? [app.entry.path] : [];
    if (!entryPaths.length) return [];
    const home = app.entry.home && entryPaths.includes(app.entry.home) ? app.entry.home
      : panelUses.find(use => use.names)?.path ?? entryPaths[0];
    return [{ ...app, panelUses, entryPaths, entry: { ...app.entry, home },
      names: { ...app.names, ...extension?.names } }];
  });
  return applicationCatalogSchema.parse(applications);
}
