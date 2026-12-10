import { panelManifestSchema } from "@ontomato/contracts/panel-manifest";
import { panelUsePath, type ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { allowsStandalone } from "@ontomato/contracts/platform-identity";
import {
  APPLICATION_OPEN_PATH, applicationEntryResolutionQuerySchema, applicationOpenResponseSchema, isApplicationPanelUse,
} from "@ontomato/contracts/product-panels";
import { productApplicationCatalog } from "./application-catalog";
import ontologyFrameSource from "../../../../../../packages/ontology-manager/resources/builtin-panels/ontology-frame/panel.json";
import ontologyFrameHtml from "../../../../../../packages/ontology-manager/resources/builtin-panels/ontology-frame/panel.html?raw";
import ontologyFrameModule from "../../../../../../packages/ontology-manager/resources/builtin-panels/ontology-frame/panel.mjs?raw";
import platformFrameSource from "../../../../../../packages/platform-shell/resources/builtin-panels/platform-frame/panel.json";
import platformFrameHtml from "../../../../../../packages/platform-shell/resources/builtin-panels/platform-frame/panel.html?raw";
import platformFrameModule from "../../../../../../packages/platform-shell/resources/builtin-panels/platform-frame/panel.mjs?raw";
import personalWorkspaceSource from "../../../../../../packages/platform-shell/resources/builtin-panels/personal-workspace/panel.json";
import personalWorkspaceHtml from "../../../../../../packages/platform-shell/resources/builtin-panels/personal-workspace/panel.html?raw";
import personalWorkspaceModule from "../../../../../../packages/platform-shell/resources/builtin-panels/personal-workspace/panel.mjs?raw";
import publishedMcpPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/published-mcp/panel.json";
import publishedMcpPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/published-mcp/panel.html?raw";
import publishedMcpPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/published-mcp/panel.mjs?raw";
import externalMcpPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/external-mcp/panel.json";
import externalMcpPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/external-mcp/panel.html?raw";
import externalMcpPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/external-mcp/panel.mjs?raw";
import membersPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-members/panel.json";
import membersPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-members/panel.html?raw";
import membersPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-members/panel.mjs?raw";
import memberDetailPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-member-detail/panel.json";
import userAttributesPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-user-attributes/panel.json";
import userAttributesPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-user-attributes/panel.html?raw";
import userAttributesPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-user-attributes/panel.mjs?raw";
import memberDetailPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-member-detail/panel.html?raw";
import memberDetailPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-member-detail/panel.mjs?raw";
import orgPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-organization/panel.json";
import orgPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-organization/panel.html?raw";
import orgPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-organization/panel.mjs?raw";
import rolesPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-roles/panel.json";
import rolesPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-roles/panel.html?raw";
import rolesPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-roles/panel.mjs?raw";
import roleDetailPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-role-detail/panel.json";
import roleDetailPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-role-detail/panel.html?raw";
import roleDetailPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-role-detail/panel.mjs?raw";
import policiesPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policies/panel.json";
import policiesPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policies/panel.html?raw";
import policiesPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policies/panel.mjs?raw";
import policyDetailPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policy-detail/panel.json";
import policyDetailPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policy-detail/panel.html?raw";
import policyDetailPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policy-detail/panel.mjs?raw";
import dataBrowserPanelSource from "../../../../../../packages/ontology-manager/resources/builtin-panels/data-browser/panel.json";
import dataBrowserPanelHtml from "../../../../../../packages/ontology-manager/resources/builtin-panels/data-browser/panel.html?raw";
import dataBrowserPanelModule from "../../../../../../packages/ontology-manager/resources/builtin-panels/data-browser/panel.mjs?raw";
import appBuilderPanelSource from "../../../../../../packages/workbench-ui/resources/builtin-panels/app-builder/panel.json";
import appBuilderPanelHtml from "../../../../../../packages/workbench-ui/resources/builtin-panels/app-builder/panel.html?raw";
import appBuilderPanelModule from "../../../../../../packages/workbench-ui/resources/builtin-panels/app-builder/panel.mjs?raw";
import schedulesPanelSource from "../../../../../../packages/platform-schedules/resources/builtin-panels/schedules/panel.json";
import schedulesPanelHtml from "../../../../../../packages/platform-schedules/resources/builtin-panels/schedules/panel.html?raw";
import schedulesPanelModule from "../../../../../../packages/platform-schedules/resources/builtin-panels/schedules/panel.mjs?raw";

/** Native applications use the same declarations as the product assembly. */
export function productCatalogFixture(codes: string[]) {
  return productApplicationCatalog(codes);
}

const STAMP = "2026-11-23T00:00:00.000Z";
const memberCount = ontologyFrameSource.manifest.members.members;

function buildFrameRecord(
  id: string,
  name: string,
  source: { manifest: { state: Record<string, unknown>; members: Record<string, Record<string, unknown>> }; content: { messages: Record<string, Record<string, string>> } },
  html: string,
  module: string,
) {
  const members = Object.fromEntries(
    Object.entries(source.manifest.members).map(([key, member]) => [
      key,
      "id" in member && typeof member.id === "string"
        ? { target: { projectionId: member.id } }
        : member,
    ]),
  );
  const projections = Object.fromEntries(
    Object.values(source.manifest.members)
      .filter((member): member is { id: string; component?: string; config?: Record<string, unknown> } => "id" in member && typeof member.id === "string")
      .map((member) => [
        member.id,
        {
          status: "ready" as const,
          projection: {
            id: member.id,
            name: member.id,
            description: "",
            visibility: "platform" as const,
            domainId: null,
            ownerId: null,
            editable: false as const,
            revision: 1,
            createdAt: STAMP,
            updatedAt: STAMP,
            componentId: `@ontomato/sdk:${member.component ?? "PanelData"}`,
            inputs: {},
            outputs: {},
            config: member.config ?? {},
            data: member.component === "InstanceGraph"
              ? {
                  overview: { source: { type: { kind: "PlatformObjectType" as const, id: "platform:ObjectType" } }, read: "instanceGraphOverview", params: {} },
                  neighbors: { source: { type: { kind: "PlatformObjectType" as const, id: "platform:ObjectType" } }, read: "instanceNeighbors", params: {} },
                }
              : member.component === "ConversationEntry" || (member.component === "GroupedGrid" && !("data" in member && member.data && "rows" in (member.data as Record<string, unknown>)))
                ? {}
                : {
                    rows: member.id === memberCount.id
                      ? {
                          source: { type: { kind: "PlatformObjectType" as const, id: memberCount.type } },
                          read: memberCount.data.rows,
                          params: {},
                        }
                      : { source: { type: { kind: "PlatformObjectType" as const, id: "platform:ObjectType" } }, read: "list", params: {} },
                  },
          },
        },
      ]),
  );
  const panel = {
    id,
    name,
    description: name,
    visibility: "platform" as const,
    domainId: null,
    ownerId: null,
    editable: false as const,
    revision: 1,
    createdAt: STAMP,
    updatedAt: STAMP,
    content: { html, module, messages: source.content.messages },
    manifest: panelManifestSchema.parse({ state: source.manifest.state, members }),
  };
  return { panel, projections };
}

const FRAME_PANELS = new Map([
  ["builtin-product-ontology-frame", buildFrameRecord("builtin-product-ontology-frame", "本体管理器外框", ontologyFrameSource as never, ontologyFrameHtml, ontologyFrameModule)],
  ["builtin-product-platform-frame", buildFrameRecord("builtin-product-platform-frame", "平台通用应用外框", platformFrameSource as never, platformFrameHtml, platformFrameModule)],
  ["builtin-product-personal-workspace", buildFrameRecord("builtin-product-personal-workspace", "个人工作台", personalWorkspaceSource as never, personalWorkspaceHtml, personalWorkspaceModule)],
  ["builtin-product-published-mcp", buildFrameRecord("builtin-product-published-mcp", "对外 MCP 服务", publishedMcpPanelSource as never, publishedMcpPanelHtml, publishedMcpPanelModule)],
  ["builtin-product-external-mcp", buildFrameRecord("builtin-product-external-mcp", "外部 MCP 服务", externalMcpPanelSource as never, externalMcpPanelHtml, externalMcpPanelModule)],
  ["builtin-product-governance-members", buildFrameRecord("builtin-product-governance-members", "成员", membersPanelSource as never, membersPanelHtml, membersPanelModule)],
  ["builtin-product-governance-member-detail", buildFrameRecord("builtin-product-governance-member-detail", "成员详情", memberDetailPanelSource as never, memberDetailPanelHtml, memberDetailPanelModule)],
  ["builtin-product-governance-user-attributes", buildFrameRecord("builtin-product-governance-user-attributes", "用户属性", userAttributesPanelSource as never, userAttributesPanelHtml, userAttributesPanelModule)],
  ["builtin-product-governance-organization", buildFrameRecord("builtin-product-governance-organization", "组织架构", orgPanelSource as never, orgPanelHtml, orgPanelModule)],
  ["builtin-product-governance-roles", buildFrameRecord("builtin-product-governance-roles", "角色", rolesPanelSource as never, rolesPanelHtml, rolesPanelModule)],
  ["builtin-product-governance-role-detail", buildFrameRecord("builtin-product-governance-role-detail", "角色详情", roleDetailPanelSource as never, roleDetailPanelHtml, roleDetailPanelModule)],
  ["builtin-product-governance-policies", buildFrameRecord("builtin-product-governance-policies", "权限策略", policiesPanelSource as never, policiesPanelHtml, policiesPanelModule)],
  ["builtin-product-governance-policy-detail", buildFrameRecord("builtin-product-governance-policy-detail", "权限策略详情", policyDetailPanelSource as never, policyDetailPanelHtml, policyDetailPanelModule)],
  ["builtin-product-data-browser", buildFrameRecord("builtin-product-data-browser", "对象浏览器", dataBrowserPanelSource as never, dataBrowserPanelHtml, dataBrowserPanelModule)],
  ["builtin-product-app-builder", buildFrameRecord("builtin-product-app-builder", "应用构建", appBuilderPanelSource as never, appBuilderPanelHtml, appBuilderPanelModule)],
  ["builtin-product-scheduled-tasks", buildFrameRecord("builtin-product-scheduled-tasks", "定时任务", schedulesPanelSource as never, schedulesPanelHtml, schedulesPanelModule)],
]);

/** Minimal built-in frame-panel and entry-resolution responses for product tests; return null to fall back to the original stub. */
export function matchProductPanelApi(url: URL, method: string, codes: string[], body?: { reads: ProductPanelReadRequest[] }): Response | null {
  const apiPath = url.pathname.replace(/^(?:\/wenshu)?\/api(?=\/)/, "");
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

  if (method === "GET" && apiPath === "/platform/home/panel") {
    return json({ panel: null });
  }
  if (method === "POST" && apiPath === "/product-panels/personal-state/read") {
    return json({ values: {} });
  }
  if (method === "PUT" && apiPath === "/product-panels/personal-state") {
    return json({ values: {} });
  }
  if (method === "POST" && apiPath === "/product-panels/read") {
    return json({ status: "empty" });
  }
  if (method === "POST" && apiPath === "/product-panels/read-batch" && body) {
    return json({
      results: body.reads.map((read) => read.source.kind === "frame" && read.memberPath[0]?.member === "members"
        ? { status: "ready", value: { rows: [], total: 7 } }
        : { status: "empty" }),
    });
  }
  if (method === "GET" && apiPath === APPLICATION_OPEN_PATH) {
    const query = applicationEntryResolutionQuerySchema.parse(Object.fromEntries(url.searchParams));
    for (const app of productCatalogFixture(codes)) {
      const uses = app.panelUses ?? [];
      const matched = uses.find(use =>
        "path" in query ? panelUsePath(use.path) === query.path : app.id === query.applicationId && use.id === query.useId
      );
      if (!matched) continue;
      const framePanelId = app.framePanelId ?? "builtin-product-platform-frame";
      const menuUses = uses.filter(use => use.inMenu !== false);
      return json(applicationOpenResponseSchema.parse({
        applicationId: app.id,
        use: matched,
        framePanelId,
        allowStandalone: allowsStandalone(app),
        frame: FRAME_PANELS.get(framePanelId) ?? null,
        content: isApplicationPanelUse(matched) ? FRAME_PANELS.get(matched.panelId) ?? null : null,
        menu: {
          names: app.names,
          singleEntry: app.singleEntry ?? menuUses.length <= 1,
          groups: app.groups ?? [],
          panelUses: menuUses,
        },
      }));
    }
    return json({ error: { code: "PANEL_ENTRY_UNAVAILABLE", message: "Entry not found" } }, 404);
  }
  if (method === "GET" && apiPath === "/data-query/platform/applications") {
    const apps = productCatalogFixture(codes);
    if (url.searchParams.get("purpose") === "navigation") {
      return json({ success: true, data: apps.map(({ panelUses: _omitted, ...summary }) => summary) });
    }
    return json({ success: true, data: apps });
  }
  const appUsesMatch = apiPath.match(/^\/data-query\/platform\/applications\/([^/]+)\/panel-uses$/);
  if (appUsesMatch) {
    const appId = decodeURIComponent(appUsesMatch[1]!);
    const app = productCatalogFixture(codes).find((entry) => entry.id === appId);
    if (app) {
      return json({
        success: true,
        data: { applicationId: app.id, entry: app.entry, panelUses: app.panelUses ?? [] },
      });
    }
  }
  const appMatch = apiPath.match(/^\/data-query\/platform\/applications\/([^/]+)$/);
  if (method === "GET" && appMatch && appMatch[1] !== "resolve-entry" && !url.searchParams.has("purpose")) {
    const appId = decodeURIComponent(appMatch[1]!);
    const app = productCatalogFixture(codes).find((entry) => entry.id === appId);
    return app ? json({ success: true, data: app })
      : json({ success: false, error: { message: "Application not found" } }, 404);
  }
  const panelMatch = apiPath.match(/^\/product-panels\/([^/]+)(\/snapshot)?$/);
  if (panelMatch) {
    const panelId = decodeURIComponent(panelMatch[1]!);
    const isSnapshot = Boolean(panelMatch[2]);
    const frame = FRAME_PANELS.get(panelId);
    if (frame) {
      if (isSnapshot) {
        return json({
          panel: { id: panelId, revision: frame.panel.revision },
          projections: Object.keys(frame.projections).map((projectionId) => ({ id: projectionId, revision: 1 })),
        });
      }
      return json({ panel: frame.panel, projections: frame.projections });
    }
    return null;
  }
  return null;
}
