import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import * as panelCheck from "@ontomato/contracts/panel-check";
import {
  SANDBOX_EGRESS_POLICY,
  SANDBOX_EGRESS_RECORD,
  SAVE_SANDBOX_EGRESS_POLICY,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import {
  DEFAULT_DEPLOYMENT_EGRESS_POLICY,
  DEFAULT_DOMAIN_EGRESS_POLICY,
  type EgressPolicySnapshot,
  type EgressRecord,
} from "@ontomato/contracts/sandbox-egress";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { HttpError } from "../../../utils/errors";
import { validateBuiltinProductReferences } from "../../product-panels/references";
import { validateProjectionComponent } from "../../product-panels/component-catalogue";
import { registeredPanelOperation, type PanelOperationHost } from "../../product-panels/server-operations";
import type { RegisteredDataReadContext } from "../../product-panels/registered-data-read";
import { platformTypeEntries } from "../../product-panels/type-table";
import { sandboxEgressDataReadRegistrations } from "../sandbox-egress-panel";

vi.mock("../../assistant/skills", () => ({}));

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  readPrincipalDirectory: vi.fn(),
  egressPolicy: vi.fn(),
  saveEgressPolicy: vi.fn(),
  egressRecords: vi.fn(),
  egressRecord: vi.fn(),
}));

vi.mock("../../../identity/management", () => ({
  assertManagement: (...args: unknown[]) => mocks.assertManagement(...args),
}));

vi.mock("../../identity/principal-directory", () => ({
  readPrincipalDirectory: (...args: unknown[]) => mocks.readPrincipalDirectory(...args),
}));

vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class MockRuntimeClient {
    egressPolicy = mocks.egressPolicy;
    saveEgressPolicy = mocks.saveEgressPolicy;
    egressRecords = mocks.egressRecords;
    egressRecord = mocks.egressRecord;
  },
}));

const EIGHT_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"] as const;

const owner = { domainId: "domain-1", userId: "admin-1" };
const credentials = { type: "anonymous" as const, locale: "en" };

function makeHost(): PanelOperationHost {
  return {
    initiator: { owner, credentials },
    executor: { owner, credentials },
    locale: "en",
    requestWorkbench: vi.fn(),
    request: vi.fn(),
  };
}

function findRead(typeId: string, method: string) {
  const reg = sandboxEgressDataReadRegistrations.find(
    (entry) => entry.typeId === typeId && entry.method === method,
  );
  if (!reg) throw new Error(`Missing registration ${typeId}.${method}`);
  return reg;
}

const sampleSnapshot: EgressPolicySnapshot = {
  deployment: {
    ...DEFAULT_DEPLOYMENT_EGRESS_POLICY,
    rules: [
      { domain: "api.example.com", methods: ["GET"], action: "allow", note: "Public docs" },
    ],
  },
  domain: {
    ...DEFAULT_DOMAIN_EGRESS_POLICY,
    defaultAction: null,
    rules: [
      { domain: "example.org", methods: ["GET", "POST"], action: "allow", note: "Partner API" },
    ],
  },
};

const sampleRecord: EgressRecord = {
  id: "11111111-1111-4111-8111-111111111111",
  domainId: "domain-1",
  createdAt: "2026-12-15T10:00:00.000Z",
  sourceKind: "agent_session",
  hostId: "runtime-1",
  sessionId: "22222222-2222-4222-8222-222222222222",
  runId: "33333333-3333-4333-8333-333333333333",
  actorUserId: "user-a",
  callerKind: "agent",
  callerId: "agent-1",
  callerName: "Ops Agent",
  method: "POST",
  scheme: "https",
  host: "api.example.org",
  port: 443,
  path: "/v1/issues",
  decision: "allow",
  decisionSource: "user_approved_once",
  matchedRule: null,
  approverUserId: "user-b",
  statusCode: 201,
  durationMs: 142,
  errorCode: null,
};

beforeEach(() => {
  mocks.assertManagement.mockReset().mockResolvedValue(undefined);
  mocks.readPrincipalDirectory.mockReset().mockResolvedValue({
    options: [
      { kind: "member", id: "user-a", name: "Alice" },
      { kind: "member", id: "user-b", name: "Bob" },
    ],
  });
  mocks.egressPolicy.mockReset().mockResolvedValue(sampleSnapshot);
  mocks.saveEgressPolicy.mockReset().mockResolvedValue(sampleSnapshot);
  mocks.egressRecords.mockReset().mockResolvedValue({
    items: [sampleRecord],
    total: 1,
    page: 1,
    pageSize: 20,
    retentionDays: 30,
  });
  mocks.egressRecord.mockReset().mockResolvedValue(sampleRecord);
});

describe("built-in sandbox egress panel validation", () => {
  it("passes checkBuiltinPanelSource, projection expansion, reference checks, settings.json entry, and 8-locale parity", async () => {
    const repoRoot = resolve(__dirname, "../../../../../..");
    const { checkBuiltinPanelSource } = await import(
      resolve(repoRoot, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs")
    );
    const { components } = await import(resolve(repoRoot, "packages/apps-sdk/src/catalogue.ts"));

    const typeMap = platformTypeEntries();
    expect(typeMap.has(SANDBOX_EGRESS_POLICY)).toBe(true);
    expect(typeMap.has(SANDBOX_EGRESS_RECORD)).toBe(true);

    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations
        .filter((operation) => operation.effect === "read" && operation.target.source === "draft")
        .map((operation) => operation.id),
    );
    const typeTable = {
      objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(typeMap)),
    };
    const catalogueMap = new Map(
      components.map((component: { module: string; componentId: string }) => {
        const pkg = component.module.split("/", component.module.startsWith("@") ? 2 : 1).join("/");
        return [`${pkg}:${component.componentId}`, component];
      }),
    );
    const readCatalogue = async () => ({ version: "1.1.2", digest: "test", components: catalogueMap });

    const dir = builtinPanelDir("sandbox-egress");
    await checkBuiltinPanelSource(dir, { ...panelCheck, draftReadOperationIds });
    const mod = readFileSync(resolve(dir, "panel.mjs"), "utf8");
    const html = readFileSync(resolve(dir, "panel.html"), "utf8");
    expect(mod).not.toContain("usePanelData");
    expect(html).not.toMatch(/<el-|--el-|\.el-/);

    const reg = JSON.parse(readFileSync(resolve(dir, "registration.json"), "utf8"));
    const desc = JSON.parse(readFileSync(resolve(dir, "panel.json"), "utf8"));

    const messages = desc.content?.messages ?? {};
    const enKeys = Object.keys(messages.en ?? {}).sort();
    expect(enKeys.length).toBeGreaterThan(0);
    for (const locale of EIGHT_LOCALES) {
      expect(messages[locale], `missing locale ${locale}`).toBeDefined();
      expect(Object.keys(messages[locale]).sort(), `locale ${locale} key mismatch`).toEqual(enKeys);
      for (const key of enKeys) {
        expect(messages[locale][key].trim().length, `${locale}.${key} empty`).toBeGreaterThan(0);
      }
    }

    const panels = new Map();
    const projections = new Map();
    const { state, members, ...decl } = desc.manifest;
    const placements = Object.fromEntries(
      Object.entries(members).map(([member, def]) => {
        if (!("component" in (def as Record<string, unknown>))) return [member, def];
        const typed = def as { id: string; name?: string; description?: string };
        const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
          state,
          components: [...catalogueMap.values()] as never,
          typeTable,
        });
        projections.set(
          typed.id,
          panelCheck.builtinProductProjectionInputSchema.parse({
            ...projection,
            visibility: "platform",
            name: typed.name ?? member,
            description: typed.description ?? member,
          }),
        );
        return [member, { ...placement, target: { projectionId: typed.id } }];
      }),
    );
    const { id, input } = reg.panels[0];
    panels.set(
      id,
      panelCheck.builtinProductPanelInputSchema.parse({
        ...input,
        visibility: "platform",
        manifest: { ...decl, state, members: placements },
        content: { ...desc.content, html, module: mod },
      }),
    );

    for (const [projId, proj] of projections) {
      await validateProjectionComponent(projId, proj, readCatalogue as never);
    }
    await validateBuiltinProductReferences(panels, projections, readCatalogue as never);

    const settings = JSON.parse(
      readFileSync(
        resolve(repoRoot, "packages/data-engine-core/src/main/resources/applications/settings.json"),
        "utf8",
      ),
    );
    const use = settings.declaration.panelUses.find((entry: { id: string }) => entry.id === "sandbox-egress");
    expect(use).toBeDefined();
    expect(use.groupKey).toBe("connections");
    expect(use.panelId).toBe("builtin-product-sandbox-egress");
    expect(use.path).toBe("/settings/network/egress");
  });
});

function makeReadContext(
  typeId: string,
  method: string,
  options: { primaryKey?: string; params?: Record<string, unknown> } = {},
): RegisteredDataReadContext {
  return {
    owner,
    credentials,
    selection: {
      kind: "platform",
      typeId,
      method,
      ...(options.primaryKey !== undefined ? { primaryKey: options.primaryKey } : {}),
    },
    params: options.params ?? {},
    inputs: {},
    projection: {} as RegisteredDataReadContext["projection"],
    cache: { read: vi.fn() },
  };
}

describe("sandbox egress reads and save operation", () => {
  it("reads deployment summary, deployment rules, and form state (including readOnly when disabled)", async () => {
    const readApproval = [{ status: "ready" as const, payload: workbenchManagement.settingsEgressRead.id }];

    const summaryCtx = makeReadContext(SANDBOX_EGRESS_POLICY, "record", { primaryKey: "domain" });
    const summaryPlan = await findRead(SANDBOX_EGRESS_POLICY, "record").plan(summaryCtx);
    const summary = (await summaryPlan.present(readApproval, summaryCtx)) as { outputs: Record<string, unknown> };
    expect(summary.outputs).toEqual({
      enabled: true,
      locked: false,
      defaultAction: "ask",
      allowPrivateNetworks: false,
      retentionDays: 30,
      deploymentRuleCount: 1,
    });

    const rulesCtx = makeReadContext(SANDBOX_EGRESS_POLICY, "deploymentRules", { primaryKey: "domain" });
    const rulesPlan = await findRead(SANDBOX_EGRESS_POLICY, "deploymentRules").plan(rulesCtx);
    const depRules = (await rulesPlan.present(readApproval, rulesCtx)) as Array<{ label: string }>;
    expect(depRules).toHaveLength(1);
    expect(depRules[0]!.label).toBe("api.example.com");

    mocks.egressPolicy.mockResolvedValueOnce({
      ...sampleSnapshot,
      deployment: { ...sampleSnapshot.deployment, enabled: false },
    });
    const formCtx = makeReadContext(SANDBOX_EGRESS_POLICY, "form", {
      primaryKey: "domain",
      params: { values: { defaultAction: "ask", rules: [{ domain: "*", action: "allow", methods: [], note: "" }] } },
    });
    const formPlan = await findRead(SANDBOX_EGRESS_POLICY, "form").plan(formCtx);
    const form = (await formPlan.present(readApproval, formCtx)) as {
      fields: Array<{ readOnly?: boolean }>;
      errors: Array<{ field: string; code: string }>;
    };
    expect(form.fields.every((field) => field.readOnly === true)).toBe(true);
    expect(form.errors).toContainEqual(
      expect.objectContaining({ field: "/rules/0/domain", code: "invalid_format" }),
    );
  });

  it("authorizes before reading runtime records, strips 'all' filters, resolves member names, and validates detail UUID", async () => {
    const queryCtx = makeReadContext(SANDBOX_EGRESS_RECORD, "query", {
      params: {
        decision: "all",
        sourceKind: "agent_session",
        method: "all",
        keyword: "example.org",
        page: { number: 1, size: 20 },
      },
    });
    const queryPlan = await findRead(SANDBOX_EGRESS_RECORD, "query").plan(queryCtx);
    // Must NOT touch agent-runtime during plan() before Java authorizes the read.
    expect(mocks.egressRecords).not.toHaveBeenCalled();
    expect(queryPlan.reads).toHaveLength(1);

    // Unauthorized Java approval fails before touching runtime.
    await expect(
      queryPlan.present([{ status: "forbidden", error: "No permission" }], queryCtx),
    ).rejects.toThrow();
    expect(mocks.egressRecords).not.toHaveBeenCalled();

    const queryResult = (await queryPlan.present([
      { status: "ready", payload: workbenchManagement.settingsEgressRead.id },
    ], queryCtx)) as { total: number; rows: Array<{ fields: Record<string, unknown> }> };
    expect(mocks.egressRecords).toHaveBeenCalledWith({
      decision: undefined,
      sourceKind: "agent_session",
      method: undefined,
      host: "example.org",
      page: 1,
      pageSize: 20,
    });
    expect(mocks.readPrincipalDirectory).toHaveBeenCalledWith(credentials, {
      kind: "member",
      ids: ["user-a", "user-b"],
    });
    expect(queryResult.total).toBe(1);
    expect(queryResult.rows[0]!.fields.actor).toBe("Alice");
    expect(queryResult.rows[0]!.fields.approver).toBe("Bob");

    await expect(
      Promise.resolve().then(() =>
        findRead(SANDBOX_EGRESS_RECORD, "record").plan(
          makeReadContext(SANDBOX_EGRESS_RECORD, "record", { primaryKey: "not-a-uuid" }),
        ),
      ),
    ).rejects.toThrow(HttpError);
  });

  it("enforces settings.egress.change permission, rejects wildcards/invalid actions/methods, and saves normalized policy", async () => {
    const handler = registeredPanelOperation(SAVE_SANDBOX_EGRESS_POLICY)?.handler;
    if (handler?.kind !== "form.save") throw new Error("Missing save handler");

    const target = { kind: "object" as const, objectType: SANDBOX_EGRESS_POLICY, primaryKey: "domain" };

    mocks.assertManagement.mockRejectedValueOnce(new HttpError(403, "Forbidden", "PERMISSION_DENIED"));
    await expect(
      handler.execute(makeHost(), target, { values: { defaultAction: "deny", rules: [] } }, "intent-1"),
    ).rejects.toMatchObject({ status: 403, code: "PERMISSION_DENIED" });

    const refusal = await handler.execute(makeHost(), target, {
      values: {
        defaultAction: "inherit",
        rules: [
          { domain: "*.example.com", methods: [], action: "allow", note: "" },
          { domain: "api.example.com", methods: "GET", action: "bogus", note: "" },
        ],
      },
    }, "intent-2");
    expect(refusal).toMatchObject({
      kind: "refusal",
      code: "INVALID_EGRESS_POLICY",
      errors: expect.arrayContaining([
        expect.objectContaining({ field: "/rules/0/domain", code: "invalid_format" }),
        expect.objectContaining({ field: "/rules/1/action", code: "invalid_option" }),
        expect.objectContaining({ field: "/rules/1/methods", code: "invalid_array" }),
      ]),
    });
    expect(mocks.saveEgressPolicy).not.toHaveBeenCalled();

    const success = await handler.execute(makeHost(), target, {
      values: {
        defaultAction: "inherit",
        rules: [{ domain: "API.Example.COM", methods: ["POST", "GET"], action: "allow", note: "  GitHub  " }],
      },
    }, "intent-3");
    expect(success).toMatchObject({
      kind: "success",
      data: { id: "domain" },
    });
    expect(mocks.assertManagement).toHaveBeenCalledWith(
      workbenchManagement.settingsEgressChange,
      owner,
      credentials,
    );
    expect(mocks.saveEgressPolicy).toHaveBeenCalledWith({
      version: 1,
      defaultAction: null,
      rules: [{ domain: "api.example.com", methods: ["GET", "POST"], action: "allow", note: "GitHub" }],
    });
  });

  it("preserves existing rules when partial submittedFields only updates defaultAction", async () => {
    const handler = registeredPanelOperation(SAVE_SANDBOX_EGRESS_POLICY)?.handler;
    if (handler?.kind !== "form.save") throw new Error("Missing save handler");

    const target = { kind: "object" as const, objectType: SANDBOX_EGRESS_POLICY, primaryKey: "domain" };
    const result = await handler.execute(makeHost(), target, {
      values: { defaultAction: "deny" },
      submittedFields: ["/defaultAction"],
    }, "intent-4");
    expect(result).toMatchObject({ kind: "success", data: { id: "domain" } });
    expect(mocks.saveEgressPolicy).toHaveBeenCalledWith({
      version: 1,
      defaultAction: "deny",
      rules: [{ domain: "example.org", methods: ["GET", "POST"], action: "allow", note: "Partner API" }],
    });
  });

  it("accepts IP and CIDR rules, rejects blocked/malformed CIDRs, and formats CONNECT passthrough and IPv6 records cleanly", async () => {
    const handler = registeredPanelOperation(SAVE_SANDBOX_EGRESS_POLICY)?.handler;
    if (handler?.kind !== "form.save") throw new Error("Missing save handler");

    const target = { kind: "object" as const, objectType: SANDBOX_EGRESS_POLICY, primaryKey: "domain" };

    const refused = await handler.execute(makeHost(), target, {
      values: {
        defaultAction: "inherit",
        rules: [
          { domain: "127.0.0.1", methods: [], action: "allow", note: "" },
          { domain: "169.254.0.0/16", methods: [], action: "allow", note: "" },
          { domain: "10.100.31.62/24", methods: [], action: "allow", note: "" },
        ],
      },
    }, "intent-ip-bad");
    expect(refused).toMatchObject({
      kind: "refusal",
      code: "INVALID_EGRESS_POLICY",
      errors: expect.arrayContaining([
        expect.objectContaining({ field: "/rules/0/domain", code: "invalid_format" }),
        expect.objectContaining({ field: "/rules/1/domain", code: "invalid_format" }),
        expect.objectContaining({ field: "/rules/2/domain", code: "invalid_format" }),
      ]),
    });

    const saved = await handler.execute(makeHost(), target, {
      values: {
        defaultAction: "inherit",
        rules: [
          { domain: "10.100.31.62", methods: [], action: "allow", note: "OPC server" },
          { domain: "10.100.31.0/24", methods: [], action: "allow", note: "Plant subnet" },
          { domain: "FD00:0001::/64", methods: ["GET"], action: "allow", note: "IPv6 subnet" },
        ],
      },
    }, "intent-ip-ok");
    expect(saved).toMatchObject({ kind: "success", data: { id: "domain" } });
    expect(mocks.saveEgressPolicy).toHaveBeenCalledWith({
      version: 1,
      defaultAction: null,
      rules: [
        { domain: "10.100.31.62", action: "allow", note: "OPC server" },
        { domain: "10.100.31.0/24", action: "allow", note: "Plant subnet" },
        { domain: "fd00:1::/64", methods: ["GET"], action: "allow", note: "IPv6 subnet" },
      ],
    });

    const passthroughRecord: EgressRecord = {
      ...sampleRecord,
      id: "44444444-4444-4444-8444-444444444444",
      method: "CONNECT",
      scheme: "https",
      host: "fd00:1::10",
      port: 8443,
      path: "",
      statusCode: null,
      decisionSource: "domain_rule",
      matchedRule: "domain: fd00:1::/64 -> allow",
    };
    mocks.egressRecords.mockResolvedValueOnce({
      items: [passthroughRecord],
      total: 1,
      page: 1,
      pageSize: 20,
      retentionDays: 30,
    });
    const queryCtx = makeReadContext(SANDBOX_EGRESS_RECORD, "query", {
      params: { method: "CONNECT", page: { number: 1, size: 20 } },
    });
    const queryPlan = await findRead(SANDBOX_EGRESS_RECORD, "query").plan(queryCtx);
    const queryResult = (await queryPlan.present([
      { status: "ready", payload: workbenchManagement.settingsEgressRead.id },
    ], queryCtx)) as { rows: Array<{ label: string; fields: Record<string, unknown> }> };
    expect(mocks.egressRecords).toHaveBeenCalledWith(expect.objectContaining({ method: "CONNECT" }));
    expect(queryResult.rows[0]!.label).toBe("CONNECT [fd00:1::10]");
    expect(queryResult.rows[0]!.fields.target).toBe("https://[fd00:1::10]:8443");
    expect(queryResult.rows[0]!.fields.path).toBe("—");
    expect(queryResult.rows[0]!.fields.statusCode).toBe("—");
  });
});
