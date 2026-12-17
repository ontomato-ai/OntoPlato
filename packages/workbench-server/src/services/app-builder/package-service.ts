import { workspaceExportSchema, workspaceSchema } from "@ontomato/contracts/workspaces";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { AssistantOwner } from "../assistant/store";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { findCurrentProducts } from "../../infrastructure/product-current";
import { requireObject } from "../product-governance/authorization";
import { currentDefinition } from "../product-panels/access";
import { authorizeBuilderProject } from "./project-service";
import { serializeApplicationSource } from "./source-codec";
import { applicationAssetsStore } from "../application-assets/store";
import { readCurrentAppSdkRelease } from "./sdk";

async function packageSdk() {
  const { manifest } = await readCurrentAppSdkRelease();
  return { version: manifest.version, executionContext: manifest.executionContext, hostTransport: manifest.hostTransport, messageBridge: manifest.messageBridge };
}

export async function readApplicationExport(owner: AssistantOwner, credentials: AssistantCredentials, appId: string) {
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  if (ctx.published && (!ctx.live?.applicationMeta.canMaintain || ctx.live?.applicationMeta.canEditEntries === false)) {
    throw new HttpError(403, tForLocale(credentials.locale, "panels.appBuilder.exportForbidden"), "FORBIDDEN", undefined, { localized: true });
  }
  const name = localizedApplicationText(ctx.metadata.names, credentials.locale ?? "en") ?? appId;
  // Export one immutable committed snapshot; never mix in an agent's in-progress edits.
  let files;
  if (ctx.project) {
    const workspace = workspaceSchema.parse(await ctx.runtime.request(`/v1/workspaces/${ctx.project.workspaceId}`));
    files = workspaceExportSchema.parse(await ctx.runtime.request(`/v1/workspaces/${ctx.project.workspaceId}/export`, "POST", { commit: workspace.headCommit })).files;
  } else {
    for (const [kind, resources] of [["panel", ctx.live!.snapshot.panels], ["projection", ctx.live!.snapshot.projections]] as const) {
      const rows = await findCurrentProducts(owner.domainId, kind, resources.map(resource => resource.id));
      for (const resource of resources) {
        const row = rows.get(resource.id);
        if (!row) {
          throw new HttpError(404, tForLocale(credentials.locale, "panels.appBuilder.exportResourceUnavailable"), "PRODUCT_UNAVAILABLE", undefined, { localized: true });
        }
        await requireObject({ ...currentDefinition(kind, row, owner.domainId), verb: "VIEW" }, credentials);
      }
    }
    files = serializeApplicationSource({ ...ctx.live!.snapshot, assets: await applicationAssetsStore.listAll(owner.domainId, appId) });
  }
  return { name, files, sdk: await packageSdk(), published: ctx.published };
}
