import { randomUUID } from "node:crypto";
import { workspaceExportSchema, workspaceSchema } from "@ontomato/contracts/workspaces";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { AssistantOwner } from "../assistant/store";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { findCurrentProducts } from "../../infrastructure/product-current";
import { requireObject } from "../product-governance/authorization";
import { currentDefinition, requireCurrentDefinitionUse } from "../product-panels/access";
import { readPanelComponentCatalogue } from "../product-panels/component-catalogue";
import { readPanelTypeTable } from "../product-panels/type-table";
import { assertAppBuilderAccess } from "./access";
import { appBuilderProjectStore } from "./project-store";
import { appRuntimeClient, authorizeBuilderProject } from "./project-service";
import { serializeApplicationSource } from "./source-codec";
import { applicationAssetsStore } from "../application-assets/store";
import { readCurrentAppSdkRelease } from "./sdk";
import { createApplicationPackage, inspectApplicationPackage, relocatePackageSource } from "./application-package";

async function packageSdk() {
  const { manifest } = await readCurrentAppSdkRelease();
  return { version: manifest.version, executionContext: manifest.executionContext, hostTransport: manifest.hostTransport, messageBridge: manifest.messageBridge };
}

export async function exportBuilderPackage(owner: AssistantOwner, credentials: AssistantCredentials, appId: string) {
  await assertAppBuilderAccess(credentials);
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  if (ctx.published && !ctx.live?.applicationMeta.canMaintain) throw new HttpError(403, "Application export requires maintenance access", "FORBIDDEN");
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
        if (!row) throw new HttpError(404, "An application resource is unavailable", "PRODUCT_UNAVAILABLE");
        await requireObject({ ...currentDefinition(kind, row, owner.domainId), verb: "VIEW" }, credentials);
      }
    }
    files = serializeApplicationSource({ ...ctx.live!.snapshot, assets: await applicationAssetsStore.listAll(owner.domainId, appId) });
  }
  return { kind: "file" as const, bytes: new Uint8Array(createApplicationPackage(name, files, await packageSdk())), suggestedName: `${appId}.zip`, mime: "application/zip" as const };
}

export async function inspectBuilderPackage(owner: AssistantOwner, credentials: AssistantCredentials, bytes: Buffer) {
  await assertAppBuilderAccess(credentials);
  const inspected = inspectApplicationPackage(bytes, await packageSdk());
  const [components, types] = await Promise.all([readPanelComponentCatalogue(), readPanelTypeTable(owner, credentials)]);
  const dependencyChecks = await Promise.all(inspected.dependencies.map(async dependency => {
    let state = "review";
    if (dependency.kind === "COMPONENT" && dependency.id.startsWith("@ontomato/sdk:")) state = components.components.has(dependency.id) ? "available" : "missing";
    if (dependency.kind === "OBJECT_TYPE") state = Object.hasOwn(types.objectTypes, dependency.id) ? "available" : "missing";
    if (dependency.kind === "PANEL" || dependency.kind === "PROJECTION") {
      const kind = dependency.kind === "PANEL" ? "panel" : "projection";
      const row = (await findCurrentProducts(owner.domainId, kind, [dependency.id])).get(dependency.id);
      state = "missing";
      if (row) {
        try { await requireCurrentDefinitionUse(kind, row, owner.domainId, credentials); state = "available"; }
        catch (error) { if (!(error instanceof HttpError) || error.status !== 403) throw error; state = "unavailable"; }
      }
    }
    return { ...dependency, state };
  }));
  return { ...inspected, dependencyChecks };
}

export async function importBuilderPackage(owner: AssistantOwner, credentials: AssistantCredentials, bytes: Buffer) {
  const inspected = await inspectBuilderPackage(owner, credentials, bytes);
  const appId = `app-${randomUUID()}`;
  const files = relocatePackageSource(inspected.source, appId);
  const zh = credentials.locale?.startsWith("zh");
  const dependencyState = (state: string) => zh ? ({ available: "可用", missing: "缺失", unavailable: "无权访问", review: "待核对" }[state] ?? state) : state;
  files.push({ path: "IMPORT.md", encoding: "utf8", content: zh ? [
    "# 应用导入核对", "", `应用：${inspected.manifest.name}`, "",
    "这是独立的未发布副本。请核对目标数据域的外部依赖，再预览并通过应用构建发布。",
    "不会复制业务记录、数据源连接、凭据、授权或对话。分发或发布前，请核对源码中的固定值和自定义 URL。",
    "", "## 外部依赖", "", ...inspected.dependencyChecks.map(item => `- ${item.kind}: ${item.id} — ${dependencyState(item.state)}`),
    "", "可用仅表示找到了声明的资源，兼容性和授权仍由发布流程校验；待核对表示需要在预览或发布时由对应能力进一步校验。",
    "", "## 标识与路径", "", "已为包内面板、投影重新分配标识和入口路径。请核对代码中动态拼接的标识和 URL。",
  ].join("\n") : [
    "# Application import review", "", `Application: ${inspected.manifest.name}`, "",
    "This is an independent unpublished copy. Review all external dependencies in the target domain, then preview and publish using App Builder.",
    "Business data, data connections, credentials, grants and conversation history are not included as platform records. Review any literal values or URLs in the source before sharing or publishing.",
    "", "## External dependencies", "", ...inspected.dependencyChecks.map(item => `- ${item.kind}: ${item.id} — ${item.state}`),
    "", "Available means the declared resource was found; publication still verifies compatibility and authorization. Review means the owner will validate this dependency during preview or publication.",
    "", "## Relocation", "", "Owned panel and projection identifiers and declared entry paths were reassigned. Review dynamically constructed IDs and URLs in application code.",
  ].join("\n") });
  const runtime = appRuntimeClient(owner, appId);
  const workspace = workspaceSchema.parse(await runtime.request("/v1/workspaces", "POST", { name: inspected.manifest.name }));
  try {
    await runtime.request(`/v1/workspaces/${workspace.id}/import`, "POST", { files, message: "Import portable application package" });
    const { names, descriptions, icon } = inspected.source.application.declaration;
    await appBuilderProjectStore.insertProject({ domainId: owner.domainId, appId, workspaceId: workspace.id, createdBy: owner.userId, draftMeta: { names, descriptions, icon } });
  } catch (error) {
    await runtime.request(`/v1/workspaces/${workspace.id}`, "DELETE").catch(() => undefined);
    throw error;
  }
  return { appId, name: inspected.manifest.name, dependencyCount: inspected.dependencies.length };
}
