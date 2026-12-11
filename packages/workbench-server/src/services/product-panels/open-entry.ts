import { scanPanelContentAssetReferences } from "@ontomato/contracts/application-assets";
import {
  isApplicationPanelUse, type ApplicationEntryResolutionQuery, type ApplicationOpenResponse, type ApplicationPanelUse,
} from "@ontomato/contracts/product-panels";
import { findCurrentProducts, type CurrentProductRow } from "../../infrastructure/product-current";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { type DefinitionKind, definitionKinds, definitionVisibleInRange } from "./access";
import { applicationAssetsStore } from "../application-assets/store";
import { personalEntry } from "./application-use";
import type { CurrentProjectionBatchItem } from "./current";
import { openViaJava, type PanelReadRanges, type PanelReadVisibility } from "./java-panel-reads";
import { bundledPanelProjectionIds, panelDefinition, projectionDefinition } from "./render-definitions";

const openVisibility: readonly PanelReadVisibility[] = [
  { kind: "PANEL", verbs: ["USE"] }, { kind: "PROJECTION", verbs: ["USE"] }, { kind: "COMPONENT", verbs: ["USE"] },
];

function definitionUsable(kind: DefinitionKind, row: CurrentProductRow, visibility: PanelReadRanges, domainId: string) {
  return definitionVisibleInRange(row, visibility[definitionKinds[kind]].USE, domainId);
}

export async function openApplicationDefinitions(query: ApplicationEntryResolutionQuery, credentials: AssistantCredentials) {
  const { entry: admitted, viewer: owner, visibility } = await openViaJava(query, openVisibility, credentials);
  const { domainId } = owner;
  const personalized = await personalEntry(admitted, owner);
  const admittedUse = isApplicationPanelUse(admitted.use) ? admitted.use : null;
  const personalizedUse = isApplicationPanelUse(personalized.use) ? personalized.use : null;
  const hasPersonalOverride = admittedUse !== null && personalizedUse !== null && personalizedUse.panelId !== admittedUse.panelId;
  const { framePanelId } = admitted;
  const ids = [framePanelId, admittedUse?.panelId, hasPersonalOverride ? personalizedUse.panelId : undefined]
    .filter((id): id is string => id !== undefined);
  const panels = await findCurrentProducts(domainId, "panel", ids);

  // Entry openability (ENTER, frame/content panel existence, PANEL:USE) and menu filtering are owned by Java
  // ApplicationCatalog. Only a personal home-panel preference override (stored in Workbench) needs a fallback check
  // so an unavailable preference falls back to the admitted default home panel instead of blocking an openable entry.
  let entry = personalized;
  let use = personalizedUse;
  if (hasPersonalOverride) {
    const customRow = panels.get(personalizedUse.panelId);
    if (!customRow || !definitionUsable("panel", customRow, visibility, domainId)) {
      entry = admitted;
      use = admittedUse;
    }
  }

  const readAdmittedPanel = (id: string | undefined, inputs?: ApplicationPanelUse["inputs"]) => {
    if (id === undefined) return null;
    const row = panels.get(id);
    if (!row) throw new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE");
    const panel = panelDefinition(row, false);
    return { panel, projectionIds: bundledPanelProjectionIds(panel, inputs) };
  };
  const frame = readAdmittedPanel(framePanelId);
  const content = readAdmittedPanel(use?.panelId, use?.inputs);
  const needsAssets = [frame?.panel, content?.panel].some(
    panel => panel !== undefined && scanPanelContentAssetReferences(panel.content).all.length > 0,
  );
  const projectionIds = [...new Set([...(frame?.projectionIds ?? []), ...(content?.projectionIds ?? [])])];
  const [rows, rawAssets] = await Promise.all([
    findCurrentProducts(domainId, "projection", projectionIds),
    needsAssets ? applicationAssetsStore.listManifest(domainId, entry.applicationId) : Promise.resolve(undefined),
  ]);
  const applicationAssets = rawAssets && Object.keys(rawAssets).length > 0 ? rawAssets : undefined;
  const projections = new Map<string, CurrentProjectionBatchItem>(projectionIds.map(id => {
    const row = rows.get(id);
    if (!row) return [id, { ok: false, error: new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE") }];
    if (!definitionUsable("projection", row, visibility, domainId))
      return [id, { ok: false, error: new HttpError(403, "The projection cannot be used", "OBJECT_FORBIDDEN") }];
    return [id, { ok: true, projection: projectionDefinition(row, false) }];
  }));
  let pageSkillContext: ApplicationOpenResponse["pageSkillContext"];
  if (use && content) {
    pageSkillContext = {
      applicationId: entry.applicationId, entryKey: use.id, pageKey: use.pageKey,
      useId: use.id, panelId: use.panelId, path: use.path, memberPath: [],
    };
  }
  const componentUsable = (row: CurrentProductRow) => definitionUsable("component", row, visibility, domainId);
  return {
    owner,
    entry: { ...entry, pageSkillContext },
    frame, content, projections, componentUsable,
    ...(applicationAssets && { applicationAssets }),
  };
}
