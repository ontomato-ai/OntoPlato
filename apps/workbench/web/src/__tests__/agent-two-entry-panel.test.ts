import { productProjectionSchema } from "@ontomato/contracts/product-panels";
import { EditorView } from "../../../../../packages/foundation-ui/node_modules/@codemirror/view";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick, onBeforeUnmount } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { provideUnsavedChanges } from "@ontomato/platform-shell";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import type { ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { panelAddress } from "@ontomato/contracts/panel-host";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import type { PanelFormDescription, PanelFormValues } from "@ontomato/contracts/panel-projection";
import { CREATE_AGENT_SESSION, DELETE_AGENT, platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import type { ApplicationPanelUse, ProductProjection } from "@ontomato/contracts/product-panels";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import catalogHtml from "../../../../../packages/builtin-panels/agents/agent-settings/panel.html?raw";
import catalogSource from "../../../../../packages/builtin-panels/agents/agent-settings/panel.json";
import catalogModule from "../../../../../packages/builtin-panels/agents/agent-settings/panel.mjs?raw";
import catalogRecipes from "../../../../../packages/builtin-panels/agents/agent-settings/recipes.md?raw";
import detailHtml from "../../../../../packages/builtin-panels/agents/agent-detail/panel.html?raw";
import detailSource from "../../../../../packages/builtin-panels/agents/agent-detail/panel.json";
import detailModule from "../../../../../packages/builtin-panels/agents/agent-detail/panel.mjs?raw";
import detailRecipes from "../../../../../packages/builtin-panels/agents/agent-detail/recipes.md?raw";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import { installPlatform, leaveFrame, mountPlatformPage, nothingAt, panelAnswer, panelRecord, panelSnapshot, panelUse, type Sent } from "./panel-frame";

const AGENT_DEFINITION = "platform:AgentDefinition";
const CAPABILITY_MAP_PATH = "/ontology/assets/capability-map";

const CUSTOM_ID = "0b6f6a62-4f0a-4c5e-9d4f-2f1f8a0c1a01";
const PRESET_ID = "0b6f6a62-4f0a-4c5e-9d4f-2f1f8a0c1a02";
const SYSTEM_ID = "0b6f6a62-4f0a-4c5e-9d4f-2f1f8a0c1a03";
const CREATED_ID = "0b6f6a62-4f0a-4c5e-9d4f-2f1f8a0c1a04";
const MISSING_ID = "0b6f6a62-4f0a-4c5e-9d4f-2f1f8a0c1a99";

const typeTable = {
  objectTypes: Object.fromEntries(
    Object.entries(platformObjectTypes).map(([id, entry]) => [
      id,
      platformTypeTableEntrySchema.parse({
        ...entry,
        operations: id === AGENT_DEFINITION
          ? [
              {
                id: `${AGENT_DEFINITION}.save`,
                kind: "form.save",
                effect: "write",
                batch: false,
                inputSchema: { type: "object" },
                target: { source: "draft" },
              },
              {
                id: DELETE_AGENT,
                kind: "action",
                effect: "write",
                batch: false,
                inputSchema: { type: "object" },
                target: { source: "input", input: "agent" },
              },
              {
                id: CREATE_AGENT_SESSION,
                kind: "action",
                effect: "write",
                batch: false,
                inputSchema: { type: "object" },
                target: { source: "input", input: "agent" },
              },
            ]
          : id === "platform:PermissionPolicy"
            ? [
                {
                  id: "permissionPolicies.changeObjectPermission",
                  kind: "action",
                  effect: "write",
                  batch: false,
                  inputSchema: { type: "object" },
                  target: { source: "none" },
                },
                {
                  id: "objectCoauthors.update",
                  kind: "action",
                  effect: "write",
                  batch: false,
                  inputSchema: { type: "object" },
                  target: { source: "none" },
                },
              ]
            : [],
      }),
    ]),
  ),
};

const builtinCatalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({
    ...component,
    ...(component.componentId === "OperationButton"
      ? { config: [{ name: "operation", type: "string", required: true, description: "Operation local name" }] }
      : {}),
    ports: { props: [], events: [], slots: [] },
  }),
);

function compilePanel(
  panelId: string,
  name: string,
  source: { manifest: unknown; content: { messages: Record<string, Record<string, string>> } },
  html: string,
  module: string,
) {
  const authoring = panelAuthoringManifestSchema.parse(source.manifest);
  const projections = new Map<string, ProductProjection>();
  const members = Object.fromEntries(
    Object.entries(authoring.members).map(([memberName, entry]) => {
      if (!("component" in entry)) throw new Error(`Expected authored projection for ${memberName}`);
      const { projection, placement } = expandPanelAuthoringMember(memberName, entry, {
        state: authoring.state,
        typeTable,
        components: builtinCatalogue,
      });
      projections.set(entry.id!, productProjectionSchema.parse({
        ...projection,
        id: entry.id!,
        name: memberName,
        description: memberName,
        visibility: "platform",
        domainId: null,
        ownerId: null,
        editable: false,
        revision: 1,
        createdAt: "2026-11-24T00:00:00.000Z",
        updatedAt: "2026-11-24T00:00:00.000Z",
      }));
      return [memberName, { ...placement, target: { projectionId: entry.id! } }];
    }),
  );
  const panel = {
    ...panelRecord(panelId, name, definePanel({ state: authoring.state, members })),
    visibility: "platform" as const,
    domainId: null,
    ownerId: null,
    editable: false as const,
    content: { html, module, messages: source.content.messages },
  };
  return { panel, projections };
}

const compiledCatalog = compilePanel(
  "builtin-product-agent-settings",
  "Agents",
  catalogSource,
  catalogHtml,
  catalogModule,
);
const compiledDetail = compilePanel(
  "builtin-product-agent-detail",
  "Agent",
  detailSource,
  detailHtml,
  detailModule,
);
const allProjections = new Map<string, ProductProjection>([
  ...compiledCatalog.projections,
  ...compiledDetail.projections,
]);
const allPanels = new Map([
  [compiledCatalog.panel.id, compiledCatalog.panel],
  [compiledDetail.panel.id, compiledDetail.panel],
]);

type Category = "custom" | "preset" | "system";
const categoryLabel: Record<Category, string> = {
  custom: "Custom",
  preset: "Preset",
  system: "System",
};

interface MockAgent {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  category: Category;
  systemPrompt?: string;
  canEdit?: boolean;
  canGrant?: boolean;
  domainShared?: boolean;
}

interface MockGrantRow {
  policyId: string;
  name: string;
  level: "use" | "view" | "edit";
}

const DEFAULT_AGENTS: MockAgent[] = [
  { id: CUSTOM_ID, name: "Sales Analyst", description: "Analyzes sales orders", enabled: true, category: "custom", systemPrompt: "Be concise" },
  { id: PRESET_ID, name: "Ontology Assistant", description: "Product built-in assistant", enabled: true, category: "preset", systemPrompt: "Help model ontology" },
  { id: SYSTEM_ID, name: "Quality Diagnosis", description: "Diagnoses runtime failures", enabled: true, category: "system", domainShared: true },
];

function agentRecord(agent: MockAgent) {
  const canEdit = agent.canEdit ?? true;
  const canGrant = agent.canGrant ?? canEdit;
  const domainShared = canEdit ? (agent.domainShared ?? false) : undefined;
  return {
    primaryKey: agent.id,
    label: agent.name,
    fields: {
      name: agent.name,
      description: agent.description,
      icon: "",
      agentTitle: [agent.name, ""],
      enabled: agent.enabled ? "Enabled" : "Disabled",
      enabledValue: agent.enabled,
      delegationProviderId: "workbench",
      delegationAgentId: agent.id,
      category: categoryLabel[agent.category],
      ...(domainShared !== undefined && { domainShared }),
    },
    outputs: {
      category: agent.category,
      canEdit,
      canViewPermissions: canGrant,
      ...(domainShared !== undefined && { domainShared }),
    },
    tones: { enabled: agent.enabled ? "success" : "default" },
  };
}

const grantLevelLabel: Record<MockGrantRow["level"], string> = {
  use: "Use",
  view: "View",
  edit: "Edit",
};

function toGrantPanelRecord(grant: MockGrantRow) {
  const levelLabel = grantLevelLabel[grant.level];
  const tone = grant.level === "edit" ? "warning" : grant.level === "view" ? "info" : "default";
  return {
    primaryKey: grant.policyId,
    className: AGENT_DEFINITION,
    label: grant.name,
    fields: {
      policyId: grant.policyId,
      level: grant.level,
      levelLabel,
      verb: grant.level,
      verbLabel: levelLabel,
      revocable: true,
    },
    tones: { levelLabel: tone, verbLabel: tone },
  };
}

const field = (path: string, label: string, control: PanelFormDescription["fields"][number]["control"], more = {}) =>
  ({ path, label, control, valueSchema: {}, required: false, readOnly: false, ...more });

const modelChoice = (value: { modelId: string | null; reasoningLevel?: string }, label: string, group?: string) =>
  ({ value, label, description: null, disabled: false, disabledReason: null, ...(group && { groupPath: [group] }) });
const modelControl: PanelFormDescription["fields"][number]["control"] = {
  kind: "select", presentation: "cascade", options: [
    modelChoice({ modelId: null }, "Follow domain default"),
    modelChoice({ modelId: "openai/gpt-4o" }, "Default (omit)", "openai/gpt-4o"),
    modelChoice({ modelId: "openai/gpt-4o", reasoningLevel: "low" }, "Low", "openai/gpt-4o"),
  ],
};

const fullFields: PanelFormDescription["fields"] = [
  field("/name", "Name", { kind: "text" }, { required: true, section: "basics" }),
  field("/description", "Description", { kind: "text", multiline: true }, { section: "basics" }),
  field("/icon", "Icon", { kind: "avatar" }, { section: "basics" }),
  field("/enabled", "Enabled", { kind: "switch" }, { section: "basics" }),
  field("/modelSelection", "Model", modelControl, { section: "model" }),
  field("/systemPrompt", "Instructions", { kind: "text", presentation: "markdown" }, { section: "prompt" }),
  field("/skills", "Skills", { kind: "reference", objectType: "platform:Skill", multiple: true }, { section: "capabilities" }),
  field("/enabledMcpServiceIds", "MCP services", { kind: "reference", objectType: "platform:ExternalMcpService", multiple: true }, { section: "capabilities" }),
  field("/executionUserId", "Runs as", { kind: "reference", objectType: "platform:User", multiple: false }, { section: "execution" }),
  field("/classNames", "Data scope", { kind: "reference", objectType: "platform:ObjectType", multiple: true, relatedObjectTypes: ["platform:Relationship"] }, { section: "data" }),
];

const fullSections: PanelFormDescription["sections"] = [
  { key: "basics", title: "Basics" },
  { key: "model", title: "Model" },
  { key: "prompt", title: "Instructions" },
  { key: "capabilities", title: "Capabilities" },
  { key: "execution", title: "Execution" },
  { key: "data", title: "Data scope" },
];

const systemFields: PanelFormDescription["fields"] = [
  field("/name", "Name", { kind: "text" }, { readOnly: true, section: "basics" }),
  field("/description", "Description", { kind: "text", multiline: true }, { readOnly: true, section: "basics" }),
  field("/modelSelection", "Model", modelControl, { section: "model" }),
];

const systemSections: PanelFormDescription["sections"] = [
  { key: "basics", title: "Basics" },
  { key: "model", title: "Model" },
];

const defaultValues: PanelFormValues = {
  name: "",
  description: "",
  enabled: true,
  systemPrompt: "",
  modelSelection: { modelId: null },
  skills: [],
  enabledMcpServiceIds: [],
  executionUserId: null,
  classNames: [],
};

function formDescriptionFor(agent: MockAgent | null): PanelFormDescription {
  if (!agent) {
    return {
      sections: fullSections,
      fields: fullFields,
      values: defaultValues,
      errors: [],
      save: { method: "POST", path: "/assistant/agent-definitions", bodySchema: {} },
    };
  }
  if (agent.category === "system") {
    const canEdit = agent.canEdit ?? true;
    return {
      sections: systemSections,
      fields: systemFields.map((entry) => (!canEdit ? { ...entry, readOnly: true } : entry)),
      values: { name: agent.name, description: agent.description, modelSelection: { modelId: "openai/gpt-4o" } },
      errors: [],
      save: { method: "PUT", path: `/assistant/agent-definitions/${agent.id}`, bodySchema: {} },
    };
  }
  const canEdit = agent.canEdit ?? true;
  return {
    sections: fullSections,
    fields: fullFields.map((entry) => (!canEdit ? { ...entry, readOnly: true } : entry)),
    values: {
      ...defaultValues,
      name: agent.name,
      description: agent.description,
      enabled: agent.enabled,
      systemPrompt: agent.systemPrompt ?? "",
      modelSelection: { modelId: "openai/gpt-4o" },
      classNames: ["Order"],
    },
    errors: [],
    save: { method: "PUT", path: `/assistant/agent-definitions/${agent.id}`, bodySchema: {} },
  };
}

function appUses(appId: "ontology" | "agents"): {
  catalogUse: ApplicationPanelUse;
  detailUse: ApplicationPanelUse;
  extraUses: ApplicationPanelUse[];
} {
  if (appId === "agents") {
    return {
      catalogUse: {
        ...panelUse("agents-agent-settings", "agents-agent-settings", compiledCatalog.panel.id, "/agents/settings"),
        inputs: { detailPath: { literal: "/agents/settings/detail" }, builderMode: { literal: true } },
      },
      detailUse: {
        ...panelUse("agents-agent-detail", "agents-agent-detail", compiledDetail.panel.id, "/agents/settings/detail"),
        inputs: { catalogPath: { literal: "/agents/settings" } },
      },
      extraUses: [],
    };
  }
  return {
    catalogUse: {
      ...panelUse("ontology-agent-settings", "agent-settings", compiledCatalog.panel.id, "/ontology/agents"),
      inputs: { detailPath: { literal: "/ontology/agents/detail" } },
    },
    detailUse: {
      ...panelUse("ontology-agent-detail", "agent-detail", compiledDetail.panel.id, "/ontology/agents/detail"),
      inputs: { catalogPath: { literal: "/ontology/agents" } },
    },
    extraUses: [
      panelUse("ontology-capability-map", "capability-map", "builtin-product-capability-map", CAPABILITY_MAP_PATH),
    ],
  };
}

function mountTwoEntryApp(options: {
  appId?: "ontology" | "agents";
  initialPath?: string;
  chatPath?: string;
  agents?: MockAgent[];
  grantsByAgent?: Record<string, MockGrantRow[]>;
  listForbidden?: boolean;
  createForbidden?: boolean;
  askUnsaved?: () => Promise<boolean>;
  recordResponse?: (primaryKey: string) => Response | null;
  onCreated?: (values: Record<string, unknown>) => void;
  onDeleted?: (primaryKey: string) => void;
  onGrant?: (targetId: string, input: Record<string, unknown>) => void;
  onRevoke?: (targetId: string, input: Record<string, unknown>) => void;
  onShare?: (targetId: string, shared: boolean) => void;
} = {}) {
  const appId = options.appId ?? "ontology";
  const { catalogUse, detailUse: baseDetailUse, extraUses } = appUses(appId);
  const detailUse: ApplicationPanelUse = options.chatPath
    ? {
        ...baseDetailUse,
        inputs: {
          ...baseDetailUse.inputs,
          chatPath: { literal: options.chatPath },
        },
      }
    : baseDetailUse;
  const uses = [catalogUse, detailUse, ...extraUses];
  const agentList = (options.agents ?? DEFAULT_AGENTS).map((item) => ({ ...item }));
  const initialGrants: Record<string, MockGrantRow[]> = options.grantsByAgent ?? {
    [CUSTOM_ID]: [{ policyId: "owner-policy", name: "Sales Owners", level: "edit" }],
    [SYSTEM_ID]: [{ policyId: "admin-policy", name: "Domain Admin", level: "edit" }],
  };
  const grantsByAgent = new Map<string, MockGrantRow[]>(
    Object.entries(initialGrants).map(([id, rows]) => [id, rows.map((row) => ({ ...row }))]),
  );
  const policyOptions = [
    { primaryKey: "admin-policy", value: "admin-policy", label: "Domain Admin" },
    { primaryKey: "analyst-policy", value: "analyst-policy", label: "Analyst" },
  ];

  const extraChatRoutePath = options.chatPath?.split("?", 1)[0];
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: catalogUse.path, component: PanelApplicationRoute, props: { applicationId: appId } },
      { path: detailUse.path, component: PanelApplicationRoute, props: { applicationId: appId } },
      { path: "/agents/chat", component: { render: () => h("div", { class: "default-chat-target" }, "Default Chat") } },
      ...(extraChatRoutePath && extraChatRoutePath !== "/agents/chat"
        ? [{ path: extraChatRoutePath, component: { render: () => h("div", { class: "configured-chat-target" }, "Configured Chat") } }]
        : []),
      { path: CAPABILITY_MAP_PATH, component: { render: () => h("div", { class: "capability-map-target" }, "Capability Map") } },
    ],
  });

  const reads: ProductPanelReadRequest[] = [];
  const intents = new Map<string, { operationId: string; targetId?: string; input?: Record<string, unknown> }>();
  let intentSeq = 0;

  const sent = installPlatform((request: Sent) => {
    const { path } = request;
    if (path === `/api/data-query/platform/applications/${appId}/panel-uses`) {
      return Response.json({
        data: {
          applicationId: appId,
          entry: { path: appId === "agents" ? "/agents" : "/ontology", renderer: "panels" },
          panelUses: uses,
        },
      });
    }
    const panelMatch = /^\/api\/product-panels\/([^/]+)$/.exec(path);
    if (panelMatch && allPanels.has(panelMatch[1]!)) {
      return panelAnswer(allPanels.get(panelMatch[1]!)!, request);
    }
    const snapMatch = /^\/api\/product-panels\/([^/]+)\/snapshot$/.exec(path);
    if (snapMatch && allPanels.has(snapMatch[1]!)) {
      return panelSnapshot(allPanels.get(snapMatch[1]!)!, Object.fromEntries(allProjections), request);
    }
    if (path.startsWith("/api/product-projections/")) {
      return Response.json({ projection: allProjections.get(path.split("/").at(-1)!) });
    }
    if (path === "/api/product-panels/read") {
      const body = request.body as ProductPanelReadRequest;
      reads.push(body);
      const member = body.memberPath[0]?.member;
      if ("operations" in body) {
        const targetRef = (body.inputs.agent ?? body.inputs.target) as { primaryKey?: string } | undefined;
        if (member === "createForm") {
          return Response.json({
            status: "ready",
            value: {
              save: {
                kind: "form.save",
                handlerRef: `${AGENT_DEFINITION}.save`,
                label: "Save agent",
                effect: "write",
                target: { source: "draft", slot: "createForm" },
                inputSchema: {},
                resultSchema: {},
                batch: false,
              },
            },
          });
        }
        if (member === "form") {
          return Response.json({
            status: "ready",
            value: {
              save: {
                kind: "form.save",
                handlerRef: `${AGENT_DEFINITION}.save`,
                label: "Save agent",
                effect: "write",
                target: { source: "input", input: "agent" },
                inputSchema: {},
                resultSchema: {},
                batch: false,
              },
            },
          });
        }
        if (member === "chat") {
          if (!targetRef?.primaryKey) return Response.json({ status: "ready", value: {} });
          const found = agentList.find((item) => item.id === targetRef.primaryKey);
          const unavailable = found?.enabled === false
            ? { reason: "This agent is disabled and cannot start a conversation." }
            : undefined;
          return Response.json({
            status: "ready",
            value: {
              createSession: {
                kind: "action",
                handlerRef: CREATE_AGENT_SESSION,
                label: "Create conversation",
                effect: "write",
                target: { source: "input", input: "agent" },
                inputSchema: {},
                resultSchema: {},
                batch: false,
                ...(unavailable ? { unavailable } : {}),
              },
            },
          });
        }
        if (member === "remove") {
          if (!targetRef?.primaryKey) return Response.json({ status: "ready", value: {} });
          const found = agentList.find((item) => item.id === targetRef.primaryKey);
          const unavailable = found?.canEdit === false
            ? { reason: "You do not have permission to edit this agent." }
            : found?.category === "system"
              ? { reason: "Built-in system agents cannot be deleted." }
              : found?.category === "preset"
                ? { reason: "Built-in agents come with the product and cannot be deleted" }
                : undefined;
          return Response.json({
            status: "ready",
            value: {
              delete: {
                kind: "action",
                handlerRef: DELETE_AGENT,
                label: "Delete agent",
                effect: "write",
                target: { source: "input", input: "agent" },
                inputSchema: {},
                resultSchema: {},
                batch: false,
                ...(unavailable ? { unavailable } : {}),
              },
            },
          });
        }
        if (member === "permissions") {
          return Response.json({
            status: "ready",
            value: {
              change: {
                kind: "action",
                handlerRef: "permissionPolicies.changeObjectPermission",
                label: "Change object permission",
                effect: "write",
                target: { source: "none" },
                inputSchema: {
                  type: "object",
                  properties: {
                    kind: { type: "string" },
                    id: { type: "string" },
                    action: { type: "string" },
                    policyId: { type: ["string", "null"] },
                    level: { type: ["string", "null"] },
                    enabled: { type: ["boolean", "null"] },
                    execute: { type: ["boolean", "null"] },
                    scope: { type: ["object", "null"] },
                    edit: { type: ["boolean", "null"] },
                  },
                },
                resultSchema: {},
                batch: false,
              },
            },
          });
        }
        return Response.json({ status: "ready", value: {} });
      }
      if (member === "list" || member === "delegationPicker" || member === "delegationTargets") {
        if (options.listForbidden) return Response.json({ status: "forbidden" });
        return Response.json({ status: "ready", value: agentList.map(agentRecord) });
      }
      if (member === "header" || member === "shareStatusDesc") {
        const target = (body.inputs.agent ?? body.inputs.target) as { primaryKey?: string } | undefined;
        const id = target?.primaryKey ?? "";
        const override = member === "header" ? options.recordResponse?.(id) : null;
        if (override) return override;
        const found = agentList.find((item) => item.id === id);
        if (!found) return Response.json({ status: "error", error: { code: "PANEL_READ_FAILED", message: "Agent definition not found" } });
        return Response.json({ status: "ready", value: agentRecord(found) });
      }
      if (member === "permissions") {
        const target = (body.inputs.agent ?? body.inputs.target) as { primaryKey?: string } | undefined;
        const id = target?.primaryKey ?? "";
        const found = agentList.find((item) => item.id === id);
        if (!found) return Response.json({ status: "empty" });
        const canManage = found.canGrant ?? found.canEdit ?? true;
        const rows = grantsByAgent.get(id) ?? [];
        const grantedIds = new Set(rows.map((r) => r.policyId));
        return Response.json({
          status: "ready",
          value: {
            kind: "AGENT",
            kindLabel: "Agent",
            id: found.id,
            name: found.name,
            canManage,
            kindDescriptor: {
              kind: "AGENT",
              label: "Agent",
              action: false,
              supportsDomainWide: true,
              levels: found.category === "system"
                ? [{ id: "USE", label: "Use" }]
                : [
                    { id: "USE", label: "Use" },
                    { id: "VIEW", label: "View" },
                    { id: "EDIT", label: "Edit" },
                  ],
            },
            domainWide: {
              supported: true,
              enabled: Boolean(found.domainShared),
              level: found.domainShared ? "USE" : null,
              levelLabel: found.domainShared ? "Use" : "Not open",
              scope: null,
              affectedUserCount: found.domainShared ? 12 : 0,
              hint: null,
            },
            authorRow: found.category === "custom"
              ? { authors: [{ id: "u-owner", name: "Alice" }], levelLabel: "Edit", userCount: 1 }
              : null,
            policies: rows.map((row) => ({
              policyId: row.policyId,
              policyName: row.name,
              level: row.level.toUpperCase(),
              levelLabel: grantLevelLabel[row.level],
              execute: false,
              edit: false,
              scope: null,
              roles: [{ id: "r-1", name: "Sales" }],
              affectedUserCount: 3,
              entries: [],
            })),
            candidatePolicies: policyOptions
              .filter((opt) => !grantedIds.has(opt.primaryKey))
              .map((opt) => ({
                id: opt.primaryKey,
                name: opt.label,
                roles: [{ id: "r-2", name: "Analysts" }],
                affectedUserCount: 2,
              })),
            scopes: [],
            actionTarget: null,
            labels: {
              colAudience: "Audience",
              colPermission: "Permission",
              colImpact: "Impact",
              colActions: "Actions",
              domainWide: "Everyone in domain",
              notOpen: "Not open",
              author: "Author",
              authorAutomatic: "Automatic",
              policy: "Policy",
              addToPolicy: "Add to policy",
              addToPolicyTitle: "Add {name} to policy",
              selectPolicy: "Policy",
              selectPermission: "Permission",
              remove: "Remove",
              cancel: "Cancel",
              confirm: "Confirm",
              noRoles: "No roles",
              peopleCount: "{count} people",
              allPeopleCount: "All {count} people",
              saved: "Saved",
              removed: "Removed",
              domainOpened: "Opened to everyone in domain",
              domainClosed: "Closed to everyone in domain",
            },
          },
        });
      }
      if (member === "createForm") {
        if (options.createForbidden) return Response.json({ status: "forbidden" });
        return Response.json({ status: "ready", value: formDescriptionFor(null) });
      }
      if (member === "form") {
        const target = (body.inputs.agent ?? body.inputs.target) as { primaryKey?: string } | undefined;
        const found = agentList.find((item) => item.id === target?.primaryKey) ?? null;
        return Response.json({ status: "ready", value: formDescriptionFor(found) });
      }
      if (member === "scope") {
        return Response.json({
          status: "ready",
          value: body.dataName === "nodes"
            ? [{ primaryKey: "Order", label: "Orders", fields: {} }]
            : [],
        });
      }
      return Response.json({ status: "ready", value: { options: [] } });
    }
    if (path === "/api/panel-operations/intents") {
      const body = request.body as {
        operationId: string;
        call?: { target?: { primaryKey?: string }; input?: Record<string, unknown> };
      };
      intentSeq += 1;
      const intentId = `22222222-2222-4222-8222-22222222222${intentSeq}`;
      intents.set(intentId, {
        operationId: body.operationId,
        targetId: body.call?.target?.primaryKey,
        input: body.call?.input,
      });
      return Response.json({
        intentId,
        operationId: body.operationId,
        label: body.operationId.includes("delete") ? "Delete agent" : "Save agent",
        confirmation: { kind: "none" },
      });
    }
    if (/^\/api\/panel-operation-intents\/[^/]+$/.test(path)) {
      const intentId = path.split("/").at(-1)!;
      const meta = intents.get(intentId);
      return Response.json({
        intentId,
        operationId: meta?.operationId ?? "form.save",
        label: "Run",
        confirmation: { kind: "none" },
      });
    }
    if (/^\/api\/panel-operations\/intents\/[^/]+\/dispatch$/.test(path)) {
      const intentId = path.split("/").at(-2)!;
      const meta = intents.get(intentId);
      if (meta?.operationId === "createForm.save") {
        const values = (meta.input?.values ?? {}) as Record<string, unknown>;
        options.onCreated?.(values);
        const created: MockAgent = {
          id: CREATED_ID,
          name: String(values.name ?? "New Agent"),
          description: String(values.description ?? ""),
          enabled: true,
          category: "custom",
        };
        agentList.push(created);
        return Response.json({
          kind: "dispatched",
          intentId,
          outcome: {
            kind: "success",
            data: { id: CREATED_ID, ...values },
            created: { objectType: AGENT_DEFINITION, primaryKey: CREATED_ID },
            affected: {
              objects: [{ objectType: AGENT_DEFINITION, primaryKey: CREATED_ID }],
              objectTypes: [AGENT_DEFINITION],
            },
          },
        });
      }
      if (meta?.operationId === "remove.delete") {
        const targetId = meta.targetId ?? CUSTOM_ID;
        const idx = agentList.findIndex((item) => item.id === targetId);
        if (idx >= 0) agentList.splice(idx, 1);
        options.onDeleted?.(targetId);
        return Response.json({
          kind: "dispatched",
          intentId,
          outcome: {
            kind: "success",
            message: "Deleted agent",
            data: {},
            affected: {
              objects: [{ objectType: AGENT_DEFINITION, primaryKey: targetId }],
              objectTypes: [AGENT_DEFINITION],
              removed: [{ objectType: AGENT_DEFINITION, primaryKey: targetId }],
            },
          },
        });
      }
      if (meta?.operationId === "permissions.change") {
        const input = meta.input ?? {};
        const targetId = String(input.id ?? CUSTOM_ID);
        const action = String(input.action ?? "");
        if (action === "setDomainWide") {
          const shared = input.enabled === true;
          const targetAgent = agentList.find((item) => item.id === targetId);
          if (targetAgent) targetAgent.domainShared = shared;
          options.onShare?.(targetId, shared);
        } else if (action === "setPolicyGrant") {
          const policyId = String(input.policyId);
          const level = String(input.level ?? "USE").toLowerCase() as MockGrantRow["level"];
          const policy = policyOptions.find((item) => item.primaryKey === policyId) ?? { primaryKey: policyId, label: policyId };
          const current = (grantsByAgent.get(targetId) ?? []).filter((row) => row.policyId !== policyId);
          current.push({ policyId, name: policy.label, level });
          grantsByAgent.set(targetId, current);
          options.onGrant?.(targetId, input);
        } else if (action === "removePolicyGrant") {
          const policyId = String(input.policyId);
          const current = (grantsByAgent.get(targetId) ?? []).filter((row) => row.policyId !== policyId);
          grantsByAgent.set(targetId, current);
          options.onRevoke?.(targetId, input);
        }
        return Response.json({
          kind: "dispatched",
          intentId,
          outcome: {
            kind: "success",
            data: {},
            affected: {
              objects: [{ objectType: AGENT_DEFINITION, primaryKey: targetId }],
              objectTypes: [AGENT_DEFINITION],
            },
          },
        });
      }
      const saveValues = (meta?.input?.values ?? {}) as Record<string, unknown>;
      if (meta?.targetId && typeof saveValues.enabled === "boolean") {
        const targetAgent = agentList.find((item) => item.id === meta.targetId);
        if (targetAgent) targetAgent.enabled = saveValues.enabled;
      }
      return Response.json({
        kind: "dispatched",
        intentId,
        outcome: {
          kind: "success",
          data: saveValues,
          affected: {
            objects: meta?.targetId ? [{ objectType: AGENT_DEFINITION, primaryKey: meta.targetId }] : [],
            objectTypes: [AGENT_DEFINITION],
          },
        },
      });
    }
    return nothingAt(request);
  }, router);

  return {
    router,
    reads,
    sent,
    catalogUse,
    detailUse,
    async open(path = options.initialPath ?? catalogUse.path) {
      useApplicationCatalog().applications.value = [
        {
          id: appId,
          kind: "product",
          names: { en: appId === "agents" ? "Agent platform" : "Ontology" },
          descriptions: {},
          icon: appId === "agents" ? "agents" : "ontology",
          rail: "apps",
          category: appId === "agents" ? "business" : "build",
          sort: 0,
          entry: { path: appId === "agents" ? "/agents" : "/ontology", renderer: "panels" },
          scheduleAdapter: null,
          releaseId: null,
          panelUses: uses,
        },
      ];
      await router.push(path);
      const Shell = defineComponent({
        setup() {
          if (options.askUnsaved) {
            const unsaved = provideUnsavedChanges(options.askUnsaved);
            const removeLeaveCheck = router.beforeEach((to) => unsaved.allows(to.path));
            onBeforeUnmount(removeLeaveCheck);
          }
          return () => h(RouterView);
        },
      });
      return mountPlatformPage(() => h(Shell), router);
    },
  };
}

const answerLeaveConfirm = async (choice: "keep" | "discard") => {
  const box = await vi.waitFor(() => {
    const found = [...document.querySelectorAll<HTMLElement>(".el-message-box")]
      .find((candidateBox) => candidateBox.closest<HTMLElement>(".el-overlay")?.style.display !== "none");
    if (!found) throw new Error(`Expected unsaved leave confirm dialog for '${choice}'`);
    return found;
  });
  const selector = choice === "keep"
    ? ".el-message-box__btns button.ontomato-danger-confirm-cancel"
    : ".el-message-box__btns button.el-button--danger";
  const button = box.querySelector<HTMLButtonElement>(selector);
  expect(button).toBeTruthy();
  button!.click();
  await vi.waitFor(() => {
    const open = [...document.querySelectorAll<HTMLElement>(".el-message-box")]
      .find((candidateBox) => candidateBox.closest<HTMLElement>(".el-overlay")?.style.display !== "none");
    expect(open).toBeUndefined();
  });
};

function detailSectionButton(page: { element: HTMLElement }, label: string): HTMLButtonElement {
  const button = [...page.element.querySelectorAll<HTMLButtonElement>(".agent-detail-nav-item")]
    .find((item) => item.textContent?.includes(label));
  expect(button, `Expected section navigation item '${label}'`).toBeTruthy();
  return button!;
}

async function openDetailSection(page: { element: HTMLElement }, label: string) {
  detailSectionButton(page, label).click();
  await nextTick();
}

function headerDeleteButton(page: { element: HTMLElement }): HTMLButtonElement | undefined {
  return [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")]
    .find((button) => button.textContent?.trim() === "Delete agent");
}

async function clickHeaderDelete(page: { element: HTMLElement }) {
  const button = await vi.waitFor(() => {
    const found = headerDeleteButton(page);
    if (!found) throw new Error("Expected visible Delete agent button in the page header");
    return found;
  });
  expect(button.disabled).toBe(false);
  button.click();
}

afterEach(() => {
  leaveFrame();
  useApplicationCatalog().applications.value = [];
  document.body.innerHTML = "";
});

describe("agent-settings & agent-detail two-entry builtin panels", () => {
  it("contains zero usePanelData/PanelData and zero two-pane-layout across catalog and detail", () => {
    for (const text of [
      catalogModule,
      catalogHtml,
      JSON.stringify(catalogSource),
      catalogRecipes,
      detailModule,
      detailHtml,
      JSON.stringify(detailSource),
      detailRecipes,
    ]) {
      expect(text).not.toMatch(/usePanelData|PanelData|two-pane-layout/);
    }
    expect(catalogSource.manifest.state.search.deepLink).toBe(true);
    expect(catalogSource.manifest.state.creating.deepLink).toBe(true);
    expect(catalogSource.manifest.state.detailPath.external).toBe(true);
    expect(Object.keys(detailSource.manifest.state).sort()).toEqual([
      "catalogPath",
      "chatPath",
      "classChecked",
      "creating",
      "delegationPickerOpen",
      "delegationPickerSelected",
      "selected",
      "skillPickerOpen",
      "skillPickerSelected",
      "skillTarget",
      "tab",
      "toolPickerOpen",
      "toolPickerSelected",
    ]);
    expect(detailSource.manifest.state.selected.deepLink).toBe(true);
    expect(detailSource.manifest.state.tab.deepLink).toBe(true);
    expect(detailSource.manifest.state.catalogPath.external).toBe(true);
    expect(detailSource.manifest.state.chatPath).toEqual({
      type: { kind: "scalar", type: "string" },
      external: true,
      default: "/agents/chat",
    });
    expect(detailSource.manifest.state.chatPath).not.toHaveProperty("deepLink", true);
    for (const key of [
      "classChecked",
      "delegationPickerOpen",
      "delegationPickerSelected",
      "skillPickerOpen",
      "skillPickerSelected",
      "skillTarget",
      "toolPickerOpen",
      "toolPickerSelected",
    ] as const) {
      expect(detailSource.manifest.state[key]).not.toHaveProperty("deepLink", true);
    }
    expect(detailSource.manifest.members.permissions).toMatchObject({
      component: "ObjectPermissions",
      target: "selected",
      data: { detail: "objectPermissions" },
      operations: {
        change: {
          operation: "permissionPolicies.changeObjectPermission",
          type: "platform:PermissionPolicy",
        },
      },
    });
    expect(detailSource.manifest.members.remove.config.hideWhenUnavailable).toBe(true);
    // All 8 locales in agent-detail panel messages maintain exact key parity.
    const messageLocales = Object.keys(detailSource.content.messages).sort();
    expect(messageLocales).toEqual(["ar", "de", "en", "fr", "it", "ja", "zh-CN", "zh-TW"]);
    const enKeys = Object.keys(detailSource.content.messages.en).sort();
    for (const locale of messageLocales) {
      expect(Object.keys(detailSource.content.messages[locale as keyof typeof detailSource.content.messages]).sort()).toEqual(enKeys);
    }
  });

  it("renders full-width searchable catalog with no default selection and navigates to ontology detail on row click", async () => {
    const app = mountTwoEntryApp({ appId: "ontology" });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelectorAll(".sdk-object-list-table tbody tr")).toHaveLength(3);
      });

      expect(app.router.currentRoute.value.path).toBe("/ontology/agents");
      expect(app.router.currentRoute.value.query.selected).toBeUndefined();
      // No form/record reads until the user opens an agent or clicks New agent.
      expect(app.reads.some((r) => r.memberPath[0]?.member === "form" || r.memberPath[0]?.member === "header")).toBe(false);

      // Search filters rows locally in place.
      const searchInput = page.element.querySelector<HTMLInputElement>(".sdk-object-list-search");
      expect(searchInput).toBeTruthy();
      searchInput!.value = "Diagnosis";
      searchInput!.dispatchEvent(new Event("input"));
      await vi.waitFor(() => {
        expect(page.element.querySelectorAll(".sdk-object-list-table tbody tr")).toHaveLength(1);
      });
      expect(page.element.querySelector(".sdk-object-list-table tbody tr")?.textContent).toContain("Quality Diagnosis");

      // Unmatched search shows noMatch text cleanly.
      searchInput!.value = "nonexistent-xyz";
      searchInput!.dispatchEvent(new Event("input"));
      await vi.waitFor(() => {
        expect(page.element.textContent).toContain("No matching agents.");
      });

      // Clear search and click row -> navigates to /ontology/agents/detail?selected=<id>.
      searchInput!.value = "";
      searchInput!.dispatchEvent(new Event("input"));
      await vi.waitFor(() => {
        expect(page.element.querySelectorAll(".sdk-object-list-table tbody tr")).toHaveLength(3);
      });

      const salesRow = [...page.element.querySelectorAll<HTMLElement>(".sdk-object-list-table tbody tr")]
        .find((row) => row.textContent?.includes("Sales Analyst"))!;
      salesRow.click();

      await vi.waitFor(() => {
        expect(app.router.currentRoute.value.path).toBe("/ontology/agents/detail");
        expect(app.router.currentRoute.value.query.selected).toBe(CUSTOM_ID);
        expect(page.element.querySelector('[data-field="/name"] input')).toBeTruthy();
      });
    } finally {
      page.app.unmount();
    }
  });

  it.each(["agents", "ontology"] as const)("opens the full %s editor before creating and keeps unsaved values until the first save", async (appId) => {
    let submitted: Record<string, unknown> | null = null;
    const app = mountTwoEntryApp({ appId, onCreated: values => { submitted = values; } });
    const detailPath = appId === "agents" ? "/agents/settings/detail" : "/ontology/agents/detail";
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelectorAll(".sdk-object-list-table tbody tr")).toHaveLength(3);
      });
      const newBtn = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")]
        .find(btn => btn.textContent?.includes("New agent"))!;
      newBtn.click();
      await vi.waitFor(() => {
        expect(app.router.currentRoute.value.path).toBe(detailPath);
        expect(page.element.querySelector('[data-field="/name"] input')).toBeTruthy();
      });
      expect(submitted).toBeNull();
      // A new agent has no ID yet: the skill catalogue is read for a draft rather than waiting for a selection.
      await vi.waitFor(() => expect(app.reads.some((r) => r.memberPath[0]?.member === "skills"
        && "dataName" in r && r.dataName === "options" && r.inputs.agentTarget === "draft")).toBe(true));
      expect(headerDeleteButton(page)).toBeUndefined();
      expect(document.querySelector(".el-dialog")).toBeNull();
      const promptSection = [...page.element.querySelectorAll<HTMLButtonElement>(".agent-detail-nav-item")]
        .find(btn => btn.textContent?.trim() === detailSource.content.messages.en["section.prompt"])!;
      expect(promptSection).toBeTruthy();
      promptSection.click();
      await vi.waitFor(() => expect(page.element.querySelector('[data-field="/systemPrompt"] .cm-content')).toBeTruthy());
      const prompt = page.element.querySelector<HTMLElement>('[data-field="/systemPrompt"] .cm-content')!;
      EditorView.findFromDOM(prompt)!.dispatch({ changes: { from: 0, insert: "Explain forecasts using the supplied evidence." } });
      const basics = page.element.querySelector<HTMLButtonElement>(".agent-detail-nav-item")!;
      basics.click();
      await nextTick();
      const nameInput = page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')!;
      nameInput.value = "Forecast Helper";
      nameInput.dispatchEvent(new Event("input"));
      await nextTick();
      const back = page.element.querySelector<HTMLButtonElement>(".sdk-page-header-back")!;
      expect(back).toBeTruthy();
      back.click();
      await answerLeaveConfirm("keep");
      expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Forecast Helper");
      const save = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header-draft button")]
        .find(btn => btn.textContent?.trim() === "Save")!;
      expect(save).toBeTruthy();
      save.click();
      await vi.waitFor(() => {
        expect(app.router.currentRoute.value.query.selected).toBe(CREATED_ID);
        expect(app.router.currentRoute.value.query.creating).toBeUndefined();
      });
      expect(submitted).toMatchObject({ name: "Forecast Helper", systemPrompt: "Explain forecasts using the supplied evidence." });
    } finally { page.app.unmount(); }
  });

  it("hides New agent and shows alert when catalog list read is forbidden", async () => {
    const app = mountTwoEntryApp({ listForbidden: true });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector('[role="alert"]')?.textContent).toMatch(/permission/i);
      });
      expect(page.element.textContent).not.toContain("New agent");
    } finally {
      page.app.unmount();
    }
  });

  it("keeps the catalog readable when the owner denies agent creation", async () => {
    const app = mountTwoEntryApp({ createForbidden: true });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelectorAll(".sdk-object-list-table tbody tr")).toHaveLength(3);
        const create = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")]
          .find(button => button.textContent?.includes("New agent"));
        expect(create?.disabled).toBe(true);
        expect(create?.closest(".agents-new-wrap")?.getAttribute("title")).toBe("You do not have permission to create agent definitions.");
      });
    } finally {
      page.app.unmount();
    }
  });

  it("renders system built-in detail with model-only form, info banner, category badge, and no Delete button", async () => {
    const app = mountTwoEntryApp({
      appId: "ontology",
      initialPath: panelAddress("/ontology/agents/detail", { selected: SYSTEM_ID }),
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Quality Diagnosis");
      });
      expect([...page.element.querySelectorAll<HTMLElement>(".agent-detail-nav-item")]
        .map((item) => item.textContent?.trim())).toEqual([
        "Basic information",
        "Model",
        "Prompt",
        "Capabilities",
        "Data scope",
        "Permissions",
      ]);
      expect(page.element.querySelector(".agent-detail-savebar")).toBeNull();

      await openDetailSection(page, "Model");
      await vi.waitFor(() => {
        expect(page.element.querySelector('[data-field="/modelSelection"] .sdk-form-cascade-value')?.textContent?.trim())
          .toBe("openai/gpt-4o · Default (omit)");
      });
      expect(page.element.textContent).toContain("Quality Diagnosis");
      expect(page.element.textContent).toContain("System");
      expect(page.element.textContent).toContain("platform-managed prompts and built-in skills and cannot be disabled or deleted");
      expect(page.element.querySelector('[data-field="/systemPrompt"]')).toBeNull();
      // Delete is not offered in the page header for system built-in agents and its member wrapper stays hidden.
      expect(headerDeleteButton(page)).toBeUndefined();
      await vi.waitFor(() => {
        expect(page.element.querySelector<HTMLElement>('[data-member="remove"]')?.hidden).toBe(true);
      });
    } finally {
      page.app.unmount();
    }
  });

  it("renders preset agent detail with full form and hides Delete button", async () => {
    const app = mountTwoEntryApp({
      appId: "agents",
      initialPath: panelAddress("/agents/settings/detail", { selected: PRESET_ID }),
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector('[data-field="/name"] input')).toBeTruthy();
      });
      const iconField = page.element.querySelector<HTMLElement>('[data-field="/icon"]');
      expect(iconField?.querySelector(".agent-detail-avatar-control")).toBeTruthy();
      expect(iconField?.textContent).toContain("Icon");
      expect(iconField?.textContent).toContain("Color");

      await openDetailSection(page, "Prompt");
      await vi.waitFor(() => {
        expect(page.element.querySelector('[data-field="/systemPrompt"]')).toBeTruthy();
      });
      expect(page.element.textContent).toContain("Preset");
      // View class is only shown in ontology manager context, not under /agents/settings/detail.
      expect(page.element.textContent).not.toContain("View class");
      expect(headerDeleteButton(page)).toBeUndefined();
      await vi.waitFor(() => {
        expect(page.element.querySelector<HTMLElement>('[data-member="remove"]')?.hidden).toBe(true);
      });

      // Back returns to /agents/settings (the wired catalogPath).
      const backBtn = page.element.querySelector<HTMLButtonElement>(".sdk-page-header-back");
      expect(backBtn).toBeTruthy();
      backBtn!.click();
      await vi.waitFor(() => {
        expect(app.router.currentRoute.value.path).toBe("/agents/settings");
      });
    } finally {
      page.app.unmount();
    }
  });

  it("supports View class, dirty-back confirmation, and Delete returning to catalog on custom agent detail", async () => {
    let deletedId: string | null = null;
    let leaveAsked = 0;
    const app = mountTwoEntryApp({
      appId: "ontology",
      initialPath: panelAddress("/ontology/agents/detail", { selected: CUSTOM_ID }),
      askUnsaved: async () => {
        leaveAsked += 1;
        return false;
      },
      onDeleted: (id) => { deletedId = id; },
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Sales Analyst");
      });
      expect(page.element.querySelector(".agent-detail-savebar")).toBeNull();
      expect(page.element.querySelector(".sdk-page-header-unsaved")).toBeNull();

      // Dirty edit appears in the page header draft controls and guards Back navigation.
      const nameInput = page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')!;
      nameInput.value = "Sales Analyst v2";
      nameInput.dispatchEvent(new Event("input"));
      const headerDraft = await vi.waitFor(() => {
        const found = page.element.querySelector<HTMLElement>(".sdk-page-header-draft");
        if (!found || !found.querySelector(".sdk-page-header-unsaved")) {
          throw new Error("Expected page header draft controls for the dirty form");
        }
        return found;
      });
      expect([...headerDraft.querySelectorAll<HTMLButtonElement>("button")].map((button) => button.textContent?.trim()))
        .toEqual(expect.arrayContaining(["Discard", "Save"]));

      const backBtn = page.element.querySelector<HTMLButtonElement>(".sdk-page-header-back")!;
      backBtn.click();
      await vi.waitFor(() => {
        expect(leaveAsked).toBe(1);
      });
      expect(app.router.currentRoute.value.path).toBe("/ontology/agents/detail");
      expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Sales Analyst v2");

      // Discard through the page header so we can test View class and Delete cleanly.
      const discardBtn = [...headerDraft.querySelectorAll<HTMLButtonElement>("button")]
        .find((btn) => btn.textContent?.trim() === "Discard")!;
      expect(discardBtn).toBeTruthy();
      discardBtn.click();
      const discardBox = await vi.waitFor(() => {
        const found = document.querySelector<HTMLElement>(".el-message-box");
        if (!found) throw new Error("Expected discard confirm dialog");
        return found;
      });
      [...discardBox.querySelectorAll<HTMLButtonElement>("button")].find((btn) => btn.textContent?.trim() === "Discard")!.click();
      await vi.waitFor(() => {
        expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Sales Analyst");
        expect(page.element.querySelector(".sdk-page-header-unsaved")).toBeNull();
      });

      // View class button is omitted from the editor header in both entries (AG-13).
      const viewClassBtn = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")]
        .find((btn) => btn.textContent?.trim() === "View class");
      expect(viewClassBtn).toBeUndefined();

      // Delete is directly visible in the page header and returns to /ontology/agents.
      await clickHeaderDelete(page);
      await vi.waitFor(() => {
        expect(deletedId).toBe(CUSTOM_ID);
        expect(app.router.currentRoute.value.path).toBe("/ontology/agents");
      });
    } finally {
      page.app.unmount();
    }
  });

  it("returns to /agents/settings after deleting a custom agent from the Agent platform entry", async () => {
    let deletedId: string | null = null;
    const app = mountTwoEntryApp({
      appId: "agents",
      initialPath: panelAddress("/agents/settings/detail", { selected: CUSTOM_ID }),
      onDeleted: (id) => { deletedId = id; },
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector('[data-field="/name"] input')).toBeTruthy();
      });
      await clickHeaderDelete(page);
      await vi.waitFor(() => {
        expect(deletedId).toBe(CUSTOM_ID);
        expect(app.router.currentRoute.value.path).toBe("/agents/settings");
      });
    } finally {
      page.app.unmount();
    }
  });

  it("renders missing and forbidden detail states in place without mounting form or Delete", async () => {
    const missingApp = mountTwoEntryApp({
      initialPath: panelAddress("/ontology/agents/detail", { selected: MISSING_ID }),
    });
    const missingPage = await missingApp.open();
    try {
      await vi.waitFor(() => {
        expect(missingPage.element.querySelector('[role="alert"]')?.textContent).toContain("Agent definition not found");
      });
      expect(missingPage.element.querySelector('[data-field="/name"]')).toBeNull();
    } finally {
      missingPage.app.unmount();
    }

    const forbiddenApp = mountTwoEntryApp({
      initialPath: panelAddress("/ontology/agents/detail", { selected: CUSTOM_ID }),
      recordResponse: () => Response.json({ status: "forbidden" }),
    });
    const forbiddenPage = await forbiddenApp.open();
    try {
      await vi.waitFor(() => {
        expect(forbiddenPage.element.querySelector('[role="alert"]')?.textContent).toContain("permission");
      });
      expect(forbiddenPage.element.querySelector('[data-field="/name"]')).toBeNull();
    } finally {
      forbiddenPage.app.unmount();
    }
  });

  it("manages domain-wide sharing and single-select 3-level grants (use/view/edit) and revocations for editors", async () => {
    const shareCalls: Array<{ targetId: string; shared: boolean }> = [];
    const grantCalls: Array<{ targetId: string; input: Record<string, unknown> }> = [];
    const revokeCalls: Array<{ targetId: string; input: Record<string, unknown> }> = [];

    const app = mountTwoEntryApp({
      appId: "agents",
      initialPath: panelAddress("/agents/settings/detail", { selected: CUSTOM_ID }),
      onShare: (targetId, shared) => shareCalls.push({ targetId, shared }),
      onGrant: (targetId, input) => grantCalls.push({ targetId, input }),
      onRevoke: (targetId, input) => revokeCalls.push({ targetId, input }),
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector('[data-field="/name"] input')).toBeTruthy();
      });
      // The default Basic information screen does not eagerly read objectPermissions before switching sections.
      expect(app.reads.some((r) => "dataName" in r && r.memberPath[0]?.member === "permissions")).toBe(false);

      await openDetailSection(page, "Permissions");
      await vi.waitFor(() => {
        expect(page.element.textContent).toContain("Everyone in domain");
        expect(page.element.textContent).toContain("Sales Owners");
        expect(page.element.textContent).toContain("Add to policy");
        expect(page.element.querySelector('[data-field="/executionUserId"]')).toBeTruthy();
      });

      // Enable domain-wide use -> dispatches permissions.change(setDomainWide).
      const domainUseBtn = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-obj-perm-fixed-row .sdk-obj-perm-seg-btn")]
        .find((btn) => btn.textContent?.trim() === "Use")!;
      expect(domainUseBtn).toBeTruthy();
      domainUseBtn.click();

      await vi.waitFor(() => {
        expect(shareCalls).toEqual([{ targetId: CUSTOM_ID, shared: true }]);
      });

      // Switch Sales Owners policy level inline to View -> dispatches permissions.change(setPolicyGrant).
      const salesRow = [...page.element.querySelectorAll<HTMLElement>(".sdk-obj-perm-table tbody tr")]
        .find((row) => row.textContent?.includes("Sales Owners"))!;
      const viewBtn = [...salesRow.querySelectorAll<HTMLButtonElement>(".sdk-obj-perm-seg-btn")]
        .find((btn) => btn.textContent?.trim() === "View")!;
      viewBtn.click();

      await vi.waitFor(() => {
        expect(grantCalls).toContainEqual({
          targetId: CUSTOM_ID,
          input: { kind: "AGENT", id: CUSTOM_ID, action: "setPolicyGrant", policyId: "owner-policy", level: "VIEW" },
        });
      });

      // Remove Sales Owners policy -> dispatches permissions.change(removePolicyGrant).
      const removeBtn = [...salesRow.querySelectorAll<HTMLButtonElement>("button")]
        .find((btn) => btn.textContent?.trim() === "Remove")!;
      removeBtn.click();

      await vi.waitFor(() => {
        expect(revokeCalls).toEqual([{
          targetId: CUSTOM_ID,
          input: { kind: "AGENT", id: CUSTOM_ID, action: "removePolicyGrant", policyId: "owner-policy" },
        }]);
      });
    } finally {
      page.app.unmount();
    }
  });

  it("opens sharing screen and hides unified permissions component when canViewPermissions is false", async () => {
    const app = mountTwoEntryApp({
      appId: "agents",
      agents: DEFAULT_AGENTS.map((agent) => ({ ...agent, canEdit: false, canGrant: false })),
      initialPath: panelAddress("/agents/settings/detail", { selected: CUSTOM_ID, tab: "sharing" }),
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.querySelector('[data-field="/executionUserId"]')).toBeTruthy();
      });
      expect(page.element.textContent).toContain("read-only access");
      expect(page.element.querySelector('[data-field="/name"]')).toBeNull();
      expect([...page.element.querySelectorAll<HTMLElement>(".agent-detail-nav-item")]
        .map((item) => item.textContent?.trim())).toEqual([
        "Basic information",
        "Model",
        "Prompt",
        "Capabilities",
        "Data scope",
        "Permissions",
      ]);
      expect(page.element.querySelector(".sdk-obj-perm")).toBeNull();
      expect(app.reads.some((r) => "dataName" in r && r.memberPath[0]?.member === "permissions")).toBe(false);
      expect(headerDeleteButton(page)).toBeUndefined();

      await openDetailSection(page, "Basic information");
      await vi.waitFor(() => {
        expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.disabled).toBe(true);
      });
    } finally {
      page.app.unmount();
    }
  });

  it("shows system business-gate notice inside the sharing screen for system built-in agents", async () => {
    const app = mountTwoEntryApp({
      appId: "ontology",
      initialPath: panelAddress("/ontology/agents/detail", { selected: SYSTEM_ID, tab: "sharing" }),
    });
    const page = await app.open();
    try {
      await vi.waitFor(() => {
        expect(page.element.textContent).toContain("feature access gate");
        expect(page.element.textContent).toContain("Everyone in domain");
      });
      expect(page.element.querySelector(".sdk-obj-perm")).toBeTruthy();
      expect(page.element.textContent).not.toContain("Platform built-in");
      const screenHead = page.element.querySelector(".agent-detail-screen-head")?.textContent ?? "";
      expect(screenHead).toContain("Manage audience, policy access and unattended execution identity.");
      expect(detailSectionButton(page, "Permissions").getAttribute("aria-current")).toBe("page");
    } finally {
      page.app.unmount();
    }
  });

  it("opens default or configured chatPath with encoded agentId and guards dirty drafts", async () => {
    const encodedAgentId = "agent/team&x#1";
    const encodedAgent: MockAgent = {
      id: encodedAgentId,
      name: "Encoded Agent",
      description: "Verifies chatPath routing and agentId encoding",
      enabled: true,
      category: "custom",
    };

    const runChatScenario = async (configuredChatPath?: string) => {
      const expectedPath = configuredChatPath ?? "/agents/chat";
      const app = mountTwoEntryApp({
        appId: "ontology",
        ...(configuredChatPath ? { chatPath: configuredChatPath } : {}),
        agents: [encodedAgent, ...DEFAULT_AGENTS],
        initialPath: panelAddress("/ontology/agents/detail", { selected: encodedAgentId }),
      });
      const page = await app.open();
      try {
        await vi.waitFor(() => {
          expect(page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Encoded Agent");
        });

        const chatBtn = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")]
          .find((btn) => btn.textContent?.trim() === "Chat with this agent")!;
        expect(chatBtn).toBeTruthy();

        // Dirty draft blocks navigation to chat.
        const nameInput = page.element.querySelector<HTMLInputElement>('[data-field="/name"] input')!;
        nameInput.value = "Encoded Agent v2";
        nameInput.dispatchEvent(new Event("input"));
        const headerDraft = await vi.waitFor(() => {
          const found = page.element.querySelector<HTMLElement>(".sdk-page-header-draft");
          if (!found || !found.querySelector(".sdk-page-header-unsaved")) {
            throw new Error("Expected page header draft controls for dirty form");
          }
          return found;
        });

        chatBtn.click();
        await vi.waitFor(() => {
          expect(document.body.textContent).toContain("Save your changes before starting a chat with this agent.");
        });
        expect(app.router.currentRoute.value.path).toBe("/ontology/agents/detail");

        // Discard changes, then navigate to chat.
        const discardBtn = [...headerDraft.querySelectorAll<HTMLButtonElement>("button")]
          .find((btn) => btn.textContent?.trim() === "Discard")!;
        discardBtn.click();
        const discardBox = await vi.waitFor(() => {
          const found = document.querySelector<HTMLElement>(".el-message-box");
          if (!found) throw new Error("Expected discard confirm dialog");
          return found;
        });
        [...discardBox.querySelectorAll<HTMLButtonElement>("button")].find((btn) => btn.textContent?.trim() === "Discard")!.click();
        await vi.waitFor(() => {
          expect(page.element.querySelector(".sdk-page-header-unsaved")).toBeNull();
        });

        chatBtn.click();
        await vi.waitFor(() => {
          expect(app.router.currentRoute.value.path).toBe(expectedPath);
        });
        expect(app.router.currentRoute.value.query.agentId).toBe(encodedAgentId);
        expect(app.router.currentRoute.value.fullPath).toBe(panelAddress(expectedPath, { agentId: encodedAgentId }));
      } finally {
        page.app.unmount();
      }
    };

    await runChatScenario();
    await runChatScenario("/applications/custom-app/workbench");
  });

  it("disables the chat button with the owner reason for a disabled agent and re-enables it after saving enabled", async () => {
    const disabledAgent: MockAgent = {
      id: CUSTOM_ID,
      name: "Paused Analyst",
      description: "Currently disabled",
      enabled: false,
      category: "custom",
    };
    const app = mountTwoEntryApp({
      appId: "ontology",
      agents: [disabledAgent],
      initialPath: panelAddress("/ontology/agents/detail", { selected: CUSTOM_ID }),
    });
    const page = await app.open();
    try {
      const findChatButton = () => [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")]
        .find((btn) => btn.textContent?.trim() === "Chat with this agent") ?? null;

      await vi.waitFor(() => {
        const btn = findChatButton();
        expect(btn?.disabled).toBe(true);
        const trigger = page.element.querySelector<HTMLElement>(".agent-detail-chat-action .sdk-unavailable-trigger");
        expect(trigger?.getAttribute("aria-label")).toContain("This agent is disabled and cannot start a conversation.");
      });

      findChatButton()!.click();
      await nextTick();
      expect(app.router.currentRoute.value.path).toBe("/ontology/agents/detail");

      // Re-enable in the form and save; owner availability re-reads and restores the chat button.
      const enabledOption = [...page.element.querySelectorAll<HTMLElement>('[data-field="/enabled"] .el-segmented__item')]
        .find((el) => el.textContent?.trim() === "Enabled");
      expect(enabledOption).toBeTruthy();
      enabledOption!.click();

      const saveBtn = await vi.waitFor(() => {
        const found = [...page.element.querySelectorAll<HTMLButtonElement>(".sdk-page-header-draft button")]
          .find((btn) => btn.textContent?.trim() === "Save");
        if (!found) throw new Error("Expected Save button after enabling agent");
        return found;
      });
      saveBtn.click();

      await vi.waitFor(() => {
        const btn = findChatButton();
        expect(btn?.disabled).toBe(false);
        expect(page.element.querySelector(".agent-detail-chat-action .sdk-unavailable-trigger")).toBeNull();
      });

      findChatButton()!.click();
      await vi.waitFor(() => {
        expect(app.router.currentRoute.value.path).toBe("/agents/chat");
      });
      expect(app.router.currentRoute.value.query.agentId).toBe(CUSTOM_ID);
    } finally {
      page.app.unmount();
    }
  });
});
