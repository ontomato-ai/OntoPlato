import { randomUUID } from "node:crypto";
import { parseComponentPackageRef, parseComponentReference } from "@ontomato/contracts/component-reference";
import type { ComponentDeclaration } from "@ontomato/contracts/component-declaration";
import { workspaceExportSchema, workspaceSchema } from "@ontomato/contracts/workspaces";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { AssistantOwner } from "../assistant/store";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { findCurrentProducts } from "../../infrastructure/product-current";
import { requireObject } from "../product-governance/authorization";
import { currentDefinition, requireCurrentDefinitionUse } from "../product-panels/access";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { readPanelTypeTable } from "../product-panels/type-table";
import { assertAppBuilderAccess } from "./access";
import { appBuilderProjectStore } from "./project-store";
import { appRuntimeClient, authorizeBuilderProject } from "./project-service";
import { serializeApplicationSource } from "./source-codec";
import { applicationAssetsStore } from "../application-assets/store";
import { readCurrentAppSdkRelease } from "./sdk";
import {
  applyPackageRelocation,
  createApplicationPackage,
  inspectApplicationPackage,
  type ComponentDependencySource,
  type PackageDependency,
  type PackageSource,
} from "./application-package";
import {
  checkDirectSlotComponentCompatibility,
  checkProjectionComponentCompatibility,
  createOperatorComponentContext,
  type AvailableComponentCandidate,
} from "./component-dependencies";

export type DependencyCheckState = "available" | "missing" | "unavailable" | "incompatible" | "review";

export interface ComponentDependencyCandidate {
  componentId: string;
  source: ComponentDependencySource;
  label: string;
  packageRef?: string;
  compatible: boolean;
}

export interface PackageDependencyCheck extends PackageDependency {
  state: DependencyCheckState;
  candidates?: ComponentDependencyCandidate[];
  actionHint?: string;
  incompatibilityDetail?: string;
}

async function packageSdk() {
  const { manifest } = await readCurrentAppSdkRelease();
  return { version: manifest.version, executionContext: manifest.executionContext, hostTransport: manifest.hostTransport, messageBridge: manifest.messageBridge };
}

export async function exportBuilderPackage(owner: AssistantOwner, credentials: AssistantCredentials, appId: string) {
  await assertAppBuilderAccess(credentials);
  const ctx = await authorizeBuilderProject(owner, credentials, appId);
  if (ctx.published && !ctx.live?.applicationMeta.canMaintain) {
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
  return { kind: "file" as const, bytes: new Uint8Array(createApplicationPackage(name, files, await packageSdk(), credentials.locale)), suggestedName: `${appId}.zip`, mime: "application/zip" as const };
}

function collectComponentUsages(source: PackageSource, componentId: string) {
  const projections = source.projections.filter(item => item.input.componentId === componentId);
  const directSlots: Array<{ panelId: string; tag: string }> = [];
  for (const panel of source.panels) {
    for (const [tag, refId] of Object.entries(panel.input.manifest.components ?? {})) {
      if (refId === componentId) directSlots.push({ panelId: panel.id, tag });
    }
  }
  return { projections, directSlots };
}

function evaluateComponentCompatibility(
  source: PackageSource,
  originalComponentId: string,
  candidateComponentId: string,
  declaration: ComponentDeclaration,
): { compatible: boolean; issues: string[] } {
  const { projections, directSlots } = collectComponentUsages(source, originalComponentId);
  const issues: string[] = [];
  for (const projection of projections) {
    const issue = checkProjectionComponentCompatibility(projection.input, declaration);
    if (issue) issues.push(`projections/${projection.id}.json: ${issue.detail}`);
  }
  for (const slot of directSlots) {
    const issue = checkDirectSlotComponentCompatibility(candidateComponentId, declaration);
    if (issue) issues.push(`panels/${slot.panelId}/panel.json#manifest.components.${slot.tag}: ${issue.detail}`);
  }
  return { compatible: issues.length === 0, issues };
}

function rankComponentCandidates(
  source: PackageSource,
  originalComponentId: string,
  available: readonly AvailableComponentCandidate[],
): ComponentDependencyCandidate[] {
  const ref = parseComponentReference(originalComponentId);
  const targetMember = "memberName" in ref ? ref.memberName : undefined;
  const targetPackage = "packageName" in ref ? ref.packageName : undefined;
  const { projections, directSlots } = collectComponentUsages(source, originalComponentId);
  const needsProjectionData = projections.length > 0;
  const usedAsDirectSlot = directSlots.length > 0;

  const scored = available
    .filter(candidate => {
      if (usedAsDirectSlot && candidate.source === "sdk") return false;
      if (needsProjectionData && candidate.declaration.data === undefined) return false;
      return true;
    })
    .map(candidate => {
      const candidateRef = parseComponentReference(candidate.componentId);
      const { compatible } = evaluateComponentCompatibility(source, originalComponentId, candidate.componentId, candidate.declaration);
      let score = 0;
      if (candidate.componentId === originalComponentId) score += 100;
      if (candidate.source === ref.source) score += 20;
      if (targetPackage && "packageName" in candidateRef && candidateRef.packageName === targetPackage) score += 30;
      if (targetMember && "memberName" in candidateRef && candidateRef.memberName === targetMember) score += 40;
      if (compatible) score += 10;
      return {
        score,
        candidate: {
          componentId: candidate.componentId,
          source: candidate.source,
          label: candidate.label,
          ...(candidate.packageRef ? { packageRef: candidate.packageRef } : {}),
          compatible,
        },
      };
    })
    .filter(item => item.score > 0 || item.candidate.compatible)
    .sort((a, b) => b.score - a.score || a.candidate.componentId.localeCompare(b.candidate.componentId));

  return scored.slice(0, 8).map(item => item.candidate);
}

function rankPackageCandidates(
  originalPackageRef: string,
  available: readonly AvailableComponentCandidate[],
): ComponentDependencyCandidate[] {
  const { name } = parseComponentPackageRef(originalPackageRef);
  const packages = new Map<string, ComponentDependencyCandidate>();
  for (const item of available) {
    if (!item.packageRef || packages.has(item.packageRef)) continue;
    const parsed = parseComponentPackageRef(item.packageRef);
    if (parsed.scope !== "domain" && parsed.name !== name) continue;
    packages.set(item.packageRef, {
      componentId: item.packageRef,
      source: item.source,
      label: parsed.name,
      packageRef: item.packageRef,
      compatible: true,
    });
  }
  return [...packages.values()]
    .sort((a, b) => Number(b.componentId === originalPackageRef) - Number(a.componentId === originalPackageRef)
      || Number(b.source === "domain-package") - Number(a.source === "domain-package")
      || a.componentId.localeCompare(b.componentId))
    .slice(0, 8);
}

function importActionHint(
  locale: string | undefined,
  kind: "COMPONENT" | "COMPONENT_PACKAGE",
  source: ComponentDependencySource,
  state: DependencyCheckState,
): string | undefined {
  if (state === "available") return undefined;
  const zh = locale?.toLowerCase().startsWith("zh");
  const isDomain = source === "domain-package" || source === "domain-component";
  if (state === "review") {
    return zh
      ? "域内相对引用不会自动绑定（即使目标域存在同名且接线相同的条目）。请运行 component list 或查看组件目录，显式选定目标域条目并替换草稿中的 unconfirmed: 引用后再预览和发布。"
      : "Domain-relative references are never auto-bound even when a same-named, wiring-compatible entry exists. Run component list or inspect the catalogue, choose an explicit target-domain entry, and replace the unconfirmed: reference before previewing or publishing.";
  }
  if (state === "missing") {
    if (source === "domain-package") {
      return zh
        ? "目标域尚未安装该域组件包（不会自动安装，也不会回退到平台共享包）。请先在目标域安装组件包，或从目标域组件目录改选可用条目并替换 unconfirmed: 引用。"
        : "This domain component package is not installed in the target domain (it will not be auto-installed or fall back to a platform package). Install the package in the target domain or choose an available entry from the catalogue and replace the unconfirmed: reference.";
    }
    if (source === "domain-component") {
      return zh
        ? "目标域不存在该单件域组件。请先在目标域登记组件，或从目标域组件目录选定可用条目替换 unconfirmed: 引用。"
        : "This domain component does not exist in the target domain. Register it in the target domain or select an available catalogue entry and replace the unconfirmed: reference.";
    }
    if (kind === "COMPONENT_PACKAGE" || source === "platform-package") {
      return zh
        ? "当前部署尚未安装该平台共享组件包。请联系平台维护者安装该包，或改选当前可用的组件。"
        : "This platform component package is not installed in this deployment. Ask a platform maintainer to install it or switch to an available component.";
    }
    return zh
      ? "当前 SDK 未包含该组件，请核对目标环境版本或更换可用组件。"
      : "This component is not present in the current SDK. Check the target version or switch to an available component.";
  }
  if (state === "unavailable") {
    return zh
      ? `当前账号无权使用该${isDomain ? "目标域" : ""}组件（不会自动授权）。请联系管理员授予组件使用权，或从目标域组件目录改选有权使用的条目。`
      : "The current operator does not have USE permission for this component (permissions are not auto-granted). Request component USE access or choose an authorized entry from the catalogue.";
  }
  return zh
    ? "目标环境对应组件的声明与当前应用接线不兼容。请按不兼容说明调整投影/插槽接线，或改选兼容组件。"
    : "The target component declaration is incompatible with this application's wiring. Adjust the projection/slot wiring or select a compatible component.";
}

export async function inspectBuilderPackage(owner: AssistantOwner, credentials: AssistantCredentials, bytes: Buffer, locale?: string) {
  const effectiveLocale = locale ?? credentials.locale;
  const localizedCredentials = effectiveLocale === credentials.locale ? credentials : { ...credentials, locale: effectiveLocale };
  await assertAppBuilderAccess(localizedCredentials);
  const inspected = inspectApplicationPackage(bytes, await packageSdk(), effectiveLocale);
  const [componentCtx, types] = await Promise.all([
    createOperatorComponentContext(owner, localizedCredentials),
    readPanelTypeTable(owner, localizedCredentials),
  ]);

  let availableCandidatesPromise: Promise<AvailableComponentCandidate[]> | undefined;
  const getAvailableCandidates = () => {
    availableCandidatesPromise ??= componentCtx.listAvailableComponents();
    return availableCandidatesPromise;
  };

  const dependencyChecks: PackageDependencyCheck[] = await Promise.all(inspected.dependencies.map(async dependency => {
    let state: DependencyCheckState = "review";
    let candidates: ComponentDependencyCandidate[] | undefined;
    let actionHint: string | undefined;
    let incompatibilityDetail: string | undefined;

    if (dependency.kind === "COMPONENT_PACKAGE") {
      const source = dependency.source ?? (parseComponentPackageRef(dependency.id).scope === "domain" ? "domain-package" : "platform-package");
      const availability = await componentCtx.resolvePackage(dependency.id);
      if (source === "domain-package") {
        candidates = rankPackageCandidates(dependency.id, await getAvailableCandidates());
        state = availability.status === "missing"
          ? "missing"
          : availability.status === "forbidden"
            ? "unavailable"
            : "review";
      } else {
        state = availability.status === "available"
          ? "available"
          : availability.status === "forbidden"
            ? "unavailable"
            : "missing";
      }
      actionHint = importActionHint(effectiveLocale, "COMPONENT_PACKAGE", source, state);
      return {
        ...dependency,
        source,
        state,
        ...(candidates?.length ? { candidates } : {}),
        ...(actionHint ? { actionHint } : {}),
      };
    }

    if (dependency.kind === "COMPONENT") {
      const source = dependency.source ?? parseComponentReference(dependency.id).source;
      const isDomainRelative = source === "domain-package" || source === "domain-component";
      const availability = await componentCtx.resolveComponent(dependency.id);
      if (isDomainRelative) {
        candidates = rankComponentCandidates(inspected.source, dependency.id, await getAvailableCandidates());
      }
      if (availability.status === "missing") {
        state = "missing";
      } else if (availability.status === "forbidden") {
        state = "unavailable";
      } else {
        const compatibility = evaluateComponentCompatibility(inspected.source, dependency.id, dependency.id, availability.declaration);
        if (!compatibility.compatible) {
          state = "incompatible";
          incompatibilityDetail = compatibility.issues.join("; ");
        } else {
          // Same-named, wiring-compatible domain-relative entries must stay in review and require explicit selection.
          state = isDomainRelative ? "review" : "available";
        }
      }
      actionHint = importActionHint(effectiveLocale, "COMPONENT", source, state);
      return {
        ...dependency,
        source,
        state,
        ...(candidates?.length ? { candidates } : {}),
        ...(actionHint ? { actionHint } : {}),
        ...(incompatibilityDetail ? { incompatibilityDetail } : {}),
      };
    }

    if (dependency.kind === "OBJECT_TYPE") state = Object.hasOwn(types.objectTypes, dependency.id) ? "available" : "missing";
    if (dependency.kind === "PANEL" || dependency.kind === "PROJECTION") {
      const kind = dependency.kind === "PANEL" ? "panel" : "projection";
      const row = (await findCurrentProducts(owner.domainId, kind, [dependency.id])).get(dependency.id);
      state = "missing";
      if (row) {
        try { await requireCurrentDefinitionUse(kind, row, owner.domainId, localizedCredentials); state = "available"; }
        catch (error) { if (!(error instanceof HttpError) || error.status !== 403) throw error; state = "unavailable"; }
      }
    }
    return { ...dependency, state };
  }));
  return { ...inspected, dependencyChecks };
}

function formatDependencyLine(item: PackageDependencyCheck, zh: boolean, locale?: string): string[] {
  const dependencyState = (state: DependencyCheckState) => zh
    ? ({ available: "可用", missing: "缺失", unavailable: "无权访问", incompatible: "接线不兼容", review: "待确认" }[state] ?? state)
    : state;
  const sourceText = item.source ? tForLocale(locale, `panels.appBuilder.componentSource.${item.source}`) : undefined;
  const headerParts = [
    `${item.kind}: \`${item.id}\``,
    ...(sourceText ? [zh ? `来源：${sourceText}` : `source: ${sourceText}`] : []),
    dependencyState(item.state),
  ];
  const lines = [`- ${headerParts.join(" — ")}`];
  if (item.locations?.length) {
    lines.push(`  - ${zh ? "使用位置" : "Locations"}: ${item.locations.map(loc => `\`${loc}\``).join(", ")}`);
  }
  if (item.incompatibilityDetail) {
    lines.push(`  - ${zh ? "不兼容详情" : "Incompatibility"}: ${item.incompatibilityDetail}`);
  }
  if (item.candidates?.length) {
    const formattedCandidates = item.candidates.map(candidate => {
      const candSource = tForLocale(locale, `panels.appBuilder.componentSource.${candidate.source}`);
      const compat = zh
        ? (candidate.compatible ? "接线兼容" : "接线不兼容")
        : (candidate.compatible ? "compatible" : "incompatible");
      return `\`${candidate.componentId}\` (${candSource}, ${candidate.label}, ${compat})`;
    });
    lines.push(`  - ${zh ? "目标域候选" : "Target-domain candidates"}: ${formattedCandidates.join("; ")}`);
  }
  if (item.actionHint) {
    lines.push(`  - ${zh ? "操作提示" : "Action"}: ${item.actionHint}`);
  }
  return lines;
}

export async function importBuilderPackage(owner: AssistantOwner, credentials: AssistantCredentials, bytes: Buffer, locale?: string) {
  const effectiveLocale = locale ?? credentials.locale;
  const localizedCredentials = effectiveLocale === credentials.locale ? credentials : { ...credentials, locale: effectiveLocale };
  const inspected = await inspectBuilderPackage(owner, localizedCredentials, bytes, effectiveLocale);
  const appId = `app-${randomUUID()}`;
  const plan = await applicationCatalogueClient(localizedCredentials).relocateSource(appId, {
    entry: inspected.source.application.entry,
    panelUses: inspected.source.application.panelUses,
    ...(inspected.source.application.framePanelId ? { framePanelId: inspected.source.application.framePanelId } : {}),
    ...(inspected.source.application.delivery ? { delivery: inspected.source.application.delivery } : {}),
    ownedPanelIds: inspected.source.panels.map(row => row.id),
    ownedProjectionIds: inspected.source.projections.map(row => row.id),
  });
  const files = applyPackageRelocation(inspected.source, appId, plan);
  const zh = Boolean(effectiveLocale?.toLowerCase().startsWith("zh"));
  const dependencyLines = inspected.dependencyChecks.flatMap(item => formatDependencyLine(item, zh, effectiveLocale));
  files.push({ path: "IMPORT.md", encoding: "utf8", content: zh ? [
    "# 应用导入核对", "", `应用：${inspected.manifest.name}`, "",
    "这是独立的未发布草稿副本。请核对目标数据域的外部依赖，再预览并通过应用构建发布。",
    "不会复制业务记录、数据源连接、凭据、授权或对话；也不会自动安装组件包、自动授予权限或回退到平台共享包。分发或发布前，请核对源码中的固定值和自定义 URL。",
    "", "## 域内组件确认说明", "",
    "所有来源相对的域内组件与域包引用已在草稿源码（`projections/*.json`、`panels/*/panel.json`、`application.json`）中保留为未绑定占位符 `unconfirmed:<原引用>`。",
    "即使目标域存在同名且接线相同的条目，也不会自动绑定。**删除本文件（`IMPORT.md`）不会跳过确认**；请通过 `component list` 或组件目录显式选定目标域实际条目，替换源码中的 `unconfirmed:` 引用后再预览和发布。",
    "", "## 外部依赖", "", ...dependencyLines,
    "", "可用仅表示在当前操作者视角下核对通过，预览和发布时服务端仍会按当前操作者复核来源、使用权与接线兼容性；待确认、缺失、无权访问或不兼容项须先处理后才能预览与发布。",
    "", "## 标识与路径", "", "已为包内面板、投影、页面标识和入口路径重新分配独立标识。请核对代码中动态拼接的标识和 URL。",
  ].join("\n") : [
    "# Application import review", "", `Application: ${inspected.manifest.name}`, "",
    "This is an independent unpublished draft copy. Review all external dependencies in the target domain, then preview and publish using App Builder.",
    "Business data, data connections, credentials, grants and conversation history are not copied. Component packages are never auto-installed, permissions are never auto-granted, and domain packages never fall back to platform packages. Review any literal values or URLs in the source before sharing or publishing.",
    "", "## Domain component confirmation", "",
    "All domain-relative component and domain-package references are preserved as unbound `unconfirmed:<originalRef>` placeholders at their usage locations (`projections/*.json`, `panels/*/panel.json`, `application.json`).",
    "Even when a same-named, wiring-compatible entry exists in the target domain, it is never auto-bound. **Deleting this file (`IMPORT.md`) does not confirm dependencies or bypass server checks.** Run `component list` or inspect the component catalogue in the target domain, select the actual entry, and replace each `unconfirmed:` reference before previewing or publishing.",
    "", "## External dependencies", "", ...dependencyLines,
    "", "Available means the dependency passed inspection for the current operator; preview and publication still re-verify source, USE permission, and wiring compatibility on the server. Resolve all review, missing, unavailable, and incompatible entries before previewing or publishing.",
    "", "## Relocation", "", "Owned panel and projection identifiers, page keys, and declared entry paths were reassigned. Review dynamically constructed IDs and URLs in application code.",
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
