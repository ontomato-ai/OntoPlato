import { randomUUID } from "node:crypto";
import { applicationMetadataSchema } from "@ontomato/contracts/application-metadata";
import { PERSONAL_DEPENDENCIES_BLOCK_PROMOTION, personalBoardPromotionBlockedSchema } from "@ontomato/contracts/platform-home";
import { extractPanelReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import { productPanelInputSchema, productProjectionInputSchema } from "@ontomato/contracts/product-panels";
import { personalProductStorage } from "../../infrastructure/personal-product-storage-client";
import { getPersonalProducts } from "./records";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { createDraftProject } from "../app-builder/project-service";
import { mapApplicationLiterals } from "../app-builder/application-package";
import { serializeApplicationSource } from "../app-builder/source-codec";
import { requireObject } from "../product-governance/authorization";
import type { PanelOperationActor } from "../product-panels/server-operations";
import { requirePersonalBoardLogin } from "./identity";

function replaceProjectionIds(value: unknown, ids: ReadonlyMap<string, string>): unknown {
  if (Array.isArray(value)) return value.map(item => replaceProjectionIds(item, ids));
  if (value !== null && typeof value === "object")
    return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, replaceProjectionIds(child, ids)]));
  return typeof value === "string" ? ids.get(value) ?? value : value;
}

export async function promotePersonalBoard({ owner, credentials }: PanelOperationActor, { panelId, name }: { panelId: string; name?: string }) {
  requirePersonalBoardLogin(credentials);
  const { items: [record] } = await personalProductStorage.get({ domainId: owner.domainId,
    keys: [{ kind: "PANEL", id: panelId }], includeReferences: true, includeDependencies: true }, credentials);
  if (!record) throw new HttpError(404, "Personal board not found", "PERSONAL_BOARD_UNAVAILABLE");
  const definition = productPanelInputSchema.parse(record.definition);
  const references = extractPanelReferenceEdges(definition);
  const directIds = new Set(references.filter(edge => edge.targetKind === "PROJECTION").map(edge => edge.targetId));
  const childIds = [...new Set(references.filter(edge => edge.targetKind === "PANEL").map(edge => edge.targetId))];
  const dependencies = record.personalDependencies!;
  const blocked = dependencies.filter(dependency => dependency.kind !== "PROJECTION" || !directIds.has(dependency.id));
  const refuse = (blocked: typeof dependencies) => {
    const details = personalBoardPromotionBlockedSchema.parse({ code: PERSONAL_DEPENDENCIES_BLOCK_PROMOTION, dependencies: blocked });
    throw new HttpError(409, tForLocale(credentials.locale, "personalBoard.promotionBlocked"), details.code, details, { localized: true });
  };
  if (blocked.length) refuse(blocked);
  if (childIds.length) {
    const children = await getPersonalProducts(owner, credentials, childIds.map(id => ({ kind: "PANEL", id })));
    if (children.items.length) refuse(children.items.map(({ id, name }) => ({ kind: "PANEL", id, name })));
  }
  const keys = dependencies.map(({ id }) => ({ kind: "PROJECTION" as const, id }));
  const { items } = keys.length ? await getPersonalProducts(owner, credentials, keys) : { items: [] };
  if (items.length !== keys.length)
    throw new HttpError(409, "Personal board dependencies changed", "REVISION_CONFLICT");
  const remaining = items.flatMap(item => item.personalDependencies!);
  if (remaining.length) refuse(remaining);
  const ids = new Map(keys.map(({ id }) => [id, `projection-${randomUUID()}`]));
  const projections = items.map(item => ({
    id: ids.get(item.id)!, revision: 0,
    input: productProjectionInputSchema.parse(replaceProjectionIds(item.definition, ids)),
  }));
  const publicPanelId = `panel-${randomUUID()}`;
  const boardName = name ?? record.name;
  const panel = productPanelInputSchema.parse({
    ...definition, name: boardName, manifest: replaceProjectionIds(definition.manifest, ids),
    content: {
      ...definition.content,
      html: mapApplicationLiterals(definition.content.html, value => ids.get(value) ?? value),
      ...(definition.content.module !== undefined && { module: mapApplicationLiterals(definition.content.module, value => ids.get(value) ?? value) }),
    },
  });
  // A draft is still subject to the public creation gates. Publication uses the App Builder's ordinary source path.
  await requireObject({ save: "APPLICATION" }, credentials);
  await requireObject({ save: "PANEL" }, credentials);
  if (projections.length) await requireObject({ save: "PROJECTION" }, credentials);
  const { appId } = await createDraftProject(owner, credentials, { name: boardName }, (appId, draftMeta) => {
    const path = `/applications/${appId}`;
    const declaration = applicationMetadataSchema.parse({ ...draftMeta, groups: [] });
    return serializeApplicationSource({
      kind: "panel", appId,
      application: { declaration, entry: { renderer: "panels", path },
        panelUses: [{ id: "board", pageKey: "board", panelId: publicPanelId, path: `${path}/board`, names: declaration.names }],
        initialOpenEntryIds: [],
      },
      panels: [{ id: publicPanelId, input: panel, revision: 0 }], projections, assets: [],
    });
  });
  return { applicationId: appId, panelId: publicPanelId };
}
