import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as panelCheck from "@ontomato/contracts/panel-check";
import {
  GRANT_MEMBER_ACCESS,
  INSPECT_MEMBER_ACCESS,
  PERMISSION_POLICY,
  platformObjectTypes,
  READ_MEMBER_ACCESS_CONTEXT,
  ROLE,
  USER,
} from "@ontomato/contracts/platform-object-types";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { panelModuleFor, type DirectPanelMount } from "@ontomato/apps-sdk/direct";
import { codedPanelTarget } from "@ontomato/panel-runtime";
import { components as sdkComponents } from "../../../../../../packages/apps-sdk/src/catalogue";
import { runPanelModule, useTemplateCompiler } from "@ontomato/panel-runtime";
import memberDetailPanelSource from "../../../../../../packages/builtin-panels/governance/governance-member-detail/panel.json";
import memberDetailPanelHtml from "../../../../../../packages/builtin-panels/governance/governance-member-detail/panel.html?raw";
import memberDetailPanelModule from "../../../../../../packages/builtin-panels/governance/governance-member-detail/panel.mjs?raw";

const STAMP = "2026-11-27T00:00:00.000Z";

function buildExpandedPanel(panelSource: { manifest: { state: Record<string, unknown>; members: Record<string, Record<string, unknown>> } }) {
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
          effect: op === READ_MEMBER_ACCESS_CONTEXT || op === INSPECT_MEMBER_ACCESS ? ("read" as const) : ("write" as const),
          batch: false,
          target: op.endsWith(".save")
            ? { source: "draft" as const, objectType: id }
            : { source: "input" as const, input: "member", objectType: id },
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
      // The built catalogue declares OperationButton's `operation` config, from which expansion names the local operation.
      components: sdkComponents.map((component) => component.componentId === "OperationButton"
        ? { ...component, config: [{ name: "operation", type: "string", required: true, description: "Operation local name" }] }
        : component) as never,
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
  document.body.innerHTML = "";
});

afterEach(() => {
  while (cleanups.length > 0) cleanups.pop()?.();
  document.body.innerHTML = "";
});

async function mountMemberDetailPanel(options?: {
  /** Answers the member's removal the way the platform host does: what the owner reports changed reaches the page first. */
  removeOutcome?: (intentId: string) => Record<string, unknown>;
}) {
  const { manifest, projections } = buildExpandedPanel(memberDetailPanelSource as never);
  const navigateMock = vi.fn().mockResolvedValue(undefined);
  const notifyMock = vi.fn();
  const effectiveAccessCalls: Array<string | undefined> = [];
  let accessContextReady = false;
  let resolveAccessOps!: (value: unknown) => void;
  const accessOpsGate = new Promise((resolve) => {
    resolveAccessOps = resolve;
  });
  const readOpCalls: string[] = [];

  const rowsByCategory: Record<string, Array<Record<string, unknown>>> = {
    entry: [
      {
        primaryKey: "entry:app/home",
        label: "Home /home",
        fields: {
          category: "入口",
          object: "Home /home",
          permission: "进入",
          scope: "销售应用",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: "r-analyst", label: "业务分析师" },
            { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-obj", label: "→ Sales Entries" },
          ],
        },
      },
    ],
    systemInterface: [
      {
        primaryKey: "systemInterface:settings.models.read",
        label: "查看模型库配置",
        fields: {
          category: "接口",
          object: "查看模型库配置",
          permission: "查看",
          scope: "系统设置",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: "r-analyst", label: "业务分析师" },
            { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-mgmt", label: "→ Settings Read" },
          ],
        },
      },
    ],
    object: [
      {
        primaryKey: "object:PANEL:builtin-home",
        label: "面板 · 首页",
        fields: {
          category: "对象",
          object: "面板 · 首页",
          permission: "使用",
          scope: "",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: "r-analyst", label: "业务分析师" },
            { kind: "reference", className: PERMISSION_POLICY, primaryKey: "p-obj", label: "→ Sales Entries" },
          ],
        },
      },
    ],
    businessData: [],
    workflowStep: [
      {
        primaryKey: "workflowStep:wf-1:1:r-analyst",
        label: "报销审批",
        fields: {
          category: "流程步骤",
          object: "报销审批",
          permission: "1. 财务审核",
          scope: "全部数据",
          sources: [
            { kind: "reference", className: ROLE, primaryKey: "r-analyst", label: "业务分析师" },
          ],
        },
      },
    ],
  };

  const { element, template } = codedPanelTarget(memberDetailPanelHtml);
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
      pageKey: "permissions-member-detail",
      url: () => "/permissions/members/detail?selected=u-alice&tab=permissions",
      label: () => "成员详情",
      initial: {
        selected: { className: USER, primaryKey: "u-alice" },
        tab: "permissions",
        catalogPath: "/permissions/members",
        policiesPath: "/permissions/policies",
        policyDetailPath: "/permissions/policies/detail",
        roleDetailPath: "/permissions/roles/detail",
        organizationPath: "/permissions/organization",
      },
      state: () => {},
      context: () => {},
      operations: () => {},
      dirty: () => {},
      failed: (reason: unknown) => {
        throw reason instanceof Error ? reason : new Error(String(reason));
      },
      notify: notifyMock,
      confirmLeaveUnsaved: vi.fn().mockResolvedValue(true),
      overlayRoot: element,
    } as never,
    use: { applicationId: "permissions", useId: "permissions-member-detail" },
    messages: memberDetailPanelSource.content.messages,
    locale: Vue.ref("zh-CN"),
    defaultLocale: "zh-CN",
    translate: (key, params) => workbenchI18n().global.t(key, params ?? {}),
    navigate: navigateMock,
    expandPageComposer: () => {},
    confirmOperation: async (
      preparation: { intentId: string; operationId: string },
      hooks?: { onDispatched?: (response: never) => void },
    ) => {
      if (preparation.operationId !== "removeBtn.remove" || !options?.removeOutcome) return { decision: "cancel" as const };
      const outcome = options.removeOutcome(preparation.intentId);
      const response = { kind: "dispatched" as const, intentId: preparation.intentId, outcome };
      hooks?.onDispatched?.(response as never);
      if (outcome.affected) mounted?.refresh(null, outcome.affected as never);
      return { decision: "confirm" as const, response } as never;
    },
    readProjection: async (id) => projections.get(id) as never,
    nested: async () => {
      throw new Error("No nested panels");
    },
    requests: {
      async request(path: string, init?: { method?: string; body?: string }) {
        if (path === "/panel-operations/intents" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as { operationId: string };
          return new Response(JSON.stringify({
            intentId: "00000000-0000-4000-8000-000000000001",
            operationId: payload.operationId,
            label: payload.operationId,
            confirmation: { kind: "none" },
          }), { status: 200, headers: { "Content-Type": "application/json" } });
        }
        if (path === "/panel-operations/read" && init?.method === "POST") {
          const payload = JSON.parse(init.body ?? "{}") as { operationId: string };
          readOpCalls.push(payload.operationId);
          expect(accessContextReady).toBe(true);
          if (payload.operationId === "accessInspect.inspectAccess") {
            return new Response(
              JSON.stringify({
                kind: "json",
                value: {
                  subjectId: "u-alice",
                  entryId: "app/home",
                  targetPolicyId: null,
                  targetPolicyRoleIds: [],
                  subjectRoleIds: [],
                  entry: {
                    kind: "ENTRY", id: "app/home", verb: "ENTER", label: "Home (/home)", allowed: false,
                    code: "ENTRY_FORBIDDEN", reason: "You are not allowed to enter this application entry.",
                    sources: [{ type: "distribution", rule: "entry_entitlement" }],
                  },
                  items: [{
                    kind: "PROJECTION", id: "order-list", verb: "USE", label: "订单列表", allowed: false,
                    code: "OBJECT_FORBIDDEN", reason: "You do not have the required permission for this object.",
                    sources: [{ type: "distribution", rule: "object_entitlement" }],
                  }],
                  missingGrantableItems: [],
                },
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            );
          }
          return new Response(
            JSON.stringify({
              kind: "json",
              value: {
                entries: [{ entryId: "app/home", label: "Home (/home)" }],
                scopes: [
                  { id: "all", label: "全部数据" },
                  { id: "initiated_by_self", label: "本人发起" },
                  { id: "assigned_to_self", label: "分配给本人" },
                  { id: "self_organization", label: "所在组织" },
                  { id: "self_subtree", label: "所在组织及下级" },
                  { id: "self_descendants", label: "仅下级组织" },
                ],
                fillPolicies: [],
                canManage: false,
                preselectedPolicyId: null,
              },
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
        if (slot === "accessInspect") {
          await accessOpsGate;
          return {
            status: "ready",
            value: {
              accessContext: { handlerRef: READ_MEMBER_ACCESS_CONTEXT, label: "读取成员访问选项", kind: "action", effect: "read", batch: false, target: { source: "input", input: "member" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" } },
              inspectAccess: { handlerRef: INSPECT_MEMBER_ACCESS, label: "检查成员访问", kind: "action", effect: "read", batch: false, target: { source: "input", input: "member" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" } },
              grantAccess: { handlerRef: GRANT_MEMBER_ACCESS, label: "补齐缺失权限", kind: "action", effect: "write", batch: false, target: { source: "none" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" } },
            } as never,
          };
        }
        if (slot === "removeBtn") {
          return {
            status: "ready",
            value: {
              remove: { handlerRef: "users.remove", label: "移除成员", kind: "action", effect: "write", batch: false, target: { source: "input", input: "member" }, inputSchema: { type: "object", properties: {} }, resultSchema: { type: "object" } },
            } as never,
          };
        }
        return { status: "ready", value: {} as never };
      }

      if (slot === "headerTitle") {
        return {
          status: "ready",
          value: {
            primaryKey: "u-alice",
            className: USER,
            label: "Alice",
            subtitle: "alice",
            fields: { userName: "Alice", loginCode: "alice", apiKeyStatus: "未签发" },
          } as never,
        };
      }
      if (slot === "editForm") {
        return { status: "ready", value: { fields: [], values: {} } as never };
      }
      if (slot === "grantSources") {
        return {
          status: "ready",
          value: [
            {
              primaryKey: "position:pos-lead",
              label: "岗位「公司 / 华东组 / 组长」",
              subtitle: "公司 / 华东组",
              fields: {
                source: "岗位「公司 / 华东组 / 组长」",
                organization: { kind: "reference", className: "platform:OrgUnit", primaryKey: "org-east", label: "公司 / 华东组" },
                roles: [{ kind: "reference", className: ROLE, primaryKey: "r-lead", label: "组长角色" }],
                shares: ["华东组直属成员（3 人）"],
              },
            },
          ] as never,
        };
      }
      if (slot === "effectiveSummary" || slot === "effectiveSourceBanner") {
        return {
          status: "ready",
          value: {
            primaryKey: "u-alice",
            className: USER,
            label: "Alice",
            fields: {
              directRoles: [{ kind: "reference", className: ROLE, primaryKey: "r-member", label: "普通用户" }],
              effectiveRoles: [{ kind: "reference", className: ROLE, primaryKey: "r-member", label: "普通用户" }],
              sourceExplanation: "成员权限来自所属角色与组织共享。",
            },
            fieldLabels: {
              directRoles: "直属角色",
              effectiveRoles: "最终生效角色",
            },
          } as never,
        };
      }
      if (slot === "effectiveAccessCounts") {
        return {
          status: "ready",
          value: {
            primaryKey: "u-alice",
            className: USER,
            label: "Alice",
            fields: { totalCount: 4 },
            outputs: {
              entryCount: 1,
              systemInterfaceCount: 1,
              objectCount: 1,
              businessDataCount: 0,
              workflowStepCount: 1,
              totalCount: 4,
            },
          } as never,
        };
      }
      if (slot === "effectiveAccessList") {
        const inputs = (request.inputs ?? {}) as { accessCategory?: string; category?: string };
        const runtime = (request.runtimeParams ?? {}) as { category?: string };
        const category = runtime.category ?? inputs.category ?? inputs.accessCategory ?? "entry";
        effectiveAccessCalls.push(category);
        return { status: "ready", value: (rowsByCategory[category] ?? []) as never };
      }
      if (slot === "effectiveOrgShares") {
        return { status: "ready", value: [] as never };
      }
      return { status: "empty" };
    },
  });

  await runPanelModule(memberDetailPanelModule, {
    vue: Vue,
    "@ontomato/sdk/panel": panelSdk,
  });
  await flushPromises();

  cleanups.push(() => {
    mounted?.dispose();
  });

  return {
    element,
    mounted: mounted!,
    effectiveAccessCalls,
    readOpCalls,
    navigateMock,
    releaseAccessOps() {
      accessContextReady = true;
      resolveAccessOps(undefined);
    },
  };
}

describe("governance-member-detail built-in panel component", () => {
  it("renders ObjectList effective permissions with category dropdown counts, navigates on role/policy refs, and waits for accessContext descriptor", async () => {
    const { element, mounted, effectiveAccessCalls, readOpCalls, navigateMock, releaseAccessOps } =
      await mountMemberDetailPanel();

    await vi.waitFor(() => {
      expect(element.textContent).toContain("Alice");
      expect(element.textContent).toContain("共 4 项");
      expect(element.textContent).toContain("Home /home");
      expect(element.textContent).toContain("销售应用");
      expect(element.textContent).toContain("→ Sales Entries");
    }, { timeout: 10_000 });

    // Access check must NOT have invoked accessContext while its descriptor was still loading.
    expect(readOpCalls).toEqual([]);
    releaseAccessOps();
    await vi.waitFor(() => {
      expect(readOpCalls).toEqual(["accessInspect.accessContext"]);
    }, { timeout: 5_000 });

    // Default category is "entry" with count shown in the dropdown.
    expect(mounted.instance.state.values.value.accessCategory).toBe("entry");
    expect(element.querySelector('[data-test="access-category-select"]')?.textContent).toContain("入口（1）");
    expect(effectiveAccessCalls).toContain("entry");

    // Clicking role and policy references navigates to their detail pages.
    const roleLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "业务分析师",
    )!;
    roleLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/roles/detail?selected=r-analyst");

    const policyLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "→ Sales Entries",
    )!;
    policyLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/policies/detail?selected=p-obj");

    // Switching category re-reads effectiveAccess for per-operation interfaces and uniform objects.
    mounted.instance.state.set("accessCategory", "systemInterface");
    await vi.waitFor(() => {
      expect(element.textContent).toContain("查看模型库配置");
      expect(element.textContent).toContain("系统设置");
      expect(element.textContent).toContain("→ Settings Read");
    }, { timeout: 5_000 });
    expect(effectiveAccessCalls).toContain("systemInterface");

    mounted.instance.state.set("accessCategory", "object");
    await vi.waitFor(() => {
      expect(element.textContent).toContain("面板 · 首页");
      expect(element.textContent).toContain("→ Sales Entries");
      expect(element.textContent).not.toContain("平台内置");
    }, { timeout: 5_000 });
    expect(effectiveAccessCalls).toContain("object");

    mounted.instance.state.set("accessCategory", "workflowStep");
    await vi.waitFor(() => {
      expect(element.textContent).toContain("报销审批");
      expect(element.textContent).toContain("1. 财务审核");
    }, { timeout: 5_000 });
    expect(effectiveAccessCalls).toContain("workflowStep");

    // Roles & organization tab: clicking role links in effectiveSummary navigates to roleDetailPath.
    mounted.instance.state.set("tab", "roles");
    await vi.waitFor(() => {
      expect([...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].some(
        (btn) => btn.textContent?.trim() === "普通用户",
      )).toBe(true);
    }, { timeout: 5_000 });
    const summaryRoleLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "普通用户",
    )!;
    summaryRoleLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/roles/detail?selected=r-member");

    // Grants from organizations and positions: each names whose data it shares and opens the giving organization.
    await vi.waitFor(() => {
      expect(element.textContent).toContain("来自组织和岗位的授权");
      expect(element.textContent).toContain("岗位「公司 / 华东组 / 组长」");
      expect(element.textContent).toContain("华东组直属成员（3 人）");
    }, { timeout: 5_000 });
    const organizationLink = [...element.querySelectorAll<HTMLButtonElement>(".sdk-object-ref-link")].find(
      (btn) => btn.textContent?.trim() === "公司 / 华东组",
    )!;
    organizationLink.click();
    await flushPromises();
    expect(navigateMock).toHaveBeenCalledWith("/permissions/organization?selectedOrg=org-east&tab=grants");
  }, 20_000);

  it("localizes distribution rules and decision reasons in the access inspection result", async () => {
    const { element, readOpCalls, releaseAccessOps } = await mountMemberDetailPanel();
    releaseAccessOps();

    await vi.waitFor(() => {
      expect(readOpCalls).toContain("accessInspect.accessContext");
    }, { timeout: 10_000 });
    await flushPromises();
    element.querySelector<HTMLButtonElement>('[data-action="run-access-inspect"]')!.click();

    await vi.waitFor(() => {
      expect(readOpCalls).toContain("accessInspect.inspectAccess");
      expect(element.textContent).toContain("你不能进入这个应用入口。");
      expect(element.textContent).toContain("你没有使用此对象所需的权限。");
      expect(element.textContent).toContain("入口随发行开放");
      expect(element.textContent).toContain("对象使用随发行授予");
    }, { timeout: 10_000 });
    expect(element.textContent).not.toContain("object_entitlement");
    expect(element.textContent).not.toContain("You do not have the required permission for this object.");
    expect(element.textContent).not.toContain("You are not allowed to enter this application entry.");
  }, 20_000);

  it("returns to the member catalog once its own removal removes the member, and stays when another member is removed", async () => {
    const removal = (removedId: string) => () => {
      const removed = { objectType: USER, primaryKey: removedId };
      return { kind: "success", message: "已移除成员", data: { removed: true }, affected: { objects: [removed], objectTypes: [USER], removed: [removed] } };
    };
    for (const [removedId, expected] of [["u-other", false], ["u-alice", true]] as const) {
      const { element, mounted, navigateMock, releaseAccessOps } = await mountMemberDetailPanel({ removeOutcome: removal(removedId) });
      try {
        releaseAccessOps();
        let more: HTMLButtonElement | undefined;
        await vi.waitFor(() => {
          more = element.querySelector<HTMLButtonElement>(".member-detail-actions button") ?? undefined;
          expect(more).toBeDefined();
        }, { timeout: 15_000 });
        more!.click();
        let remove: HTMLButtonElement | undefined;
        await vi.waitFor(() => {
          remove = [...document.querySelectorAll<HTMLButtonElement>(".member-detail-more-menu button")]
            .find((button) => button.textContent?.includes("移除成员") && !button.disabled);
          expect(remove).toBeDefined();
        });
        remove!.click();
        await flushPromises();
        await Vue.nextTick();
        if (expected) {
          await vi.waitFor(() => expect(navigateMock).toHaveBeenCalledWith("/permissions/members"));
          expect(mounted.instance.state.values.value.selected).toBeNull();
        } else {
          expect(navigateMock).not.toHaveBeenCalled();
          expect(mounted.instance.state.values.value.selected).toEqual({ className: USER, primaryKey: "u-alice" });
        }
      } finally {
        mounted.dispose();
        document.body.innerHTML = "";
      }
    }
  }, 40_000);
});
