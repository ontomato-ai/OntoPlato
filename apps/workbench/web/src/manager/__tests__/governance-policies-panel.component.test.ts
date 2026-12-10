import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { panelFormDescriptionSchema, panelRowOperationKey } from "@ontomato/contracts/panel-projection";
import {
  DELETE_PERMISSION_POLICY,
  GRANT_POLICY_ENTRIES,
  INSPECT_POLICY_ACCESS,
  LIST_PENDING_POLICY_GRANTS,
  LIST_PENDING_POLICY_GRANTS_SUMMARY,
  PERMISSION_POLICY,
  PREVIEW_POLICY_ENTRY_GRANT,
  PREVIEW_POLICY_ENTRY_REVOKE,
  RESOLVE_PENDING_POLICY_GRANT,
  REVOKE_POLICY_ENTRIES,
  USER,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/workbench-ui/i18n";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "../../../../../../packages/platform-shell/src/panel-host";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "../../../../../../packages/platform-web/src/panel-module";
import policiesPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policies/panel.json";
import policiesPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policies/panel.html?raw";
import policiesPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policies/panel.mjs?raw";
import policyDetailPanelSource from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policy-detail/panel.json";
import policyDetailPanelHtml from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policy-detail/panel.html?raw";
import policyDetailPanelModule from "../../../../../../packages/platform-admin/resources/builtin-panels/governance-policy-detail/panel.mjs?raw";

/*
 * 治理层「权限策略」双入口内置面板组件级回归测试：
 * 1) 目录面板（builtin-product-governance-policies）：
 *    - 每页 20 条分页查询与搜索、类型标签、描述列、角色数/子策略数
 *    - 点击表格行与行尾「编辑」按钮跳转 `/permissions/policies/detail?selected=<id>`
 *    - 创建弹窗单向 :model-value + :before-close 守卫、创建成功后关闭并跳转新建策略详情页
 *    - 行尾删除（permissionPolicies.delete, target:{row:true}）与含子策略属主禁用态
 * 2) 详情面板（builtin-product-governance-policy-detail）：
 *    - postType=1（接口策略）：单表单渲染基本信息 + 管理操作（按属主分组展示「查看 / 更改」分类与分组快捷切换）；单次 save 提交
 *    - postType=2（对象策略）：双栏数据类列表与列/行徽章、切换 selectedClass 渲染对应类 fieldPermissions
 *      与 rowPermission、全局批量设列权跳过主键锁定行（disabled:true）、切类保留草稿与单次 save、
 *      返回未保存守卫与删除成功清空草稿直返目录
 */

const STAMP = "2026-11-24T00:00:00.000Z";

interface MockPolicy {
  id: string;
  postName: string;
  postType: 1 | 2 | 3;
  postDesc: string;
  roleCount: number;
  childCount: number;
  deleteUnavailableReason?: string;
  managementGroups: Record<string, "READ" | "CHANGE">;
  entryIds?: string[];
  dataPermissions: Record<string, { fieldPermissions: Record<string, number>; rowPermission: string }>;
}

function makeInitialPolicies(): MockPolicy[] {
  const rows: MockPolicy[] = [
    {
      id: "policy-api-parent",
      postName: "平台运营基础策略",
      postType: 1,
      postDesc: "包含基础只读管理操作权限，且下挂子策略用于校验删除禁用",
      roleCount: 3,
      childCount: 2,
      deleteUnavailableReason: "该权限策略下存在子策略，请先移除子策略",
      managementGroups: { authorization: "READ" },
      dataPermissions: {},
    },
    {
      id: "policy-data-sales",
      postName: "华东销售数据策略",
      postType: 2,
      postDesc: "按大区限制订单行级权限与客户敏感字段列权",
      roleCount: 2,
      childCount: 0,
      managementGroups: {},
      dataPermissions: {
        SalesOrder: {
          fieldPermissions: {
            id: 0,
            orderNo: 1,
            amount: 2,
            "amount.sum": 1,
          },
          rowPermission: "region = '${org.region}'",
        },
        CustomerProfile: {
          fieldPermissions: {
            customerId: 0,
            customerName: 0,
            phone: 0,
          },
          rowPermission: "",
        },
      },
    },
    {
      id: "policy-api-leaf",
      postName: "审计查询策略",
      postType: 1,
      postDesc: "仅用于审计日志查看",
      roleCount: 0,
      childCount: 0,
      managementGroups: { records: "READ" },
      dataPermissions: {},
    },
  ];
  for (let i = 4; i <= 25; i += 1) {
    rows.push({
      id: `policy-extra-${String(i).padStart(2, "0")}`,
      postName: `扩展策略-${String(i).padStart(2, "0")}`,
      postType: i % 2 === 0 ? 1 : 2,
      postDesc: `第 ${i} 条权限策略描述`,
      roleCount: i % 4,
      childCount: 0,
      managementGroups: {},
      dataPermissions: {},
    });
  }
  return rows;
}

function toPolicyRecord(policy: MockPolicy) {
  return {
    primaryKey: policy.id,
    className: PERMISSION_POLICY,
    label: policy.postName,
    subtitle: policy.postDesc,
    fields: {
      postName: policy.postName,
      postType: policy.postType,
      postTypeLabel: policy.postType === 2 ? "数据权限" : "API 和菜单权限",
      postDesc: policy.postDesc,
      roleCount: policy.roleCount,
      childCount: policy.childCount,
    },
    tones: {
      postTypeLabel: policy.postType === 2 ? "warning" : "info",
    },
  };
}

function makeCreateFormDescription() {
  return {
    fields: [
      {
        path: "/postName",
        label: "策略名称",
        control: { kind: "text", multiline: false, maxLength: 64 },
        valueSchema: { type: "string" },
        required: true,
        readOnly: false,
      },
      {
        path: "/postType",
        label: "策略类型",
        control: {
          kind: "select",
          multiple: false,
          presentation: "radio",
          options: [
            { value: 1, label: "API 和菜单权限", description: null, disabled: false, disabledReason: null },
            { value: 2, label: "数据权限", description: null, disabled: false, disabledReason: null },
          ],
        },
        valueSchema: { type: "number" },
        required: true,
        readOnly: false,
      },
      {
        path: "/postDesc",
        label: "描述",
        control: { kind: "text", multiline: true, rows: 3, maxLength: 256 },
        valueSchema: { type: "string" },
        required: false,
        readOnly: false,
      },
    ],
    values: {
      postName: "",
      postType: 1,
      postDesc: "",
    },
    errors: [],
    save: {
      method: "POST" as const,
      path: "/panel/governance/policies/save",
      bodySchema: { type: "object" },
    },
  };
}

function mockDataClassSummaries(policy: MockPolicy) {
  return Object.entries(policy.dataPermissions)
    .filter(([, entry]) => Object.values(entry.fieldPermissions).some((value) => value !== 0) || entry.rowPermission.trim().length > 0)
    .map(([className, entry]) => ({
      className,
      visibleFieldCount: Object.values(entry.fieldPermissions).filter((value) => value === 1 || value === 2).length,
    }));
}

interface MockManagementGroup {
  groupId: string;
  name: string;
  levels: Array<"READ" | "CHANGE">;
  operationCount: number;
  operations: Array<{ id: string; name: string; access: "READ" | "CHANGE" }>;
}

function makeEditFormDescription(
  policy: MockPolicy,
  managementGroupCatalog: MockManagementGroup[],
  entryOptions: Array<{ value: string; label: string; groupPath?: string[] }> = [],
) {
  const baseFields: Record<string, unknown>[] = [
    {
      path: "/postName",
      label: "策略名称",
      control: { kind: "text", multiline: false, maxLength: 64 },
      valueSchema: { type: "string" },
      required: true,
      readOnly: false,
    },
    {
      path: "/postType",
      label: "策略类型",
      control: {
        kind: "select",
        multiple: false,
        presentation: "radio",
        options: [
          { value: 1, label: "接口策略", description: null, disabled: false, disabledReason: null },
          { value: 2, label: "对象策略", description: null, disabled: false, disabledReason: null },
        ],
      },
      valueSchema: { type: "number" },
      required: true,
      readOnly: true,
      readOnlyReason: "策略创建后不可修改类型",
    },
    {
      path: "/postDesc",
      label: "描述",
      control: { kind: "text", multiline: true, rows: 3, maxLength: 256 },
      valueSchema: { type: "string" },
      required: false,
      readOnly: false,
    },
  ];

  if (policy.postType === 1) {
    return {
      fields: [
        ...baseFields,
        {
          path: "/managementGroups",
          label: "接口功能组权限",
          control: {
            kind: "choice-matrix",
            presentation: "table",
            rowHeader: "功能组",
            choiceHeader: "权限",
            options: [
              { value: "none", label: "无权限", description: null, disabled: false, disabledReason: null },
              { value: "READ", label: "查看", description: null, disabled: false, disabledReason: null },
              { value: "CHANGE", label: "更改", description: null, disabled: false, disabledReason: null },
            ],
            rows: managementGroupCatalog.map((group) => ({
              key: group.groupId,
              label: group.name,
              description: `${group.operationCount} 项操作`,
              disabled: false,
              disabledReason: null,
            })),
          },
          valueSchema: { type: "object", additionalProperties: { type: "string" } },
          required: false,
          readOnly: false,
        },
      ],
      values: {
        postName: policy.postName,
        postType: policy.postType,
        postDesc: policy.postDesc,
        managementGroups: { ...policy.managementGroups },
        managementGroupCatalog: structuredClone(managementGroupCatalog),
        usageRoleCount: policy.roleCount,
        usageUserCount: policy.roleCount * 2,
        usageRoles: Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` })),
      },
      errors: [],
      save: {
        method: "POST" as const,
        path: "/panel/governance/policies/save",
        bodySchema: { type: "object" },
      },
    };
  }

  if (policy.postType === 3) {
    const tierOptions = [
      { value: "none", label: "无权限", description: null, disabled: false, disabledReason: null },
      { value: "use", label: "使用", description: null, disabled: false, disabledReason: null },
      { value: "use_edit", label: "使用+编辑", description: null, disabled: false, disabledReason: null },
    ];
    const matrixField = (path: string, label: string, rows: unknown[] = []) => ({
      path, label,
      control: { kind: "choice-matrix", presentation: "table", options: tierOptions, rows },
      valueSchema: { type: "object" }, required: false, readOnly: false,
    });
    const selectField = (path: string, label: string, options: unknown[]) => ({
      path, label,
      control: { kind: "select", multiple: true, presentation: "checklist", options },
      valueSchema: { type: "array", items: { type: "string" } }, required: false, readOnly: false,
    });
    const actionOptions = [{ value: "act-close", label: "关闭订单", description: null, disabled: false, disabledReason: null }];
    const actionItemField = (path: string, label: string, control: Record<string, unknown>, required = true) => ({
      path, label, control, valueSchema: { type: "string" }, required, readOnly: false,
    });
    const usageRoles = Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` }));
    return {
      fields: [
        ...baseFields,
        {
          path: "/entryIds", label: "应用入口",
          control: { kind: "select", multiple: true, presentation: "checklist", options: entryOptions.map((opt) => ({
            value: opt.value, label: opt.label, description: opt.value, groupPath: opt.groupPath ?? ["销售应用"], disabled: false, disabledReason: null,
          })) },
          valueSchema: { type: "array", items: { type: "string" } }, required: false, readOnly: true,
        },
        matrixField("/panelGrants", "面板", [{ key: "p-order", label: "订单面板", description: null, disabled: false, disabledReason: null }]),
        matrixField("/agentGrants", "智能体", [
          {
            key: "0b3a58e3-e523-40d2-982d-8f8d8ed5f869",
            label: "0b3a58e3-e523-40d2-982d-8f8d8ed5f869",
            badge: "已不存在",
            description: "该智能体已不存在（ID：0b3a58e3-e523-40d2-982d-8f8d8ed5f869），移除后保存即可清理此条无效授权。",
            disabled: false,
            disabledReason: null,
          },
        ]),
        {
          path: "/actionGrants", label: "Action",
          control: {
            kind: "object-array", presentation: "table", defaultItem: { actionId: "", scopeKind: "all", className: "", field: "" },
            itemFields: [
              actionItemField("/actionId", "Action", { kind: "select", multiple: false, options: actionOptions }),
              actionItemField("/scopeKind", "范围", { kind: "select", multiple: false, options: [{ value: "all", label: "全部", description: null, disabled: false, disabledReason: null }] }),
              actionItemField("/className", "类", { kind: "text", multiline: false }, false),
              actionItemField("/field", "字段", { kind: "text", multiline: false }, false),
            ],
          },
          valueSchema: { type: "array" }, required: false, readOnly: false,
        },
        matrixField("/actionEditGrants", "Action 编辑"),
        matrixField("/workflowGrants", "工作流"),
        selectField("/createKinds", "新建产品层对象", []),
        selectField("/createCapabilityKinds", "新建能力层对象", []),
        selectField("/workflowCreate", "新建流程", [{ value: "true", label: "新建流程", description: null, disabled: false, disabledReason: null }]),
      ],
      values: {
        postName: policy.postName, postType: policy.postType, postDesc: policy.postDesc,
        entryIds: [...(policy.entryIds ?? [])], panelGrants: {},
        agentGrants: { "0b3a58e3-e523-40d2-982d-8f8d8ed5f869": "use" },
        actionGrants: [], actionEditGrants: {},
        workflowGrants: {}, createKinds: [], createCapabilityKinds: [], workflowCreate: [],
        grantVocabulary: [
          { key: "entry", label: "入口", hint: "入口只能通过「加入口」带出后写入", kinds: [{ kind: "ENTRY", label: "入口", field: "/entryIds", verbs: ["ENTER"] }] },
          { key: "product", label: "产品层对象", hint: "", kinds: [
            { kind: "PANEL", label: "面板", field: "/panelGrants", verbs: ["CREATE", "EDIT", "USE"], creationField: "/createKinds" },
            { kind: "AGENT", label: "智能体", field: "/agentGrants", verbs: ["CREATE", "EDIT", "USE", "VIEW"], creationField: "/createKinds" },
          ] },
          { key: "capability", label: "能力层对象", hint: "", kinds: [
            { kind: "ACTION", label: "动作", field: "/actionGrants", verbs: ["CREATE", "EDIT", "EXECUTE"], creationField: "/createCapabilityKinds" },
            { kind: "WORKFLOW", label: "工作流", field: "/workflowGrants", verbs: ["CREATE", "EDIT"], creationField: "/workflowCreate" },
          ] },
        ],
        entryUsage: [], usageRoleCount: policy.roleCount, usageUserCount: policy.roleCount * 2, usageRoles,
      },
      errors: [],
      save: { method: "POST" as const, path: "/panel/governance/policies/save", bodySchema: { type: "object" } },
    };
  }

  return {
    fields: [
      ...baseFields,
      {
        path: "/dataPermissions",
        label: "数据权限规则",
        control: {
          kind: "object",
          fields: [
            {
              path: "/SalesOrder",
              label: "销售订单",
              help: "SalesOrder",
              control: {
                kind: "object",
                fields: [
                  {
                    path: "/fieldPermissions",
                    label: "字段列权限",
                    control: {
                      kind: "choice-matrix",
                      options: [
                        { value: 0, label: "无权限", description: null, disabled: false, disabledReason: null },
                        { value: 1, label: "可见", description: null, disabled: false, disabledReason: null },
                        { value: 2, label: "仅分组", description: null, disabled: false, disabledReason: null },
                      ],
                      rows: [
                        {
                          key: "id",
                          label: "订单主键",
                          description: "id",
                          badge: "string",
                          disabled: true,
                          disabledReason: "主键字段始终保留既有权限，不可修改",
                        },
                        {
                          key: "orderNo",
                          label: "订单号",
                          description: "orderNo",
                          badge: "string",
                          disabled: false,
                          disabledReason: null,
                        },
                        {
                          key: "amount",
                          label: "金额",
                          description: "amount",
                          badge: "number",
                          disabled: false,
                          disabledReason: null,
                        },
                        {
                          key: "amount.sum",
                          label: "总金额",
                          description: "amount.sum",
                          badge: "指标",
                          disabled: false,
                          disabledReason: null,
                        },
                      ],
                    },
                    valueSchema: { type: "object" },
                    required: true,
                    readOnly: false,
                  },
                  {
                    path: "/rowPermission",
                    label: "行级过滤条件",
                    control: {
                      kind: "text",
                      multiline: true,
                      rows: 4,
                      variables: [
                        {
                          label: "对象属性",
                          items: [{ label: "大区", value: "region", badge: "string" }],
                        },
                        {
                          label: "账号与组织属性",
                          items: [{ label: "所属大区", value: "${org.region}", badge: "org" }],
                        },
                      ],
                    },
                    valueSchema: { type: "string" },
                    required: false,
                    readOnly: false,
                  },
                ],
              },
              valueSchema: { type: "object" },
              required: true,
              readOnly: false,
            },
            {
              path: "/CustomerProfile",
              label: "客户档案",
              help: "CustomerProfile",
              control: {
                kind: "object",
                fields: [
                  {
                    path: "/fieldPermissions",
                    label: "字段列权限",
                    control: {
                      kind: "choice-matrix",
                      options: [
                        { value: 0, label: "无权限", description: null, disabled: false, disabledReason: null },
                        { value: 1, label: "可见", description: null, disabled: false, disabledReason: null },
                        { value: 2, label: "仅分组", description: null, disabled: false, disabledReason: null },
                      ],
                      rows: [
                        {
                          key: "customerId",
                          label: "客户主键",
                          description: "customerId",
                          badge: "string",
                          disabled: true,
                          disabledReason: "主键字段始终保留既有权限，不可修改",
                        },
                        {
                          key: "customerName",
                          label: "客户名称",
                          description: "customerName",
                          badge: "string",
                          disabled: false,
                          disabledReason: null,
                        },
                        {
                          key: "phone",
                          label: "手机号",
                          description: "phone",
                          badge: "string",
                          disabled: false,
                          disabledReason: null,
                        },
                      ],
                    },
                    valueSchema: { type: "object" },
                    required: true,
                    readOnly: false,
                  },
                  {
                    path: "/rowPermission",
                    label: "行级过滤条件",
                    control: {
                      kind: "text",
                      multiline: true,
                      rows: 4,
                      variables: [
                        {
                          label: "对象属性",
                          items: [{ label: "客户名称", value: "customerName", badge: "string" }],
                        },
                      ],
                    },
                    valueSchema: { type: "string" },
                    required: false,
                    readOnly: false,
                  },
                ],
              },
              valueSchema: { type: "object" },
              required: true,
              readOnly: false,
            },
          ],
        },
        valueSchema: { type: "object" },
        required: true,
        readOnly: false,
      },
    ],
    values: {
      postName: policy.postName,
      postType: policy.postType,
      postDesc: policy.postDesc,
      ...(policy.entryIds ? { entryIds: [...policy.entryIds] } : {}),
      dataPermissions: Object.fromEntries(
        Object.entries(policy.dataPermissions)
          .filter(
            ([, entry]) =>
              entry.rowPermission.trim().length > 0
              || Object.values(entry.fieldPermissions).some((value) => value !== 0),
          )
          .map(([className, entry]) => [className, structuredClone(entry)]),
      ),
      dataClassSummaries: mockDataClassSummaries(policy),
      usageRoleCount: policy.roleCount,
      usageUserCount: policy.roleCount * 2,
      usageRoles: Array.from({ length: policy.roleCount }, (_, index) => ({ id: `role-${index + 1}`, name: `角色 ${index + 1}` })),
    },
    errors: [],
    save: {
      method: "POST" as const,
      path: "/panel/governance/policies/save",
      bodySchema: { type: "object" },
    },
  };
}

/** Owner operations that read or write the page itself instead of one target record. */
const PAGE_LEVEL_OPERATIONS = new Set<string>([LIST_PENDING_POLICY_GRANTS_SUMMARY]);

function buildExpandedPanel(panelSource: { manifest: { state: Record<string, unknown>; members: Record<string, unknown> } }) {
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
            : PAGE_LEVEL_OPERATIONS.has(op)
              ? { source: "none" as const }
              : { source: "input" as const, input: "target", objectType: id },
          input: [],
        })),
      },
    ]),
  );

  const { state, members, ...decl } = panelSource.manifest;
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
  vi.restoreAllMocks();
});

async function mountCatalogPanel(options?: {
  confirmLeaveUnsaved?: () => Promise<boolean>;
  pendingOperationsReady?: Promise<void>;
}) {
  const { manifest, projections } = buildExpandedPanel(policiesPanelSource as never);
  const policies = makeInitialPolicies();
  const queryCalls: Array<{ search?: string; page?: { number: number; size: number } }> = [];
  const dispatchedCalls: Array<{ operationId: string; invocation: Record<string, unknown> }> = [];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();
  const confirmLeaveMock = options?.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);

  const { element, template } = codedPanelTarget(policiesPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;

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
      pageKey: "permissions-policies",
      url: () => "/permissions/policies",
      label: () => "权限策略",
      initial: { detailPath: "/permissions/policies/detail" },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: notifyMock,
      confirmLeaveUnsaved: confirmLeaveMock,
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-policies" },
    messages: policiesPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (preparation: { intentId: string; operationId: string }) => {
      const last = dispatchedCalls.at(-1);
      const call = (
        last?.invocation as {
          call?: { target?: { kind?: string; primaryKey?: string }; input?: { values?: Record<string, unknown> } };
        }
      )?.call;

      if (preparation.operationId.endsWith(".save")) {
        const values = call?.input?.values ?? {};
        const createdId = `policy-new-${policies.length + 1}`;
        policies.unshift({
          id: createdId,
          postName: String(values.postName ?? "").trim(),
          postType: Number(values.postType) === 2 ? 2 : 1,
          postDesc: String(values.postDesc ?? ""),
          roleCount: 0,
          childCount: 0,
          managementGroups: {},
          dataPermissions: {},
        });
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: {
              kind: "success" as const,
              message: "创建成功",
              created: { objectType: PERMISSION_POLICY, primaryKey: createdId },
              data: { id: createdId } as Record<string, string>,
            },
          },
        };
      }

      if (preparation.operationId.endsWith(".deletePolicy")) {
        const targetId = call?.target?.primaryKey ?? "";
        const idx = policies.findIndex((p) => p.id === targetId);
        if (idx >= 0) policies.splice(idx, 1);
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: { kind: "success" as const, message: "策略已删除", data: {} as Record<string, string> },
          },
        };
      }

      throw new Error(`Unexpected operation ${preparation.operationId}`);
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/read" && init?.method === "POST") {
          return Response.json({ kind: "json", value: { total: 0, policies: [] } });
        }
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as {
            operationId: string;
            call?: Record<string, unknown>;
            calls?: Record<string, unknown>[];
          };
          dispatchedCalls.push({
            operationId: payload.operationId,
            invocation: payload.call ? { call: payload.call } : { calls: payload.calls },
          });
          const intentId = `00000000-0000-4000-8000-${String(dispatchedCalls.length).padStart(12, "0")}`;
          return new Response(
            JSON.stringify({
              intentId,
              operationId: payload.operationId,
              label: payload.operationId,
              confirmation: { kind: "none" },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      },
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if ("operations" in request && request.operations === true) {
        if (slot === "policiesList") {
          return {
            status: "ready",
            value: {
              deletePolicy: {
                handlerRef: DELETE_PERMISSION_POLICY,
                label: "删除权限策略",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "row" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                inspectImpact: { handlerRef: `${DELETE_PERMISSION_POLICY}.inspect-impact` },
              },
            } as never,
          };
        }
        if (slot === "createPolicyForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${PERMISSION_POLICY}.save`,
                label: "保存权限策略",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        if (slot === "policyPending") {
          await options?.pendingOperationsReady;
          return {
            status: "ready",
            value: {
              listPendingSummary: {
                handlerRef: LIST_PENDING_POLICY_GRANTS_SUMMARY,
                label: "按策略查看待确认授权",
                kind: "action",
                effect: "read",
                batch: false,
                target: { source: "none" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "policiesList") {
        const inputs = (request.inputs ?? {}) as { search?: string };
        const runtime = (request.runtimeParams ?? {}) as { search?: string; page?: { number: number; size: number } };
        const search = runtime.search ?? inputs.search ?? "";
        const page = runtime.page;
        queryCalls.push({ ...(search ? { search } : {}), ...(page ? { page } : {}) });
        const keyword = search.trim().toLowerCase();
        const filtered = keyword
          ? policies.filter(
              (p) => p.postName.toLowerCase().includes(keyword) || p.postDesc.toLowerCase().includes(keyword),
            )
          : policies;
        const pageNum = page?.number ?? 1;
        const pageSize = page?.size ?? 20;
        const slice = filtered.slice((pageNum - 1) * pageSize, pageNum * pageSize);
        const rowOperations: Record<string, Record<string, { available: boolean; unavailable?: { reason: string } }>> = {};
        for (const row of slice) {
          const rowKey = panelRowOperationKey({ className: PERMISSION_POLICY, primaryKey: row.id });
          rowOperations[rowKey] = {
            deletePolicy: row.deleteUnavailableReason
              ? { available: false, unavailable: { reason: row.deleteUnavailableReason } }
              : { available: true },
          };
        }
        return {
          status: "ready",
          value: {
            rows: slice.map(toPolicyRecord),
            total: filtered.length,
          } as never,
          rowOperations: rowOperations as never,
        };
      }

      if (slot === "createPolicyForm") {
        const desc = panelFormDescriptionSchema.parse(makeCreateFormDescription());
        return { status: "ready", value: desc as never };
      }

      return { status: "empty" };
    },
  });

  await runPanelModule(policiesPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();
  cleanups.push(() => {
    mounted?.dispose();
  });
  await Vue.nextTick();

  return {
    element,
    mounted: mounted!,
    policies,
    queryCalls,
    dispatchedCalls,
    navigateMock,
    notifyMock,
    confirmLeaveMock,
  };
}

async function mountDetailPanel(options: {
  policy: MockPolicy;
  managementGroupCatalog?: MockManagementGroup[];
  entryOptions?: Array<{
    value: string;
    label: string;
    groupPath?: string[];
  }>;
  previewResponse?: (input: Record<string, unknown>) => Record<string, unknown>;
  pendingResponse?: () => Record<string, unknown>;
  inspectResponse?: (input: Record<string, unknown>) => Record<string, unknown>;
  saveOutcome?: (values: Record<string, unknown>) => {
    kind: "refusal";
    code: string;
    message: string;
    errors?: Array<{
      field: string;
      code: "required" | "invalid_option" | "invalid_number" | "invalid_time" | "invalid_array" | "invalid_object" | "value_too_long" | "target_unavailable" | "invalid_format" | "already_exists";
      message: string;
    }>;
  } | null;
  confirmLeaveUnsaved?: () => Promise<boolean>;
}) {
  const { manifest, projections } = buildExpandedPanel(policyDetailPanelSource as never);
  const policy = structuredClone(options.policy);
  const managementGroupCatalog: MockManagementGroup[] = structuredClone(
    options.managementGroupCatalog ?? [
      {
        groupId: "authorization",
        name: "权限与策略管理",
        levels: ["READ", "CHANGE"],
        operationCount: 2,
        operations: [
          { id: "authorization.policies.read", name: "查看权限策略", access: "READ" },
          { id: "authorization.policies.change", name: "更改权限策略", access: "CHANGE" },
        ],
      },
      {
        groupId: "records",
        name: "日志与监控",
        levels: ["READ"],
        operationCount: 1,
        operations: [
          { id: "records.audit.read", name: "查看审计日志", access: "READ" },
        ],
      },
      {
        groupId: "production-environment",
        name: "生产环境",
        levels: ["CHANGE"],
        operationCount: 1,
        operations: [
          { id: "production-environment.publish", name: "发布至生产环境", access: "CHANGE" },
        ],
      },
    ],
  );

  const formReadCalls: Array<{ draft: Record<string, unknown> | null }> = [];
  const readOpCalls: Array<{ operationId: string; target: unknown; input: Record<string, unknown> }> = [];
  const dispatchedCalls: Array<{ operationId: string; invocation: Record<string, unknown> }> = [];
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const navigateBackMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();
  const confirmLeaveMock = options.confirmLeaveUnsaved ?? vi.fn().mockResolvedValue(true);

  const { element, template } = codedPanelTarget(policyDetailPanelHtml);
  document.body.append(element);

  let mounted: DirectPanelMount | undefined;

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
      pageKey: "permissions-policy-detail",
      url: () => `/permissions/policies/detail?selected=${encodeURIComponent(policy.id)}`,
      label: () => policy.postName,
      initial: {
        selected: { className: PERMISSION_POLICY, primaryKey: policy.id },
        catalogPath: "/permissions/policies",
        membersPath: "/permissions/members",
        roleDetailPath: "/permissions/roles/detail",
      },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: notifyMock,
      navigateBack: navigateBackMock,
      confirmLeaveUnsaved: confirmLeaveMock,
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-policy-detail" },
    messages: policyDetailPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (
      preparation: { intentId: string; operationId: string },
      hooks?: { onDispatched?: (response: never) => void },
    ) => {
      const last = dispatchedCalls.at(-1);
      const call = (
        last?.invocation as {
          call?: { target?: { kind?: string; primaryKey?: string } | null; input?: { values?: Record<string, unknown> } };
        }
      )?.call;

      if (preparation.operationId.endsWith(".save")) {
        const values = call?.input?.values ?? {};
        const customOutcome = options.saveOutcome?.(values) ?? null;
        if (customOutcome) {
          return {
            decision: "confirm" as const,
            response: {
              kind: "dispatched" as const,
              intentId: preparation.intentId,
              outcome: customOutcome,
            },
          };
        }
        if (typeof values.postName === "string") policy.postName = values.postName;
        if (typeof values.postDesc === "string") policy.postDesc = values.postDesc;
        if (values.managementGroups && typeof values.managementGroups === "object") {
          policy.managementGroups = structuredClone(values.managementGroups as MockPolicy["managementGroups"]);
        }
        if (values.dataPermissions && typeof values.dataPermissions === "object") {
          policy.dataPermissions = structuredClone(values.dataPermissions as MockPolicy["dataPermissions"]);
        }
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: { kind: "success" as const, message: "保存成功", data: { id: policy.id } as Record<string, string | boolean> },
          },
        };
      }

      if (preparation.operationId.endsWith(".delete")) {
        // As the platform host does: what the owner reports removed reaches the page before the receipt returns.
        const removed = { objectType: PERMISSION_POLICY, primaryKey: policy.id };
        const affected = { objects: [removed], objectTypes: [PERMISSION_POLICY], removed: [removed] };
        const response = {
          kind: "dispatched" as const,
          intentId: preparation.intentId,
          outcome: { kind: "success" as const, message: "权限策略已删除", data: {} as Record<string, string | boolean>, affected },
        };
        hooks?.onDispatched?.(response as never);
        mounted?.refresh(null, affected);
        return { decision: "confirm" as const, response };
      }

      if (preparation.operationId === "policyAccess.grantEntries") {
        const input = (call?.input ?? {}) as { entryIds?: string[]; acceptedObjects?: unknown[] };
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: {
              kind: "success" as const,
              message: "写入成功",
              data: {
                policyId: policy.id,
                grantedEntryCount: Array.isArray(input.entryIds) ? input.entryIds.length : 0,
                grantedObjectCount: Array.isArray(input.acceptedObjects) ? input.acceptedObjects.length : 0,
              } as Record<string, string | number>,
            },
          },
        };
      }

      if (preparation.operationId === "policyAccess.revokeEntries") {
        const input = (call?.input ?? {}) as { entryIds?: string[]; acceptedObjects?: unknown[] };
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: {
              kind: "success" as const,
              message: "已移除",
              data: {
                policyId: policy.id,
                revokedEntryCount: Array.isArray(input.entryIds) ? input.entryIds.length : 0,
                revokedObjectCount: Array.isArray(input.acceptedObjects) ? input.acceptedObjects.length : 0,
              } as Record<string, string | number>,
            },
          },
        };
      }

      if (preparation.operationId === "policyAccess.resolvePending") {
        const input = (call?.input ?? {}) as { resolutions?: unknown[] };
        return {
          decision: "confirm" as const,
          response: {
            kind: "dispatched" as const,
            intentId: preparation.intentId,
            outcome: {
              kind: "success" as const,
              message: "已处理",
              data: {
                policyId: policy.id,
                resolvedCount: Array.isArray(input.resolutions) ? input.resolutions.length : 0,
              } as Record<string, string | number>,
            },
          },
        };
      }

      throw new Error(`Unexpected operation ${preparation.operationId}`);
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as {
            operationId: string;
            call?: Record<string, unknown>;
            calls?: Record<string, unknown>[];
          };
          dispatchedCalls.push({
            operationId: payload.operationId,
            invocation: payload.call ? { call: payload.call } : { calls: payload.calls },
          });
          const intentId = `00000000-0000-4000-8000-${String(dispatchedCalls.length).padStart(12, "0")}`;
          return new Response(
            JSON.stringify({
              intentId,
              operationId: payload.operationId,
              label: payload.operationId,
              confirmation: { kind: "none" },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (path === "/panel-operations/read" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as {
            operationId: string;
            call?: { target?: unknown; input?: Record<string, unknown> };
          };
          const input = payload.call?.input ?? {};
          readOpCalls.push({ operationId: payload.operationId, target: payload.call?.target, input });
          let value: Record<string, unknown> = {};
          if (payload.operationId === "policyAccess.previewEntryGrant") {
            value = options.previewResponse?.(input) ?? {
              policyId: policy.id,
              entries: [],
              candidates: [],
              existingGrants: [],
              targetPolicyRoleIds: [],
              publishedActions: [],
              summary: { entryCount: 0, candidateCount: 0, grantableCount: 0, defaultSelectedCount: 0 },
            };
          } else if (payload.operationId === "policyAccess.objectGrantCandidates") {
            value = { items: [] };
          } else if (payload.operationId === "policyAccess.previewEntryRevoke") {
            value = {
              policyId: policy.id,
              entryId: String(input.entryId ?? ""),
              objects: [],
              impact: { roleCount: policy.roleCount, userCount: policy.roleCount * 2, roles: [] },
            };
          } else if (payload.operationId === "policyAccess.listPending") {
            value = options.pendingResponse?.() ?? {
              policyId: policy.id,
              canManage: true,
              targetPolicyRoleIds: [],
              items: [],
            };
          } else if (payload.operationId === "policyAccess.inspectAccess") {
            value = options.inspectResponse?.(input) ?? {
              subjectId: String(input.subjectId ?? ""),
              entryId: String(input.entryId ?? ""),
              targetPolicyId: policy.id,
              targetPolicyRoleIds: [],
              subjectRoleIds: [],
              entry: { kind: "ENTRY", id: String(input.entryId ?? ""), verb: "ENTER", allowed: false, sources: [] },
              items: [],
              missingGrantableItems: [],
            };
          }
          return new Response(
            JSON.stringify({ kind: "json", value }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
      },
    } as never,
    read: async (request) => {
      const slot = request.memberPath?.[0]?.member ?? "";
      if ("operations" in request && request.operations === true) {
        if (slot === "policyForm") {
          return {
            status: "ready",
            value: {
              save: {
                handlerRef: `${PERMISSION_POLICY}.save`,
                label: "保存权限策略",
                kind: "form.save",
                effect: "write",
                batch: false,
                target: { source: "draft", slot },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        if (slot === "deletePolicy") {
          return {
            status: "ready",
            value: {
              delete: {
                handlerRef: DELETE_PERMISSION_POLICY,
                label: "删除权限策略",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
                ...(policy.deleteUnavailableReason
                  ? { unavailable: { reason: policy.deleteUnavailableReason } }
                  : {}),
              },
            } as never,
          };
        }
        if (slot === "policyAccess") {
          return {
            status: "ready",
            value: {
              previewEntryGrant: {
                handlerRef: PREVIEW_POLICY_ENTRY_GRANT,
                label: "预览入口带出授权",
                kind: "action",
                effect: "read",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { entryIds: { type: "array" } } },
                resultSchema: { type: "object" },
              },
              grantEntries: {
                handlerRef: GRANT_POLICY_ENTRIES,
                label: "写入入口与对象授权",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { entryIds: { type: "array" }, acceptedObjects: { type: "array" } } },
                resultSchema: { type: "object" },
              },
              previewEntryRevoke: {
                handlerRef: PREVIEW_POLICY_ENTRY_REVOKE,
                label: "预览移除入口",
                kind: "action",
                effect: "read",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { entryId: { type: "string" } } },
                resultSchema: { type: "object" },
              },
              revokeEntries: {
                handlerRef: REVOKE_POLICY_ENTRIES,
                label: "移除入口授权",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { entryIds: { type: "array" }, acceptedObjects: { type: "array" } } },
                resultSchema: { type: "object" },
              },
              listPending: {
                handlerRef: LIST_PENDING_POLICY_GRANTS,
                label: "查看待确认授权",
                kind: "action",
                effect: "read",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: {} },
                resultSchema: { type: "object" },
              },
              resolvePending: {
                handlerRef: RESOLVE_PENDING_POLICY_GRANT,
                label: "处理待确认授权",
                kind: "action",
                effect: "write",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { resolutions: { type: "array" } } },
                resultSchema: { type: "object" },
              },
              inspectAccess: {
                handlerRef: INSPECT_POLICY_ACCESS,
                label: "检查访问授权",
                kind: "action",
                effect: "read",
                batch: false,
                target: { source: "input", input: "target" },
                inputSchema: { type: "object", properties: { subjectId: { type: "string" }, entryId: { type: "string" } } },
                resultSchema: { type: "object" },
              },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "header" || slot === "defaultPolicyBanner") {
        return { status: "ready", value: toPolicyRecord(policy) as never };
      }
      if (slot === "inspectSubjectPicker") {
        return {
          status: "ready",
          value: {
            options: [
              { value: "user-alice", label: "Alice (alice)", primaryKey: "user-alice" },
            ],
          } as never,
        };
      }
      if (slot === "dataClassPicker" && "dataName" in request && request.dataName === "options") {
        const all = [
          { primaryKey: "SalesOrder", value: "SalesOrder", label: "销售订单", description: "SalesOrder" },
          { primaryKey: "CustomerProfile", value: "CustomerProfile", label: "客户档案", description: "CustomerProfile" },
        ];
        const options = all.filter((option) => {
          const entry = policy.dataPermissions[option.value];
          return !entry || (!entry.rowPermission && Object.values(entry.fieldPermissions).every((tier) => tier === 0));
        });
        return {
          status: "ready",
          value: { options, total: options.length } as never,
        };
      }
      if (slot === "objectPicker" && "dataName" in request && request.dataName === "options") {
        return {
          status: "ready",
          value: { options: [], total: 0 } as never,
        };
      }
      if (slot === "policyForm") {
        const runtime = (request.runtimeParams ?? {}) as { draft?: Record<string, unknown> };
        const inputs = (request.inputs ?? {}) as { draft?: Record<string, unknown> };
        const draft = runtime.draft ?? inputs.draft ?? null;
        formReadCalls.push({ draft: draft ? structuredClone(draft) : null });
        const desc = makeEditFormDescription(policy, managementGroupCatalog, options.entryOptions ?? []);
        if (draft) {
          desc.values = { ...desc.values, ...draft } as typeof desc.values;
        }
        return { status: "ready", value: panelFormDescriptionSchema.parse(desc) as never };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(policyDetailPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();
  cleanups.push(() => {
    mounted?.dispose();
  });
  await Vue.nextTick();

  return {
    element,
    mounted: mounted!,
    policy,
    formReadCalls,
    readOpCalls,
    dispatchedCalls,
    navigateMock,
    navigateBackMock,
    notifyMock,
    confirmLeaveMock,
  };
}

describe("governance-policies catalog panel component", () => {
  it("keeps the pending entry disabled while loading and opens its dialog once the operation is ready", async () => {
    let finishPendingOperations!: () => void;
    const pendingOperationsReady = new Promise<void>((resolve) => {
      finishPendingOperations = resolve;
    });
    const { element, notifyMock } = await mountCatalogPanel({ pendingOperationsReady });

    await vi.waitFor(
      () => {
        expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
      },
      { timeout: 15_000 },
    );

    const pendingEntry = element.querySelector<HTMLButtonElement>('[data-action="open-pending-grants"]')!;
    expect(pendingEntry.disabled).toBe(true);

    pendingEntry.click();
    await flushPromises();
    expect(document.body.querySelector('[data-dialog="pending-grants"]')).toBeNull();
    expect(notifyMock.mock.calls.filter(([message]) => (message as { kind?: string })?.kind === "error")).toHaveLength(0);

    finishPendingOperations();
    await vi.waitFor(() => expect(pendingEntry.disabled).toBe(false));

    pendingEntry.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-dialog="pending-grants"]')).not.toBeNull();
    });
  }, 20_000);

  it("renders 20 rows/page, navigates to detail on row click, and enforces row-level delete availability in overflow menu", async () => {
    const { element, queryCalls, navigateMock, dispatchedCalls } = await mountCatalogPanel();

    await vi.waitFor(
      () => {
        expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
      },
      { timeout: 15_000 },
    );
    expect(queryCalls[0]?.page).toEqual({ number: 1, size: 20 });

    const rows = [...element.querySelectorAll<HTMLTableRowElement>("tbody tr")];
    expect(rows[0]!.textContent).toContain("平台运营基础策略");
    expect(rows[0]!.textContent).toContain("API 和菜单权限");
    expect(rows[1]!.textContent).toContain("华东销售数据策略");
    expect(rows[1]!.textContent).toContain("数据权限");

    // No inline Edit or Delete buttons on rows; Delete is tucked inside the `···` overflow menu.
    expect(
      [...rows[0]!.querySelectorAll<HTMLButtonElement>("button")].some(
        (b) => b.textContent?.trim() === "编辑" || b.textContent?.trim() === "删除",
      ),
    ).toBe(false);
    expect(rows[0]!.querySelector(".sdk-object-list-action-more-btn")).not.toBeNull();

    // Clicking a row navigates to /permissions/policies/detail?selected=<id>
    rows[1]!.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=policy-data-sales");

    // Row 0 has childCount=2 -> opening `···` shows disabled deletePolicy with owner reason in hover/focus tooltip
    rows[0]!.querySelector<HTMLButtonElement>(".sdk-object-list-action-more-btn")!.click();
    await flushPromises();
    const deleteItems = [...document.body.querySelectorAll<HTMLElement>('[data-operation="deletePolicy"]')];
    const parentDelete = deleteItems[0]!;
    expect(parentDelete.getAttribute("aria-disabled")).toBe("true");
    const parentDeleteTrigger = parentDelete.querySelector<HTMLElement>(".sdk-unavailable-trigger");
    expect(parentDeleteTrigger?.getAttribute("aria-label")).toBe("删除: 该权限策略下存在子策略，请先移除子策略");

    // Row 2 (policy-api-leaf) has no children -> opening `···` and clicking delete dispatches permissionPolicies.delete
    rows[2]!.querySelector<HTMLButtonElement>(".sdk-object-list-action-more-btn")!.click();
    await flushPromises();
    const leafDelete = [...document.body.querySelectorAll<HTMLElement>('[data-operation="deletePolicy"]')][2]!;
    expect(leafDelete.getAttribute("aria-disabled")).not.toBe("true");
    leafDelete.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls).toHaveLength(1);
    });
    expect(dispatchedCalls[0]).toMatchObject({
      operationId: "policiesList.deletePolicy",
      invocation: {
        call: {
          target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: "policy-api-leaf" },
          input: {},
        },
      },
    });
  }, 20_000);

  it("guards create dialog close on unsaved edits and navigates to newly created policy detail after save", async () => {
    const confirmLeaveUnsaved = vi.fn<[], Promise<boolean>>().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { element, mounted, navigateMock, dispatchedCalls } = await mountCatalogPanel({
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelectorAll("tbody tr")).toHaveLength(20);
    }, { timeout: 15_000 });

    // Open create dialog via PageHeader primary button
    const createBtn = [...element.querySelectorAll<HTMLButtonElement>("button")].find((b) =>
      b.textContent?.includes("创建权限策略"),
    )!;
    createBtn.click();
    await vi.waitFor(() => {
      expect(mounted.instance.state.values.value.creating).toBe(true);
      expect(document.body.querySelector(".el-dialog")).not.toBeNull();
    });

    const visibleDialog = () =>
      [...document.body.querySelectorAll<HTMLElement>(".el-overlay")]
        .find((overlay) => overlay.style.display !== "none")
        ?.querySelector<HTMLElement>(".el-dialog") ?? null;

    await vi.waitFor(
      () => {
        expect(visibleDialog()?.querySelector<HTMLInputElement>("input.el-input__inner, input")).not.toBeNull();
      },
      { timeout: 5000 },
    );

    // Dirty the create form
    const nameInput = visibleDialog()!.querySelector<HTMLInputElement>("input.el-input__inner, input")!;
    nameInput.value = "新测试策略";
    nameInput.dispatchEvent(new Event("input", { bubbles: true }));
    await flushPromises();
    await Vue.nextTick();

    // First close attempt via X button -> user rejects leaving -> dialog remains open
    visibleDialog()!.querySelector<HTMLButtonElement>(".el-dialog__headerbtn")!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(confirmLeaveUnsaved).toHaveBeenCalledTimes(1);
    expect(mounted.instance.state.values.value.creating).toBe(true);

    // Submit create form -> closes dialog and navigates directly to detail page of newly created policy
    const submitBtn = [...visibleDialog()!.querySelectorAll<HTMLButtonElement>("button")].find(
      (b) => b.textContent?.trim() === "创建",
    )!;
    expect(submitBtn.disabled).toBe(false);
    submitBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "createPolicyForm.save")).toBe(true);
      expect(mounted.instance.state.values.value.creating).toBe(false);
      expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=policy-new-26");
    });
  }, 20_000);
});

describe("governance-policy-detail panel component", () => {
  it("renders postType=1 single function-group table with level coupling, expandable operations, quick buttons, and saves in one transaction", async () => {
    const initial = makeInitialPolicies()[0]!;
    const { element, mounted, dispatchedCalls } = await mountDetailPanel({ policy: initial });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-section="management-groups"]')).not.toBeNull();
    });
    expect(element.querySelector('[data-section="basic"]')).toBeNull();
    expect(element.textContent).toContain('被 3 个角色使用 · 影响 6 人');
    expect(element.querySelector('[data-section="data"]')).toBeNull();

    // All function groups render in one table immediately.
    expect(element.querySelector('[data-op-group-row="authorization"]')).not.toBeNull();
    expect(element.querySelector('[data-op-group-row="records"]')).not.toBeNull();
    expect(element.querySelector('[data-op-group-row="production-environment"]')).not.toBeNull();
    // Read-only group has no CHANGE checkbox; change-only group has no READ checkbox.
    expect(element.querySelector('[data-op-group-check="records:CHANGE"]')).toBeNull();
    expect(element.querySelector('[data-op-group-check="production-environment:READ"]')).toBeNull();

    // Expanding a group reveals its operation names inline.
    expect(element.querySelector('[data-op-group-details="authorization"]')).toBeNull();
    element.querySelector<HTMLButtonElement>('[data-op-group-expand="authorization"]')!.click();
    await Vue.nextTick();
    const details = element.querySelector('[data-op-group-details="authorization"]')!;
    expect(details).not.toBeNull();
    expect(details.textContent).toContain("查看权限策略");
    expect(details.textContent).toContain("更改权限策略");

    // Checking CHANGE on a mixed group automatically implies READ; unchecking READ clears both.
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    element.querySelector<HTMLInputElement>('[data-op-group-check="authorization:CHANGE"] input')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementGroups).toEqual({ authorization: "CHANGE" });

    element.querySelector<HTMLInputElement>('[data-op-group-check="authorization:READ"] input')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementGroups).toEqual({});

    // "全部只读" grants READ to every group that supports READ (not change-only groups).
    element.querySelector<HTMLButtonElement>('[data-action="management-all-readonly"]')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementGroups).toEqual({
      authorization: "READ",
      records: "READ",
    });

    // "清空" clears all groups.
    element.querySelector<HTMLButtonElement>('[data-action="management-clear"]')!.click();
    await Vue.nextTick();
    expect(formHandle.values.value.managementGroups).toEqual({});

    // Grant authorization:CHANGE and records:READ, rename policy, and save in one transaction.
    formHandle.set("/postName", "平台运营基础策略-已修改");
    element.querySelector<HTMLInputElement>('[data-op-group-check="authorization:CHANGE"] input')!.click();
    element.querySelector<HTMLInputElement>('[data-op-group-check="records:READ"] input')!.click();
    await flushPromises();
    await Vue.nextTick();

    expect(formHandle.dirty.value).toBe(true);
    expect(formHandle.values.value.postName).toBe("平台运营基础策略-已修改");
    expect(formHandle.values.value.managementGroups).toEqual({
      authorization: "CHANGE",
      records: "READ",
    });

    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
      b.textContent?.includes("Save") || b.textContent?.includes("保存"),
    )!;
    saveBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyForm.save")).toBe(true);
    });
    const saveCall = dispatchedCalls.find((c) => c.operationId === "policyForm.save")!;
    expect(saveCall.invocation).toMatchObject({
      call: {
        target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: "policy-api-parent" },
        input: {
          values: {
            postName: "平台运营基础策略-已修改",
            managementGroups: {
              authorization: "CHANGE",
              records: "READ",
            },
          },
        },
      },
    });
  });

  it("renders postType=2 as a granted-class table, edits rows and fields in the drawer, adds classes through the picker, and saves one draft", async () => {
    const initial = makeInitialPolicies()[1]!;
    const confirmLeaveUnsaved = vi.fn<[], Promise<boolean>>().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const { element, mounted, dispatchedCalls, navigateMock } = await mountDetailPanel({
      policy: initial,
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-section="data"]')).not.toBeNull();
    });
    expect(element.querySelector('[data-section="management-operations"]')).toBeNull();

    // Only classes already granted appear in the table: SalesOrder is configured, CustomerProfile is not.
    expect(element.textContent).toContain("销售订单");
    expect(element.textContent).toContain("region = '${org.region}'");
    expect(element.querySelector('[data-section="data"]')?.textContent).not.toContain("客户档案");
    expect(element.querySelector('[data-class-name]')).toBeNull();
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).toContain("3");
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).not.toContain("有未保存的修改");

    // Edit opens the right drawer with both the column matrix and row-condition editor in the same form draft.
    const editBtn = [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) =>
      button.textContent?.trim() === "编辑",
    )!;
    editBtn.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector(".el-drawer")).not.toBeNull();
      expect(document.body.querySelector(".el-drawer")?.textContent).toContain("订单号");
      expect(document.body.querySelector(".el-drawer")?.textContent).toContain("行级过滤条件");
    });

    const formHandle = mounted.instance.forms.handle("policyForm")!;
    formHandle.set("/dataPermissions/SalesOrder/rowPermission", "region = 'east'");
    await flushPromises();
    await Vue.nextTick();
    expect(formHandle.dirty.value).toBe(true);
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).toContain("有未保存的修改");
    expect(element.querySelectorAll('[data-section="data"] .policy-data-row')[1]?.textContent).not.toContain("3");

    // Add class uses a picker of not-yet-granted classes, then opens the same drawer for the first selected class.
    const addBtn = [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) =>
      button.textContent?.includes("添加类"),
    )!;
    addBtn.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector(".el-dialog")?.textContent).toContain("客户档案");
    });
    const pickerRow = document.body.querySelector<HTMLElement>('[data-picker-option="CustomerProfile"]')!;
    expect(pickerRow.textContent).toContain("客户档案");
    pickerRow.click();
    await flushPromises();
    await Vue.nextTick();
    document.body.querySelector<HTMLButtonElement>("[data-picker-confirm]")!.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector(".el-drawer")?.textContent).toContain("客户档案");
    });

    // The table and drawer do not save by themselves; the header save submits the shared form draft once.
    formHandle.set("/dataPermissions/CustomerProfile/rowPermission", "customerName != ''");
    await flushPromises();
    await Vue.nextTick();
    const customerRow = [...element.querySelectorAll<HTMLElement>('[data-section="data"] .policy-data-row')].find((row) =>
      row.textContent?.includes("客户档案"),
    );
    expect(customerRow?.textContent).toContain("有未保存的修改");
    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
      b.textContent?.includes("Save") || b.textContent?.includes("保存"),
    )!;
    saveBtn.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyForm.save")).toBe(true);
    });
    const saveCall = dispatchedCalls.find((c) => c.operationId === "policyForm.save")!;
    expect(saveCall.invocation).toMatchObject({
      call: {
        target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: "policy-data-sales" },
        input: {
          values: {
            dataPermissions: {
              SalesOrder: {
                rowPermission: "region = 'east'",
              },
              CustomerProfile: {
                rowPermission: "customerName != ''",
              },
            },
          },
        },
      },
    });
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it("writes every selected data class into the draft and opens the first drawer", async () => {
    const initial = structuredClone(makeInitialPolicies()[1]!);
    initial.dataPermissions = {
      SalesOrder: { fieldPermissions: { id: 0, orderNo: 0, amount: 0, "amount.sum": 0 }, rowPermission: "" },
      CustomerProfile: { fieldPermissions: { customerId: 0, customerName: 0, phone: 0 }, rowPermission: "" },
    };
    const { element, mounted } = await mountDetailPanel({ policy: initial });
    await vi.waitFor(() => expect(element.querySelector('[data-section="data"]')).not.toBeNull());
    [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) => button.textContent?.includes("添加类"))!.click();
    await vi.waitFor(() => expect(document.body.querySelector('[data-picker-option="SalesOrder"]')).not.toBeNull());
    expect(mounted.instance.state.values.value.addingDataClasses).toBe(true);
    document.body.querySelector<HTMLElement>('[data-picker-option="SalesOrder"]')!.click();
    document.body.querySelector<HTMLElement>('[data-picker-option="CustomerProfile"]')!.click();
    await flushPromises();
    document.body.querySelector<HTMLButtonElement>("[data-picker-confirm]")!.click();
    await vi.waitFor(() => expect(document.body.querySelector(".el-drawer")?.textContent).toContain("销售订单"));
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    expect(formHandle.dirty.value).toBe(true);
    const rows = element.querySelectorAll('[data-section="data"] .policy-data-row');
    expect([...rows].some((row) => row.textContent?.includes("销售订单"))).toBe(true);
    expect([...rows].some((row) => row.textContent?.includes("客户档案"))).toBe(true);
    expect(mounted.instance.state.values.value.pickedDataClasses).toEqual([]);
  });

  it("marks unconfigured added data classes, surfaces server refusal, allows inline removal, and syncs primary key visibility", async () => {
    const initial = structuredClone(makeInitialPolicies()[1]!);
    initial.dataPermissions = {};
    const { element, mounted, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      saveOutcome: (values) => {
        const data = (values.dataPermissions ?? {}) as Record<string, { fieldPermissions?: Record<string, number>; rowPermission?: string }>;
        const empty = Object.entries(data)
          .filter(([, entry]) => {
            const hasField = Object.values(entry.fieldPermissions ?? {}).some((v) => v !== 0);
            return !hasField && !(entry.rowPermission ?? "").trim();
          })
          .map(([name]) => (name === "CustomerProfile" ? "客户档案" : name));
        if (empty.length > 0) {
          const message = `以下类还没有配置任何字段权限：${empty.join("、")}。请先配置，或把它们移除。`;
          return {
            kind: "refusal",
            code: "POLICY_INVALID_INPUT",
            message,
            errors: [{ field: "/dataPermissions", code: "required", message }],
          };
        }
        return null;
      },
    });
    await vi.waitFor(() => expect(element.querySelector('[data-section="data"]')).not.toBeNull());

    // Add both SalesOrder and CustomerProfile
    [...element.querySelectorAll<HTMLButtonElement>('[data-section="data"] button')].find((button) => button.textContent?.includes("添加类"))!.click();
    await vi.waitFor(() => expect(document.body.querySelector('[data-picker-option="SalesOrder"]')).not.toBeNull());
    document.body.querySelector<HTMLElement>('[data-picker-option="SalesOrder"]')!.click();
    document.body.querySelector<HTMLElement>('[data-picker-option="CustomerProfile"]')!.click();
    await flushPromises();
    document.body.querySelector<HTMLButtonElement>("[data-picker-confirm]")!.click();
    await vi.waitFor(() => expect(document.body.querySelector(".el-drawer")?.textContent).toContain("销售订单"));

    // Both rows show unconfigured badge and inline Remove button
    const rowOf = (label: string) =>
      [...element.querySelectorAll<HTMLElement>('[data-section="data"] .policy-data-row')].find((row) =>
        row.textContent?.includes(label),
      );
    expect(rowOf("销售订单")?.querySelector("[data-unconfigured-class]")?.textContent?.trim()).toBe("待配置权限");
    expect(rowOf("客户档案")?.querySelector("[data-unconfigured-class]")?.textContent?.trim()).toBe("待配置权限");
    expect(rowOf("客户档案")?.querySelector('[data-remove-class="CustomerProfile"]')).not.toBeNull();

    // Configure one editable field on SalesOrder -> primary key id automatically syncs to visible (1)
    const formHandle = mounted.instance.forms.handle("policyForm")!;
    formHandle.set("/dataPermissions/SalesOrder/fieldPermissions", { id: 0, orderNo: 1, amount: 0, "amount.sum": 0 });
    await flushPromises();
    await Vue.nextTick();
    const salesMatrix = (formHandle.values.value.dataPermissions as Record<string, { fieldPermissions: Record<string, number> }>).SalesOrder.fieldPermissions;
    expect(salesMatrix.id).toBe(1);

    // Save with CustomerProfile still unconfigured -> server refusal message displayed in data section
    const saveBtn = () =>
      [...element.querySelectorAll<HTMLButtonElement>(".sdk-page-header button")].find((b) =>
        b.textContent?.includes("Save") || b.textContent?.includes("保存"),
      )!;
    saveBtn().click();
    await vi.waitFor(() => {
      expect(element.querySelector("[data-data-permissions-error]")?.textContent).toContain("客户档案");
    });

    // Remove CustomerProfile inline -> disappears from table, error clears, and saving succeeds with only SalesOrder
    element.querySelector<HTMLButtonElement>('[data-remove-class="CustomerProfile"]')!.click();
    await flushPromises();
    await Vue.nextTick();
    expect(rowOf("客户档案")).toBeUndefined();
    expect(element.querySelector("[data-data-permissions-error]")).toBeNull();

    saveBtn().click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.filter((c) => c.operationId === "policyForm.save")).toHaveLength(2);
    });
    const secondSave = dispatchedCalls.filter((c) => c.operationId === "policyForm.save")[1]!;
    const savedData = ((secondSave.invocation as { call?: { input?: { values?: { dataPermissions?: Record<string, unknown> } } } }).call?.input?.values?.dataPermissions ?? {});
    expect(Object.keys(savedData)).toEqual(["SalesOrder"]);
  });

  it("discards unsaved draft and navigates back to catalog immediately after deleting active policy", async () => {
    const initial = makeInitialPolicies()[1]!;
    const confirmLeaveUnsaved = vi.fn<[], Promise<boolean>>().mockResolvedValue(false);
    const { element, mounted, dispatchedCalls, navigateMock } = await mountDetailPanel({
      policy: initial,
      confirmLeaveUnsaved,
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-section="data"]')).not.toBeNull();
    });

    // Make form dirty before deleting
    mounted.instance.forms.handle("policyForm")!.set("/postName", "待删除的脏草稿");
    await flushPromises();
    await Vue.nextTick();

    // Open `···` overflow menu in page header to reach Edit basic info and Delete policy
    const moreBtn = element.querySelector<HTMLButtonElement>('[data-action="more-actions"]')!;
    expect(moreBtn).not.toBeNull();
    moreBtn.click();
    await flushPromises();

    let deleteBtn: HTMLButtonElement | undefined;
    await vi.waitFor(() => {
      deleteBtn = [...document.body.querySelectorAll<HTMLButtonElement>(".policy-detail-more-menu button")].find((b) =>
        b.textContent?.includes("删除权限策略"),
      );
      expect(deleteBtn).toBeDefined();
    });
    deleteBtn!.click();

    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "deletePolicy.delete")).toBe(true);
      expect(navigateMock).toHaveBeenCalledWith("/permissions/policies");
    });
    // Deletion discarded the form cleanly without triggering confirmLeaveUnsaved
    expect(confirmLeaveUnsaved).not.toHaveBeenCalled();
  });

  it("previews entry dependencies with distribution/workflow/role impact and writes selected grants with scopes", async () => {
    const initial: MockPolicy = {
      ...makeInitialPolicies()[1]!,
      postType: 3,
      entryIds: ["sales/orders"],
    };
    const { element, readOpCalls, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      entryOptions: [
        { value: "sales/orders", label: "订单工作台", groupPath: ["销售应用"] },
        { value: "sales/customers", label: "客户档案", groupPath: ["销售应用"] },
      ],
      previewResponse: () => ({
        policyId: initial.id,
        entries: [{ entryId: "sales/orders", appId: "sales", useId: "orders", label: "订单工作台", panelIds: ["p-order"], agentIds: [], entryEntitlement: false }],
        candidates: [
          { kind: "PANEL", kindLabel: "面板", id: "p-order", verb: "USE", verbLabel: "使用", label: "订单面板", grantable: true, alreadyGranted: false, defaultSelected: true },
          { kind: "PANEL", kindLabel: "面板", id: "builtin-header", verb: "USE", verbLabel: "使用", label: "内置头", grantable: false, alreadyGranted: false, defaultSelected: false, fixedByDistribution: true, distributionRule: "builtin_asset" },
          { kind: "ACTION", kindLabel: "动作", id: "wf-approve", verb: "EXECUTE", verbLabel: "执行", label: "流程审批", grantable: false, alreadyGranted: false, defaultSelected: false, workflowAuthorized: true, workflowSteps: [{ actionId: "wf-approve", workflowId: "wf-1", workflowName: "订单审批流", version: 2, stepNo: 1 }] },
          { kind: "ACTION", kindLabel: "动作", id: "act-close", verb: "EXECUTE", verbLabel: "执行", label: "关闭订单", grantable: true, alreadyGranted: false, defaultSelected: true, requiresScope: true, defaultScope: { kind: "all" }, existingScopes: [], targetClass: "SalesOrder", targetKeyField: "id" },
        ],
        existingGrants: [],
        targetPolicyRoleIds: ["role-sales", "role-lead"],
        targetPolicyRoles: [
          { id: "role-sales", name: "销售专员" },
          { id: "role-lead", name: "销售主管" },
        ],
        publishedActions: [],
        summary: { entryCount: 1, candidateCount: 4, grantableCount: 2, defaultSelectedCount: 2 },
      }),
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-action="open-entry-grant-preview"]')).not.toBeNull();
    });

    // The three underline tabs come from the owner's vocabulary, each showing its count.
    const tabs = [...element.querySelectorAll<HTMLButtonElement>('[data-grant-tab]')];
    expect(tabs.map((el) => el.getAttribute("data-grant-tab"))).toEqual(["entry", "product", "capability"]);
    expect(tabs.map((el) => el.textContent?.replace(/\s+/g, ""))).toEqual(["入口(1)", "产品层对象(1)", "能力层对象(0)"]);
    expect(element.querySelector('[data-grant-pane="entry"]')).not.toBeNull();
    expect(element.textContent).toContain("入口只能通过「加入口」带出后写入");
    expect(element.querySelector('[data-grant-pane="product"]')).toBeNull();

    element.querySelector<HTMLButtonElement>('[data-grant-tab="product"]')!.click();
    await flushPromises();
    await Vue.nextTick();
    const productPane = element.querySelector('[data-grant-pane="product"]')!;
    expect(productPane).not.toBeNull();
    // Localized kind label "智能体" and deleted object badge + readable explanation from owner
    expect(productPane.textContent).toContain("智能体");
    expect(productPane.textContent).not.toContain("Agent");
    expect(productPane.querySelector("[data-missing-badge]")?.textContent?.trim()).toBe("已不存在");
    expect(productPane.textContent).toContain("该智能体已不存在");

    element.querySelector<HTMLButtonElement>('[data-grant-tab="entry"]')!.click();
    await flushPromises();
    await Vue.nextTick();

    element.querySelector<HTMLButtonElement>('[data-action="open-entry-grant-preview"]')!.click();
    await vi.waitFor(() => {
      expect(readOpCalls.some((c) => c.operationId === "policyAccess.previewEntryGrant")).toBe(true);
      expect(document.body.querySelector('[data-preview-role-impact]')).not.toBeNull();
    });

    const dialog = document.body.querySelector('[data-dialog="entry-grant-preview"]')!;
    // Entry display name + technical ID secondary caption, role names (not IDs), localized kind & verb labels
    expect(dialog.textContent).toContain("订单工作台");
    expect(dialog.textContent).toContain("sales/orders");
    expect(dialog.textContent).toContain("销售专员, 销售主管");
    expect(dialog.textContent).not.toContain("role-sales");
    const firstCandidate = dialog.querySelector('[data-preview-candidate="PANEL:p-order:USE"]')!;
    expect(firstCandidate.textContent).toContain("面板");
    expect(firstCandidate.textContent).toContain("使用");
    expect(firstCandidate.textContent).not.toContain("PANEL");
    expect(firstCandidate.textContent).not.toContain("USE");
    expect(dialog.querySelector('[data-preview-candidate="PANEL:builtin-header:USE"] [data-tag="distribution-fixed"]')).not.toBeNull();
    expect(dialog.querySelector('[data-preview-candidate="PANEL:builtin-header:USE"] [data-preview-check]')).toBeNull();
    expect(dialog.querySelector('[data-preview-candidate="ACTION:wf-approve:EXECUTE"] [data-tag="workflow-authorized"]')).not.toBeNull();
    expect(dialog.querySelector('[data-preview-candidate="ACTION:wf-approve:EXECUTE"] [data-preview-check]')).toBeNull();

    document.body.querySelector<HTMLButtonElement>('[data-action="submit-entry-grant-preview"]')!.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyAccess.grantEntries")).toBe(true);
    });
    const grantCall = dispatchedCalls.find((c) => c.operationId === "policyAccess.grantEntries")!;
    expect(grantCall.invocation).toMatchObject({
      call: {
        target: { kind: "object", objectType: PERMISSION_POLICY, primaryKey: initial.id },
        input: {
          entryIds: ["sales/orders"],
          acceptedObjects: [
            { kind: "PANEL", id: "p-order", verb: "USE" },
            { kind: "ACTION", id: "act-close", verb: "EXECUTE", scope: { kind: "all" } },
          ],
        },
      },
    });
  });

  it("previews entry removal through the owner read and revokes the entry with checked objects", async () => {
    const initial: MockPolicy = { ...makeInitialPolicies()[1]!, postType: 3, entryIds: ["sales/orders"] };
    const { element, readOpCalls, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      entryOptions: [{ value: "sales/orders", label: "订单工作台", groupPath: ["销售应用"] }],
    });

    await vi.waitFor(() => {
      expect(element.querySelector(".policy-entry-row button")).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>(".policy-entry-row button")!.click();
    await vi.waitFor(() => {
      expect(readOpCalls.some((c) => c.operationId === "policyAccess.previewEntryRevoke")).toBe(true);
      expect(document.body.textContent).toContain("只有这个入口用到");
    });
    expect(readOpCalls.find((c) => c.operationId === "policyAccess.previewEntryRevoke")?.input).toEqual({ entryId: "sales/orders" });

    const confirm = [...document.body.querySelectorAll<HTMLButtonElement>(".el-dialog button")].find((button) =>
      button.textContent?.includes("移除入口"),
    )!;
    confirm.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyAccess.revokeEntries")).toBe(true);
    });
    expect(dispatchedCalls.find((c) => c.operationId === "policyAccess.revokeEntries")?.invocation).toMatchObject({
      call: { input: { entryIds: ["sales/orders"], acceptedObjects: [] } },
    });
  });

  it("loads pending grants, resolves confirm/ignore, and enforces read-only when canManage is false", async () => {
    const initial: MockPolicy = { ...makeInitialPolicies()[1]!, postType: 3, entryIds: ["sales/orders"] };
    let canManage = true;
    const { element, dispatchedCalls } = await mountDetailPanel({
      policy: initial,
      entryOptions: [{ value: "sales/orders", label: "订单工作台", groupPath: ["销售应用"] }],
      pendingResponse: () => ({
        policyId: initial.id,
        canManage,
        targetPolicyRoleIds: ["role-sales"],
        targetPolicyRoles: [{ id: "role-sales", name: "销售专员" }],
        items: [
          { id: 101, source: "panel", changeKey: "k1", actorId: "admin", entryId: "sales/orders", kind: "PANEL", kindLabel: "面板", targetId: "p-new", label: "新订单面板", verb: "USE", verbLabel: "使用", scope: null },
          { id: 102, source: "panel", changeKey: "k2", actorId: "admin", entryId: "sales/orders", kind: "PROJECTION", kindLabel: "投影", targetId: "proj-new", label: "新投影", verb: "USE", verbLabel: "使用", scope: null },
        ],
      }),
    });

    // The header carries the entry; its dialog carries the pending work.
    await vi.waitFor(() => {
      expect(element.querySelector('[data-action="open-pending-grants"]')?.textContent).toContain("2");
    });
    element.querySelector<HTMLButtonElement>('[data-action="open-pending-grants"]')!.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-dialog="pending-grants"] [data-pending-id="101"]')).not.toBeNull();
    });
    const dialog = document.body.querySelector('[data-dialog="pending-grants"]')!;
    expect(dialog.querySelector('[data-pending-roles]')?.textContent).toContain("销售专员");
    expect(dialog.querySelector('[data-pending-id="101"]')?.textContent).toContain("面板");
    expect(dialog.querySelector('[data-pending-id="101"]')?.textContent).toContain("使用");

    dialog.querySelector<HTMLButtonElement>('[data-pending-confirm="101"]')!.click();
    await vi.waitFor(() => {
      expect(dispatchedCalls.some((c) => c.operationId === "policyAccess.resolvePending")).toBe(true);
    });
    expect(dispatchedCalls.at(-1)!.invocation).toMatchObject({
      call: { input: { resolutions: [{ id: 101, confirm: true }] } },
    });

    canManage = false;
    dialog.querySelector<HTMLButtonElement>('[data-action="pending-refresh"]')!.click();
    await vi.waitFor(() => {
      expect(document.body.querySelector('[data-dialog="pending-grants"] [data-pending-readonly]')).not.toBeNull();
    });
    expect(document.body.querySelector<HTMLButtonElement>('[data-pending-ignore="102"]')?.disabled).toBe(true);
  });

  it("links checking access to the member page instead of carrying the card itself", async () => {
    const initial: MockPolicy = { ...makeInitialPolicies()[1]!, postType: 3, entryIds: ["sales/orders"] };
    const { element, readOpCalls } = await mountDetailPanel({
      policy: initial,
      entryOptions: [{ value: "sales/orders", label: "订单工作台", groupPath: ["销售应用"] }],
    });

    await vi.waitFor(() => {
      expect(element.querySelector('[data-action="inspect-access-link"]')).not.toBeNull();
    });
    const link = element.querySelector<HTMLAnchorElement>('[data-action="inspect-access-link"]')!;
    expect(link.getAttribute("href")).toBe(`#/permissions/members?inspectPolicy=${initial.id}`);
    expect(readOpCalls.every((c) => c.operationId !== "policyAccess.inspectAccess")).toBe(true);
    expect(element.querySelector('[data-section="inspect-access"]')).toBeNull();
  });

  it("delegates header back to host navigateBack with catalogPath", async () => {
    const initial = makeInitialPolicies()[1]!;
    const { element, navigateMock, navigateBackMock } = await mountDetailPanel({ policy: initial });

    await vi.waitFor(() => {
      expect(element.querySelector<HTMLButtonElement>(".sdk-page-header-back")).not.toBeNull();
    });
    element.querySelector<HTMLButtonElement>(".sdk-page-header-back")!.click();

    expect(navigateBackMock).toHaveBeenCalledWith("/permissions/policies", navigateMock);
    expect(navigateMock).not.toHaveBeenCalled();
  });
});
