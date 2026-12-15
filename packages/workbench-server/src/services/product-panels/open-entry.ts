import {
  isApplicationPanelUse, type ApplicationEntryResolutionQuery, type ApplicationOpenResponse, type ApplicationPanelUse,
} from "@ontomato/contracts/product-panels";
import { findCurrentProducts, type CurrentProductRow } from "../../infrastructure/product-current";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { type DefinitionKind, definitionKinds, definitionVisibleInRange } from "./access";
import { resolvePanelAssetContext } from "../application-assets/panel-assets";
import { personalEntry } from "./application-use";
import type { CurrentProjectionBatchItem } from "./current";
import { openViaJava, type PanelReadRanges, type PanelReadVisibility } from "./java-panel-reads";
import { bundledPanelProjectionIds, panelDefinition, projectionDefinition } from "./render-definitions";

const openVisibility: readonly PanelReadVisibility[] = [
  { kind: "PROJECTION", verbs: ["USE"] }, { kind: "COMPONENT", verbs: ["USE"] },
];

function definitionUsable(kind: Exclude<DefinitionKind, "panel">, row: CurrentProductRow, visibility: PanelReadRanges, domainId: string) {
  return definitionVisibleInRange(row, visibility[definitionKinds[kind]].USE, domainId);
}

export async function openApplicationDefinitions(query: ApplicationEntryResolutionQuery, credentials: AssistantCredentials) {
  const { entry: admitted, viewer: owner, visibility } = await openViaJava(query, openVisibility, credentials);
  const { domainId } = owner;
  // Entry openability (ENTER, frame/content panel existence, PANEL:USE) and menu filtering are owned solely by Java
  // ApplicationCatalog. A personal home-panel preference override asks the same admit-entry decision in `personalEntry`.
  const entry = await personalEntry(admitted, owner, credentials);
  const use = isApplicationPanelUse(entry.use) ? entry.use : null;

  const { framePanelId } = admitted;
  const ids = [framePanelId, use?.panelId].filter((id): id is string => id !== undefined);
  const panels = await findCurrentProducts(domainId, "panel", ids);

  const readAdmittedPanel = (id: string | undefined, inputs?: ApplicationPanelUse["inputs"]) => {
    if (id === undefined) return null;
    const row = panels.get(id);
    if (!row) throw new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE");
    const panel = panelDefinition(row, false);
    return { panel, projectionIds: bundledPanelProjectionIds(panel, inputs) };
  };
  const frame = readAdmittedPanel(framePanelId);
  const content = readAdmittedPanel(use?.panelId, use?.inputs);
  const projectionIds = [...new Set([...(frame?.projectionIds ?? []), ...(content?.projectionIds ?? [])])];
  const isPersonalHome = entry.applicationId === "home" && use?.id === "home";
  const [rows, frameAssets, contentAssets] = await Promise.all([
    findCurrentProducts(domainId, "projection", projectionIds),
    frame ? resolvePanelAssetContext(domainId, entry.applicationId, frame.panel) : Promise.resolve(null),
    content ? resolvePanelAssetContext(domainId, entry.applicationId, content.panel, { useOwningApplication: isPersonalHome }) : Promise.resolve(null),
  ]);
  const withAssets = <T extends NonNullable<typeof content>>(root: T | null, assets: Awaited<typeof contentAssets>) => {
    if (!root) return null;
    const assetApplicationId = assets && assets.assetApplicationId !== entry.applicationId
      ? assets.assetApplicationId
      : undefined;
    return {
      ...root,
      ...(assets?.applicationAssets && { applicationAssets: assets.applicationAssets }),
      ...(assetApplicationId && { assetApplicationId }),
    };
  };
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
    frame: withAssets(frame, frameAssets),
    content: withAssets(content, contentAssets),
    projections, componentUsable,
  };
}
