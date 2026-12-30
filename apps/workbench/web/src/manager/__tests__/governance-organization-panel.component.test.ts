import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "@ontomato/panel-runtime";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "@ontomato/panel-runtime";
import orgPanelSource from "../../../../../../packages/builtin-panels/governance/governance-organization/panel.json";
import orgPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-organization/panel.html?raw";
import orgPanelModule from "../../../../../../packages/builtin-panels/governance/governance-organization/panel.mjs?raw";

/*
 * 治理层「组织架构」内置面板（builtin-product-governance-organization）真实渲染与交互回归测试：
 * - 左侧 ObjectTree 父子组织树、自动选中根组织、节点收起展开与切换部门联动
 * - 右侧工作区「成员」「岗位」「授权」页签切换，直属成员锁定状态/点击岗位标签；成员和岗位只管结构，授权表列出本组织给出的与继承的授权
 * - 标准弹窗：新建/编辑组织、添加成员、新建/编辑岗位、一个授权弹窗改角色和数据范围；查看权限跳到成员详情
 * - 未保存修改关闭弹窗拦截（confirmLeaveUnsaved）与窄容器 @container 布局约束
 */

const STAMP = "2026-11-24T00:00:00.000Z";

function buildExpandedPanel() {
  const typeEntries = Object.fromEntries(
    Object.entries(platformObjectTypes).map(([id, def]) => [
      id,
      {
        id,
        label: id,
        reads: def.reads ?? {},
        operations: (def.operations ?? []).map((op) => ({
          id: op,
          label: op,
          kind: op.endsWith(".save") ? ("form.save" as const) : ("action" as const),
          effect: "write" as const,
          batch: false,
          target: op.endsWith(".save")
            ? { source: "draft" as const, objectType: id }
            : { source: "input" as const, input: "target", objectType: id },
          input:
            op === "orgUnits.addMember"
              ? [{ name: "userId", label: "用户", required: true, schema: { type: "string" } }]
              : op === "orgMemberships.setLocked"
                ? [{ name: "locked", label: "锁定", required: true, schema: { type: "boolean" } }]
                : [],
        })),
      },
    ]),
  );

  const { state, members, ...decl } = orgPanelSource.manifest;
  const projections = new Map<string, { status: "ready"; projection: Record<string, unknown> }>();
  const placements: Record<string, unknown> = {};

  for (const [member, def] of Object.entries(members)) {
    const typed = def as { id: string; name?: string; description?: string };
    const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
      state: state as never,
      components: sdkComponents as never,
      typeTable: { objectTypes: typeEntries } as never,
    });
    projections.set(typed.id, {
      status: "ready",
      projection: {
        ...projection,
        id: typed.id,
        visibility: "platform",
        domainId: null,
        ownerId: null,
        editable: false,
        revision: 1,
        createdAt: STAMP,
        updatedAt: STAMP,
        name: typed.name ?? member,
        description: typed.description ?? member,
      },
    });
    placements[member] = { ...placement, target: { projectionId: typed.id } };
  }

  return {
    manifest: { ...decl, state, members: placements },
    projections,
  };
}

const ORG_UNITS = [
  {
    primaryKey: "org-root",
    className: "platform:OrgUnit",
    label: "e2e-公司",
    fields: {
      parentId: "0",
      code: "ORG-ROOT",
      description: "总公司",
      sort: 0,
      path: ["e2e-公司"],
      depth: 0,
      memberCount: 1,
      positionCount: 0,
      grantCount: 1,
    },
  },
  {
    primaryKey: "org-rd",
    className: "platform:OrgUnit",
    label: "e2e-研发部",
    fields: {
      parentId: "org-root",
      parent: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
      code: "ORG-RD",
      description: "负责核心产品研发",
      sort: 1,
      path: ["e2e-公司", "e2e-研发部"],
      depth: 1,
      memberCount: 2,
      positionCount: 1,
      grantCount: 1,
    },
  },
  {
    primaryKey: "org-fe",
    className: "platform:OrgUnit",
    label: "e2e-前端组",
    fields: {
      parentId: "org-rd",
      parent: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
      code: "ORG-FE",
      description: "",
      sort: 2,
      path: ["e2e-公司", "e2e-研发部", "e2e-前端组"],
      depth: 2,
      memberCount: 0,
      positionCount: 0,
      grantCount: 0,
    },
  },
];

const MEMBERS_BY_ORG: Record<string, unknown[]> = {
  "org-root": [
    {
      primaryKey: "org-root:u-alice",
      className: "platform:OrgMembership",
      label: "张三 (alice)",
      subtitle: "e2e-公司",
      fields: {
        orgId: "org-root",
        userId: "u-alice",
        user: { kind: "reference", className: "platform:User", primaryKey: "u-alice", label: "张三 (alice)" },
        locked: true,
        positions: [],
        positionCount: 0,
      },
      tones: { locked: "warning", user: "warning" },
    },
  ],
  "org-rd": [
    {
      primaryKey: "org-rd:u-bob",
      className: "platform:OrgMembership",
      label: "李四 (bob)",
      subtitle: "e2e-研发部",
      fields: {
        orgId: "org-rd",
        userId: "u-bob",
        user: { kind: "reference", className: "platform:User", primaryKey: "u-bob", label: "李四 (bob)" },
        locked: false,
        positions: [{ kind: "reference", className: "platform:OrgPosition", primaryKey: "pos-lead", label: "研发负责人" }],
        positionCount: 1,
      },
      tones: { locked: "default", user: "default" },
      tags: { positions: ["研发负责人"] },
    },
    {
      primaryKey: "org-rd:u-carol",
      className: "platform:OrgMembership",
      label: "王五 (carol)",
      subtitle: "e2e-研发部",
      fields: {
        orgId: "org-rd",
        userId: "u-carol",
        user: { kind: "reference", className: "platform:User", primaryKey: "u-carol", label: "王五 (carol)" },
        locked: true,
        positions: [],
        positionCount: 0,
      },
      tones: { locked: "warning", user: "warning" },
    },
  ],
  "org-fe": [],
};

const GRANTS_BY_ORG: Record<string, unknown[]> = {
  "org-root": [
    {
      primaryKey: "organization:org-root",
      className: "platform:OrgGrant",
      label: "e2e-公司直属成员",
      subtitle: "organization",
      fields: {
        grantType: "organization",
        sourceId: "org-root",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
        recipientDisplay: { kind: "json", value: { label: "e2e-公司直属成员", inherited: false, source: "e2e-公司" } },
        roles: [],
        scopes: { kind: "json", value: [] },
      },
    },
    {
      primaryKey: "subtree:org-root",
      className: "platform:OrgGrant",
      label: "e2e-公司及所有下级组织成员",
      subtitle: "subtree",
      fields: {
        grantType: "subtree",
        sourceId: "org-root",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
        recipientDisplay: { kind: "json", value: { label: "e2e-公司及所有下级组织成员", inherited: false, source: "e2e-公司" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-emp", label: "普通员工" }],
        scopes: { kind: "json", value: [{ scopeType: "self_descendants" }] },
      },
      tags: { roles: ["普通员工"], scopes: ["仅下级组织"] },
    },
  ],
  "org-rd": [
    {
      primaryKey: "subtree:org-rd",
      className: "platform:OrgGrant",
      label: "e2e-研发部及下级全体成员",
      subtitle: "subtree",
      fields: {
        grantType: "subtree",
        sourceId: "org-rd",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
        recipientDisplay: { kind: "json", value: { label: "e2e-研发部及下级全体成员", people: "2 人：李四、王五", inherited: false, source: "e2e-研发部" } },
        roles: [],
        scopes: { kind: "json", value: [] },
      },
    },
    {
      primaryKey: "organization:org-rd",
      className: "platform:OrgGrant",
      label: "e2e-研发部直属成员",
      subtitle: "organization",
      fields: {
        grantType: "organization",
        sourceId: "org-rd",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
        recipientDisplay: { kind: "json", value: { label: "e2e-研发部直属成员", people: "2 人：李四、王五", inherited: false, source: "e2e-研发部" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-dev", label: "研发工程师" }],
        scopes: { kind: "json", value: [] },
      },
      tags: { roles: ["研发工程师"] },
    },
    {
      primaryKey: "position:pos-lead",
      className: "platform:OrgGrant",
      label: "岗位「研发负责人」",
      subtitle: "position",
      fields: {
        grantType: "position",
        sourceId: "pos-lead",
        inherited: false,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-rd", label: "e2e-研发部" },
        recipientDisplay: { kind: "json", value: { label: "岗位「研发负责人」", people: "1 人：李四", inherited: false, source: "e2e-研发部" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-mgr", label: "部门经理" }],
        scopes: { kind: "json", value: [{ scopeType: "self_subtree" }] },
      },
      tags: { roles: ["部门经理"], scopes: ["e2e-研发部及下级全体成员"] },
    },
    {
      primaryKey: "subtree:org-root",
      className: "platform:OrgGrant",
      label: "e2e-公司及下级全体成员",
      subtitle: "subtree",
      fields: {
        grantType: "subtree",
        sourceId: "org-root",
        inherited: true,
        sourceUnit: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-root", label: "e2e-公司" },
        recipientDisplay: { kind: "json", value: { label: "e2e-公司及下级全体成员", people: "3 人：张三、李四、王五", inherited: true, source: "e2e-公司" } },
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-emp", label: "普通员工" }],
        scopes: { kind: "json", value: [{ scopeType: "self_descendants" }] },
      },
      tags: { roles: ["普通员工"], scopes: ["仅下级组织"] },
    },
  ],
};

const POSITIONS_BY_ORG: Record<string, unknown[]> = {
  "org-root": [],
  "org-rd": [
    {
      primaryKey: "pos-lead",
      className: "platform:OrgPosition",
      label: "研发负责人",
      subtitle: "e2e-公司 / e2e-研发部",
      fields: {
        orgId: "org-rd",
        description: "负责研发部日常管理",
        assignees: [{ kind: "reference", className: "platform:User", primaryKey: "u-bob", label: "李四 (bob)" }],
        roles: [{ kind: "reference", className: "platform:Role", primaryKey: "r-mgr", label: "部门经理" }],
        scopes: { kind: "json", value: [{ scopeType: "self_subtree" }] },
      },
      tags: {
        assignees: ["李四 (bob)"],
        roles: ["部门经理"],
        scopes: ["所在组织及下级"],
      },
    },
  ],
};

function makeFormDescription(kind: string, targetKey: string | null) {
  if (kind === "unit") {
    return {
      fields: [
        { path: "/name", label: "组织名称", control: { kind: "text" }, valueSchema: { type: "string" }, required: true, readOnly: false },
        {
          path: "/code",
          label: "组织编码",
          control: { kind: "text" },
          valueSchema: { type: "string" },
          required: false,
          readOnly: false,
          help: "可不填写；留空时由系统自动生成，填写后须在当前域内唯一。",
        },
      ],
      values: targetKey ? { name: "e2e-研发部", code: "ORG-RD" } : { name: "", code: "" },
      errors: [],
      save: { method: targetKey ? "PUT" : "POST", path: "/api/panel/governance/org-units", bodySchema: { type: "object" } },
    };
  }
  if (kind === "position") {
    return {
      fields: [
        { path: "/name", label: "岗位名称", control: { kind: "text" }, valueSchema: { type: "string" }, required: true, readOnly: false },
        { path: "/description", label: "描述", control: { kind: "text", multiline: true }, valueSchema: { type: "string" }, required: false, readOnly: false },
      ],
      values: targetKey ? { name: "研发负责人", description: "负责研发部日常管理" } : { name: "", description: "" },
      errors: [],
      save: { method: targetKey ? "PUT" : "POST", path: "/api/panel/governance/org-positions", bodySchema: { type: "object" } },
    };
  }
  return {
    sections: [
      { key: "roles", title: "角色" },
      { key: "scopes", title: "还能查看谁的数据", hint: "共享的只是这些人通过组织和岗位能看的数据行。" },
    ],
    fields: [
      {
        path: "/roleIds",
        label: "角色",
        section: "roles",
        control: {
          kind: "select",
          multiple: true,
          options: [{ value: "r-dev", label: "研发工程师", description: null, disabled: false, disabledReason: null }],
        },
        valueSchema: { type: "array", items: { type: "string" } },
        required: false,
        readOnly: false,
      },
      {
        path: "/relativeScope",
        label: "按组织位置",
        section: "scopes",
        help: "组织调整后自动跟着变。以「e2e-研发部」为准。",
        refreshOnChange: true,
        control: {
          kind: "select",
          presentation: "radio",
          options: [
            { value: "none", label: "不额外共享", description: null, disabled: false, disabledReason: null },
            { value: "self_subtree", label: "e2e-研发部及下级全体成员（2 人）", description: null, disabled: false, disabledReason: null },
          ],
        },
        valueSchema: { type: "string" },
        required: false,
        readOnly: false,
      },
      {
        path: "/targets",
        label: "另外指定",
        section: "scopes",
        help: "保存后，除了自己角色能看的数据，还能看 2 人的数据：李四、王五。",
        refreshOnChange: true,
        control: { kind: "select", multiple: true, filterable: true, options: [] },
        valueSchema: { type: "array", items: { type: "string" } },
        required: false,
        readOnly: false,
      },
    ],
    values: { roleIds: ["r-dev"], relativeScope: "self_subtree", targets: [] },
    errors: [],
    save: { method: "PUT", path: "/api/panel/governance/org-grants", bodySchema: { type: "object" } },
  };
}

const cleanups: Array<() => void> = [];

beforeAll(async () => {
  await useTemplateCompiler();
  installWorkbenchI18n();
});

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  for (const fn of cleanups.splice(0)) fn();
  document.body.innerHTML = "";
});

async function mountOrganizationPanel(options?: {
  confirmLeaveUnsaved?: () => Promise<boolean>;
  unavailable?: {
    unitSave?: string;
    addMember?: string;
    positionSave?: string;
    grantSave?: string;
  };
}) {
  const { manifest, projections } = buildExpandedPanel();
  /** The owner's units: a header delete removes one, as the owner reports it removed. */
  const units = [...ORG_UNITS];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const confirmLeaveMock = options?.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);
  const { element, template } = codedPanelTarget(orgPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;
  const readSlots: string[] = [];

  const panelSdk = panelModuleFor({
    manifest: manifest as never,
    element,
    template,
    install(app) {
      app.use(workbenchI18n());
      provideGlobalConfig(Vue.computed(() => ({ locale: zhCn })), app, true);
    },
    mounted(m) {
      mounted = m;
    },
    run: {
      pageKey: "permissions-organization",
      url: () => "/permissions/organization",
      label: () => "组织架构",
      initial: { memberDetailPath: "/permissions/members/detail" },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: () => {},
      confirmLeaveUnsaved: confirmLeaveMock,
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-organization" },
    messages: orgPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (preparation: { intentId: string; operationId: string }) => {
      if (preparation.operationId !== "orgHeader.delete") return { decision: "cancel" as const };
      const target = (mounted!.instance.state.values.value.selectedOrg as { primaryKey: string }).primaryKey;
      units.splice(units.findIndex((unit) => unit.primaryKey === target), 1);
      // As the platform host does: what the owner reports removed reaches the page before the receipt returns.
      const removed = { objectType: "platform:OrgUnit", primaryKey: target };
      const affected = { objects: [removed], objectTypes: ["platform:OrgUnit"], removed: [removed] };
      mounted!.refresh(null, affected);
      return {
        decision: "confirm" as const,
        response: { kind: "dispatched" as const, intentId: preparation.intentId, outcome: { kind: "success" as const, data: {}, affected } },
      };
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      post: async () => ({}),
      get: async () => ({}),
      async request(path: string, init?: { method?: string; body?: string }) {
        const payload = JSON.parse(init?.body ?? "{}") as { operationId?: string };
        if (path !== "/panel-operations/intents" || init?.method !== "POST") return Response.json({});
        return Response.json({
          intentId: "00000000-0000-4000-8000-000000000001",
          operationId: payload.operationId,
          label: payload.operationId,
          confirmation: { kind: "none" },
        });
      },
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if (!("operations" in request && request.operations === true)) {
        readSlots.push(slot);
      }
      if ("operations" in request && request.operations === true) {
        if (slot === "orgHeader") {
          return {
            status: "ready",
            value: {
              delete: {
                handlerRef: "orgUnits.delete",
                label: "删除",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: "orgUnits.delete" },
              },
            } as never,
          };
        }
        if (slot === "membersList") {
          return {
            status: "ready",
            value: {
              lockMember: {
                handlerRef: "orgMemberships.setLocked",
                label: "锁定",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { locked: { type: "boolean" } } },
                resultSchema: { type: "object" },
              },
              unlockMember: {
                handlerRef: "orgMemberships.setLocked",
                label: "解锁",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { locked: { type: "boolean" } } },
                resultSchema: { type: "object" },
              },
              removeMember: {
                handlerRef: "orgMemberships.remove",
                label: "移出本组织",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: "orgMemberships.remove" },
              },
            } as never,
          };
        }
        if (slot === "positionsList") {
          return {
            status: "ready",
            value: {
              deletePosition: {
                handlerRef: "orgPositions.delete",
                label: "删除",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: "orgPositions.delete" },
              },
            } as never,
          };
        }
        if (slot === "addMemberSubmit") {
          return {
            status: "ready",
            value: {
              addMember: {
                handlerRef: "orgUnits.addMember",
                label: "添加成员",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { userId: { type: "string" } }, required: ["userId"] },
                resultSchema: { type: "object" },
                ...(options?.unavailable?.addMember
                  ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason: options.unavailable.addMember } }
                  : {}),
              },
            } as never,
          };
        }
        if (slot.endsWith("Form")) {
          const objType = slot.includes("Position")
            ? "platform:OrgPosition"
            : slot.includes("grant")
              ? "platform:OrgGrant"
              : "platform:OrgUnit";
          const reason = objType === "platform:OrgPosition"
            ? options?.unavailable?.positionSave
            : objType === "platform:OrgGrant"
              ? options?.unavailable?.grantSave
              : options?.unavailable?.unitSave;
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${objType}.save`,
                label: "保存",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(reason ? { unavailable: { code: "MANAGEMENT_FORBIDDEN", reason } } : {}),
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      const dataName = "dataName" in request ? request.dataName : "";
      const inputs = (request.inputs ?? {}) as Record<string, unknown>;
      const targetKey =
        ((inputs.target as { primaryKey?: string } | undefined)?.primaryKey)
        ?? ((request as { selection?: { primaryKey?: string } }).selection?.primaryKey)
        ?? null;

      if (slot === "unitsList" && dataName === "rows") {
        return { status: "ready", value: [...units] as never };
      }
      if ((slot === "orgHeader" || slot === "orgDescription") && dataName === "record") {
        const found = units.find((u) => u.primaryKey === targetKey);
        return found ? { status: "ready", value: found as never } : { status: "empty" };
      }
      if (slot === "membersList" && dataName === "rows") {
        const rows = MEMBERS_BY_ORG[targetKey ?? ""] ?? [];
        return rows.length ? { status: "ready", value: rows as never } : { status: "empty" };
      }
      if (slot === "grantsList" && dataName === "rows") {
        const rows = GRANTS_BY_ORG[targetKey ?? ""] ?? [];
        return rows.length ? { status: "ready", value: rows as never } : { status: "empty" };
      }
      if (slot === "positionsList" && dataName === "rows") {
        const rows = POSITIONS_BY_ORG[targetKey ?? ""] ?? [];
        return rows.length ? { status: "ready", value: rows as never } : { status: "empty" };
      }
      if ((slot === "createUnitForm" || slot === "editUnitForm") && (dataName === "createForm" || dataName === "form")) {
        return { status: "ready", value: makeFormDescription("unit", slot === "editUnitForm" ? targetKey : null) as never };
      }
      if ((slot === "createPositionForm" || slot === "editPositionForm") && (dataName === "createForm" || dataName === "form")) {
        return { status: "ready", value: makeFormDescription("position", slot === "editPositionForm" ? targetKey : null) as never };
      }
      if (slot === "grantHeader" && dataName === "record") {
        return {
          status: "ready",
          value: { primaryKey: targetKey ?? "organization:org-rd", className: "platform:OrgGrant", label: "e2e-研发部直属成员", fields: {} } as never,
        };
      }
      if (slot === "grantForm" && dataName === "form") {
        return { status: "ready", value: makeFormDescription("grant", targetKey) as never };
      }
      if (slot === "memberCandidatePicker" && dataName === "options") {
        return {
          status: "ready",
          value: { options: [{ primaryKey: "u-dave", value: "u-dave", label: "赵六 (dave)", description: "dave" }], total: 1 } as never,
        };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(orgPanelModule, {
    vue: Vue as unknown as Record<string, unknown>,
    "@ontomato/sdk/panel": panelSdk as unknown as Record<string, unknown>,
  });

  cleanups.push(() => {
    mounted?.dispose();
    element.remove();
  });

  await vi.waitFor(
    async () => {
      await flushPromises();
      await Vue.nextTick();
      expect(element.textContent).toContain("e2e-公司");
      expect(element.textContent).toContain("e2e-研发部");
      expect(element.textContent).toContain("ORG-ROOT");
      expect(element.textContent).toContain("编辑");
      expect(element.textContent).toContain("删除");
    },
    { timeout: 4000 },
  );

  return { element, mounted: mounted!, navigateMock, confirmLeaveMock, readSlots };
}

describe("治理层「组织架构」内置面板渲染与交互", () => {
  it("渲染 ObjectTree 父子组织树、自动选中根组织，节点可收起展开且切部门联动右侧详情", async () => {
    const { element, mounted, readSlots } = await mountOrganizationPanel();

    // ObjectTree 使用父子层级模式，行内缩进体现 depth，默认全部展开
    const treeRows = () => [...element.querySelectorAll<HTMLElement>(".fui-path-tree-row--hierarchy")];
    const rows = treeRows();
    expect(rows).toHaveLength(3);
    expect(rows[0]!.style.paddingLeft).toBe("6px");
    expect(rows[1]!.style.paddingLeft).toBe("24px");
    expect(rows[2]!.style.paddingLeft).toBe("42px");
    // 组织树节点只显示名称，不渲染编码副标题；编码仅在右侧页头展示
    expect(element.querySelectorAll(".fui-path-tree-subtitle")).toHaveLength(0);
    expect(rows.map((r) => r.textContent?.trim())).toEqual(["e2e-公司", "e2e-研发部", "e2e-前端组"]);

    // 首屏自动选中根组织，展示其直属成员（已锁定：仅允许查看有效权限与解锁，不可移出）
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("ORG-ROOT");
        expect(element.textContent).toContain("张三 (alice)");
        expect(element.textContent).toContain("已锁定");
        expect(element.textContent).toContain("解锁");
        expect(element.textContent).not.toContain("移出本组织");
      },
      { timeout: 5000 },
    );

    // 点节点名选中子部门 e2e-研发部（含未锁定的李四与已锁定的王五，展示锁定/解锁与移出本组织）
    rows[1]!.querySelector<HTMLElement>(".fui-path-tree-body")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("ORG-RD");
        expect(element.textContent).toContain("负责核心产品研发");
        expect(element.textContent).toContain("李四 (bob)");
        expect(element.textContent).toContain("研发负责人");
        expect(element.textContent).toContain("锁定");
        expect(element.textContent).toContain("移出本组织");
      },
      { timeout: 5000 },
    );

    // 根节点三角只收起/展开，不改变当前选中组织
    rows[0]!.querySelector<HTMLElement>(".fui-path-tree-toggle")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(treeRows()).toHaveLength(1);
    expect((mounted.instance.state.values.value.selectedOrg as { primaryKey: string } | null)?.primaryKey).toBe("org-rd");
    treeRows()[0]!.querySelector<HTMLElement>(".fui-path-tree-toggle")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(treeRows()).toHaveLength(3);

    // 未切入「岗位」或「授权」页签时不预读对应表
    expect(readSlots).not.toContain("grantsList");
    expect(readSlots).not.toContain("positionsList");
  });

  it("「成员」「岗位」只管结构，「授权」一张表列出本组织给出的授权与继承授权，一个弹窗改完角色和数据范围", async () => {
    const { element, mounted } = await mountOrganizationPanel();

    // 切到 e2e-研发部（既有本级授权、岗位授权，又有来自 e2e-公司 的继承授权）
    mounted.instance.state.set("selectedOrg", { className: "platform:OrgUnit", primaryKey: "org-rd" });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("李四 (bob)");
      },
      { timeout: 5000 },
    );

    const tabButton = (label: string) =>
      [...element.querySelectorAll<HTMLButtonElement>(".org-tab")].find((el) => el.textContent?.trim() === label);
    const actionButtons = (label: string) =>
      [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].filter(
        (btn) => btn.textContent?.trim() === label,
      );

    // 「授权」页签：说明权限由三部分取并集；本组织及下级、直属成员、岗位依次列出，继承行带来源标签与人员概要
    tabButton("授权")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("全部取并集");
        expect(element.textContent).toContain("e2e-研发部直属成员");
        expect(element.textContent).toContain("岗位「研发负责人」");
        expect(element.textContent).toContain("1 人：李四");
        expect(element.textContent).toContain("e2e-研发部及下级全体成员");
        expect(element.textContent).toContain("继承自 e2e-公司");
        expect(element.textContent).toContain("仅下级组织");
      },
      { timeout: 5000 },
    );
    expect(actionButtons("编辑")).toHaveLength(3);
    const inheritedRow = [...element.querySelectorAll<HTMLElement>("tr")].find((row) =>
      row.textContent?.includes("继承自 e2e-公司"),
    );
    expect(inheritedRow!.textContent).not.toContain("编辑");
    expect(inheritedRow!.textContent).toContain("去来源组织修改");

    // 「岗位」页签只有岗位名和任职人，岗位的权限从「设置权限」打开同一个授权弹窗
    tabButton("岗位")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("研发负责人");
        expect(element.textContent).toContain("在「授权」页签统一设置");
        expect(element.textContent).not.toContain("部门经理");
      },
      { timeout: 5000 },
    );
    actionButtons("设置权限")[0]!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect((mounted.instance.state.values.value.editingGrant as { primaryKey: string } | null)?.primaryKey)
          .toBe("position:pos-lead");
        expect(document.body.textContent).toContain("编辑授权");
        expect(document.body.textContent).toContain("按组织位置");
        expect(document.body.textContent).toContain("另外指定");
        expect(document.body.textContent).toContain("还能看 2 人的数据");
      },
      { timeout: 5000 },
    );
    mounted.instance.state.set("editingGrant", null);
    await flushPromises();
    await Vue.nextTick();

    // 继承行「去来源组织修改」切到给出这条授权的组织，停在「授权」页签
    tabButton("授权")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(actionButtons("去来源组织修改")).toHaveLength(1);
      },
      { timeout: 5000 },
    );
    actionButtons("去来源组织修改")[0]!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect((mounted.instance.state.values.value.selectedOrg as { primaryKey: string } | null)?.primaryKey).toBe("org-root");
        expect(mounted.instance.state.values.value.tab).toBe("grants");
      },
      { timeout: 5000 },
    );
  });

  it("支持标准弹窗新建/编辑组织、添加成员、点击岗位进入岗位编辑、查看权限跳到成员详情", async () => {
    const { element, mounted, navigateMock } = await mountOrganizationPanel();

    // 创建组织时组织编码可手工输入，留空由系统生成
    const createOrgBtn = element.querySelector<HTMLButtonElement>('button[aria-label="创建组织"]');
    expect(createOrgBtn).not.toBeNull();
    createOrgBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.unitDialog).toBe("create");
        const dialog = document.body.querySelector(".el-dialog");
        expect(dialog).not.toBeNull();
        const inputs = [...dialog!.querySelectorAll<HTMLInputElement>('input[type="text"]')];
        expect(inputs.length).toBeGreaterThanOrEqual(2);
        expect(inputs[1]!.disabled).toBe(false);
        expect(dialog!.textContent).toContain("可不填写；留空时由系统自动生成，填写后须在当前域内唯一。");
      },
      { timeout: 5000 },
    );
    mounted.instance.state.set("unitDialog", "");
    await flushPromises();
    await Vue.nextTick();

    mounted.instance.state.set("selectedOrg", { className: "platform:OrgUnit", primaryKey: "org-rd" });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(element.textContent).toContain("李四 (bob)");
      },
      { timeout: 5000 },
    );

    // 打开「添加成员」弹窗，展示 ReferencePicker 与 OperationButton
    const addMemberBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find((btn) =>
      btn.textContent?.includes("添加成员"),
    );
    expect(addMemberBtn).toBeDefined();
    addMemberBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(document.body.querySelector(".el-dialog")).not.toBeNull();
        expect(document.body.textContent).toContain("从本域已有成员中选择");
      },
      { timeout: 5000 },
    );
    mounted.instance.state.setState({ addMemberDialog: false, addingMember: null, addingMemberUserId: "" });
    await flushPromises();
    await Vue.nextTick();

    // 成员行「查看权限」跳到成员详情的「角色与组织」页签，本页不再自带有效权限弹窗
    const viewPermBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-list-action-btn")].find(
      (btn) => btn.textContent?.trim() === "查看权限",
    );
    expect(viewPermBtn).toBeDefined();
    viewPermBtn!.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/members/detail?selected=u-bob&tab=roles");

    // 点击成员持有的岗位按钮直接打开该岗位的编辑弹窗
    const posTagBtn = [...element.querySelectorAll<HTMLButtonElement>(".org-position-btn")].find(
      (btn) => btn.textContent?.trim() === "研发负责人",
    );
    expect(posTagBtn).toBeDefined();
    posTagBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(mounted.instance.state.values.value.positionDialog).toBe("edit");
        expect((mounted.instance.state.values.value.editingPosition as { primaryKey: string } | null)?.primaryKey).toBe("pos-lead");
        expect(document.body.textContent).toContain("编辑组织岗位");
      },
      { timeout: 5000 },
    );
  });

  it("表单弹窗（组织/岗位/授权）有未保存修改时经 :before-close 守卫拦截，取消离开保住草稿与弹窗可见态，确认离开才关闭", async () => {
    let allowLeave = false;
    const confirmLeaveUnsaved = vi.fn().mockImplementation(async () => allowLeave);
    const { element, mounted } = await mountOrganizationPanel({ confirmLeaveUnsaved });

    const visibleOverlay = () =>
      [...document.body.querySelectorAll<HTMLElement>(".el-overlay")].find(
        (overlay) => overlay.style.display !== "none",
      ) ?? null;
    const visibleDialog = () => visibleOverlay()?.querySelector<HTMLElement>(".el-dialog") ?? null;

    // 1. 组织编辑弹窗：变脏后分别尝试右上角叉号、遮罩点击与 Escape，取消离开均保持打开且输入内容不丢
    const editBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find(
      (btn) => btn.textContent?.trim() === "编辑",
    );
    expect(editBtn).toBeDefined();
    editBtn!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(visibleDialog()?.querySelector("input")).not.toBeNull();
      },
      { timeout: 5000 },
    );

    const input = visibleDialog()!.querySelector<HTMLInputElement>("input")!;
    input.value = "已修改但未保存的组织名";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    // 1a. 右上角叉号
    const closeBtn = visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!;
    closeBtn.click();
    await flushPromises();
    await Vue.nextTick();

    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(1);
    expect(mounted.instance.state.values.value.unitDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("已修改但未保存的组织名");

    // 1b. 遮罩点击（Element Plus useSameTarget 需要 mousedown + mouseup + click 落在同一个遮罩目标上）
    const overlayMask = visibleOverlay()!.querySelector<HTMLElement>(".el-overlay-dialog") ?? visibleOverlay()!;
    overlayMask.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    overlayMask.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    overlayMask.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(2);
    expect(mounted.instance.state.values.value.unitDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("已修改但未保存的组织名");

    // 1c. Escape 键（Element Plus FocusTrap / useModal 监听 keydown Escape）
    visibleDialog()!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(3);
    expect(mounted.instance.state.values.value.unitDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("已修改但未保存的组织名");

    // 再次点击关闭并同意放弃 -> 只弹窗确认一次并干净关闭
    allowLeave = true;
    closeBtn.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        await Vue.nextTick();
        expect(mounted.instance.state.values.value.unitDialog).toBe("");
      },
      { timeout: 5000 },
    );
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(4);

    // 2. 岗位编辑弹窗：经 :before-close 拦截（取消离开不关闭）
    allowLeave = false;
    mounted.instance.state.setState({
      selectedOrg: { className: "platform:OrgUnit", primaryKey: "org-rd" },
      positionDialog: "edit",
      editingPosition: { className: "platform:OrgPosition", primaryKey: "pos-lead" },
    });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(visibleDialog()?.textContent).toContain("编辑组织岗位");
        expect(visibleDialog()?.querySelector("input")).not.toBeNull();
      },
      { timeout: 5000 },
    );
    const posInput = visibleDialog()!.querySelector<HTMLInputElement>("input")!;
    posInput.value = "未保存的岗位名";
    posInput.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(5);
    expect(mounted.instance.state.values.value.positionDialog).toBe("edit");
    expect(visibleDialog()?.querySelector<HTMLInputElement>("input")?.value).toBe("未保存的岗位名");

    // 确认放弃后关闭
    allowLeave = true;
    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        await Vue.nextTick();
        expect(mounted.instance.state.values.value.positionDialog).toBe("");
      },
      { timeout: 5000 },
    );
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(6);

    // 3. 授权弹窗（无未保存改动时直接经 :before-close 关闭，不弹确认）
    mounted.instance.state.set("editingGrant", { className: "platform:OrgGrant", primaryKey: "organization:org-rd" });
    await vi.waitFor(
      async () => {
        await flushPromises();
        expect(visibleDialog()?.textContent).toContain("按组织位置");
      },
      { timeout: 5000 },
    );
    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await vi.waitFor(
      async () => {
        await flushPromises();
        await Vue.nextTick();
        expect(mounted.instance.state.values.value.editingGrant).toBeNull();
      },
      { timeout: 5000 },
    );
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(6);
  });

  it("组织树与详情同页：删除子组织或根组织后不跳离本页，树按原有规则重新选中首个节点", async () => {
    const { element, mounted, navigateMock } = await mountOrganizationPanel();
    const selectedKey = () => (mounted.instance.state.values.value.selectedOrg as { primaryKey: string } | null)?.primaryKey;
    async function deleteSelected(code: string) {
      let remove: HTMLButtonElement | undefined;
      await vi.waitFor(async () => {
        await flushPromises();
        expect(element.textContent).toContain(code);
        remove = [...element.querySelectorAll<HTMLButtonElement>(".org-detail-head button")]
          .find((button) => button.textContent?.trim() === "删除" && !button.disabled);
        expect(remove).toBeDefined();
      }, { timeout: 5000 });
      remove!.click();
    }

    mounted.instance.state.set("selectedOrg", { className: "platform:OrgUnit", primaryKey: "org-fe" });
    await deleteSelected("ORG-FE");
    await vi.waitFor(async () => {
      await flushPromises();
      expect(selectedKey()).toBe("org-root");
      expect(element.querySelectorAll(".fui-path-tree-row--hierarchy")).toHaveLength(2);
    }, { timeout: 5000 });

    await deleteSelected("ORG-ROOT");
    await vi.waitFor(async () => {
      await flushPromises();
      expect(selectedKey()).toBe("org-rd");
    }, { timeout: 5000 });
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it("无组织管理更改权限时，组织/成员/岗位/授权入口均置灰并展示 Java 返回的拒绝原因", async () => {
    const unitReason = "需要「组织架构」的更改权限以编辑组织。";
    const memberReason = "需要「组织架构」的更改权限以添加成员。";
    const positionReason = "需要「组织架构」的更改权限以管理岗位。";
    const grantReason = "需要「组织架构」的更改权限以编辑授权。";

    const { element, mounted } = await mountOrganizationPanel({
      unavailable: {
        unitSave: unitReason,
        addMember: memberReason,
        positionSave: positionReason,
        grantSave: grantReason,
      },
    });

    mounted.instance.state.set("selectedOrg", { className: "platform:OrgUnit", primaryKey: "org-rd" });
    await vi.waitFor(async () => {
      await flushPromises();
      const createOrgBtn = element.querySelector<HTMLButtonElement>('[data-test="create-org-btn"]');
      const editOrgBtn = element.querySelector<HTMLButtonElement>('[data-test="edit-org-btn"]');
      const addMemberBtn = element.querySelector<HTMLButtonElement>('[data-test="add-org-member-btn"]');
      const posChipBtn = element.querySelector<HTMLButtonElement>(".org-position-btn");
      expect(createOrgBtn?.disabled).toBe(true);
      expect(createOrgBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(unitReason);
      expect(editOrgBtn?.disabled).toBe(true);
      expect(editOrgBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(unitReason);
      expect(addMemberBtn?.disabled).toBe(true);
      expect(addMemberBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(memberReason);
      expect(posChipBtn?.disabled).toBe(true);
      expect(posChipBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(positionReason);
    }, { timeout: 5000 });

    mounted.instance.state.set("tab", "positions");
    await vi.waitFor(async () => {
      await flushPromises();
      const createPosBtn = element.querySelector<HTMLButtonElement>('[data-test="create-position-btn"]');
      const editPosBtn = element.querySelector<HTMLButtonElement>('[data-local-action="editPosition"]');
      const setPermBtn = element.querySelector<HTMLButtonElement>('[data-local-action="setPermissions"]');
      expect(createPosBtn?.disabled).toBe(true);
      expect(createPosBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(positionReason);
      expect(editPosBtn?.disabled).toBe(true);
      expect(editPosBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(positionReason);
      expect(setPermBtn?.disabled).toBe(true);
      expect(setPermBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(grantReason);
    }, { timeout: 5000 });

    mounted.instance.state.set("tab", "grants");
    await vi.waitFor(async () => {
      await flushPromises();
      const editGrantBtn = element.querySelector<HTMLButtonElement>('[data-local-action="editGrant"]');
      expect(editGrantBtn?.disabled).toBe(true);
      expect(editGrantBtn?.closest(".sdk-unavailable-trigger")?.getAttribute("aria-label")).toContain(grantReason);
    }, { timeout: 5000 });
  });
});
