import { mkdtemp, readdir, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path, { resolve } from "node:path";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { installContentLayout } from "@ontomato/workbench-server";
import { platformObjectTypes } from "@ontomato/contracts/platform-object-types";

import type { BuiltinProducts } from "@ontomato/workbench-server/services/product-panels/__tests__/operation-availability-contract.shared";

const enterpriseRoot = resolve(__dirname, "../../../..");
const publicRoot = resolve(enterpriseRoot, "../ontomato");

vi.mock(
  "../../../../../ontomato/packages/workbench-server/src/services/app-builder/sdk",
  async () => {
    const { components } = await import(resolve(publicRoot, "packages/apps-sdk/src/catalogue.ts"));
    return {
      readCurrentAppSdkComponents: async () => ({
        version: "test",
        digest: "0".repeat(64),
        catalogue: {
          version: "test",
          components: components.map((component: Record<string, unknown>) => ({
            ...component,
            ports: { props: [], slots: [], events: [] },
          })),
        },
      }),
    };
  },
);

let shared: typeof import("@ontomato/workbench-server/services/product-panels/__tests__/operation-availability-contract.shared");
let products: BuiltinProducts;
let readBuiltinProducts: typeof import("@ontomato/workbench-server/services/product-panels/builtin-products").readBuiltinProducts;
let prepareOperationDescriptions: typeof import("@ontomato/workbench-server/services/product-panels/direct-operations").prepareOperationDescriptions;
let prepareRegisteredOperationRead: typeof import("@ontomato/workbench-server/services/product-panels/registered-operation-reads").prepareRegisteredOperationRead;
let registeredPanelOperation: typeof import("@ontomato/workbench-server/services/product-panels/server-operations").registeredPanelOperation;
let availability: typeof import("@ontomato/workbench-server/services/product-panels/operation-availability");
let boundProjectionOperations: typeof import("@ontomato/workbench-server/services/product-panels/operation-bindings").boundProjectionOperations;

const viewer = { domainId: "tenant", userId: "reader" };
const credentials = { token: "reader-token", locale: "zh-CN" };
const context = { owner: viewer, credentials, locale: credentials.locale };

beforeAll(async () => {
  installContentLayout({ runtimeRoot: publicRoot, publicSkillsRoot: publicRoot, prompts: [], knowledgeRoot: publicRoot, runtimeResources: [] });
  shared = await import("@ontomato/workbench-server/services/product-panels/__tests__/operation-availability-contract.shared");
  ({ readBuiltinProducts } = await import("@ontomato/workbench-server/services/product-panels/builtin-products"));
  ({ prepareOperationDescriptions } = await import("@ontomato/workbench-server/services/product-panels/direct-operations"));
  ({ prepareRegisteredOperationRead } = await import("@ontomato/workbench-server/services/product-panels/registered-operation-reads"));
  ({ registeredPanelOperation } = await import("@ontomato/workbench-server/services/product-panels/server-operations"));
  availability = await import("@ontomato/workbench-server/services/product-panels/operation-availability");
  ({ boundProjectionOperations } = await import("@ontomato/workbench-server/services/product-panels/operation-bindings"));
  products = await loadEnterpriseProducts();
});

async function loadEnterpriseProducts() {
  const root = resolve(enterpriseRoot, "packages/platform-admin-enterprise/resources/builtin-panels");
  const bundle = await mkdtemp(path.join(tmpdir(), "enterprise-operation-availability-builtins-"));
  try {
    const entries: string[] = [];
    for (const dirent of await readdir(root, { withFileTypes: true })) {
      if (!dirent.isDirectory()) continue;
      await symlink(path.join(root, dirent.name), path.join(bundle, dirent.name));
      entries.push(dirent.name);
    }
    await writeFile(path.join(bundle, "index.json"), JSON.stringify(entries));
    return await readBuiltinProducts(bundle);
  } finally {
    await rm(bundle, { recursive: true, force: true });
  }
}

describe("企业面板操作可用性读取计划契约", () => {
  it("企业内置面板声明的固定目标可用性操作都能排入两步读取计划", async () => {
    const cases = shared.fixedAvailabilityCases(products, operationId => {
      const handler = registeredPanelOperation(operationId)?.handler;
      return Boolean(handler?.availability || handler?.inputForm);
    });
    expect(cases.length).toBeGreaterThan(0);

    const byPlacement = new Map<string, typeof cases>();
    for (const item of cases) {
      const key = `${item.panelId}\0${item.memberName}`;
      byPlacement.set(key, [...byPlacement.get(key) ?? [], item]);
    }

    for (const group of byPlacement.values()) {
      const { placement, inputs } = group[0]!;
      const placed = placement as Parameters<typeof prepareOperationDescriptions>[0];
      const descriptions = prepareOperationDescriptions(placed, inputs, credentials.locale);
      for (const item of group) {
        expect(
          descriptions.some(description => description.kind === "platform" && description.name === item.operationName),
          `${item.panelId}/${item.memberName}.${item.operationName} (${item.operationId}) 未按声明绑法定入`,
        ).toBe(true);
      }
      const label = group.map(item => `${item.panelId}/${item.memberName}.${item.operationName} (${item.operationId})`).join(", ");
      await expect(
        prepareRegisteredOperationRead(placed, inputs, viewer, credentials),
        `固定目标可用性操作无法排入读取计划：${label}`,
      ).resolves.toMatchObject({ reads: expect.any(Array), present: expect.any(Function) });
    }
  });

  it("企业内置列表的按行操作能排入正式页读取计划", async () => {
    let planned = 0;
    for (const { panelId, memberName, dataName, placement: { projection }, inputs } of shared.rowAvailabilityCases(products)) {
      const { source, read } = projection.data[dataName]!;
      const typeId = "type" in source ? source.type.id
        : "literal" in source.object ? source.object.literal.className
        : (projection.inputs[source.object.input] as { objectType: string }).objectType;
      const type = platformObjectTypes[typeId as keyof typeof platformObjectTypes];
      const result = (type?.reads as Record<string, { result: string }> | undefined)?.[read]?.result;
      if (result !== "panelRecordList" && result !== "panelRecordQuery") continue;

      await expect(
        availability.planRowOperations(boundProjectionOperations(projection), inputs, context),
        `${panelId}/${memberName}.${dataName} (${typeId}.${read}) 无法规划按行可用性读取`,
      ).resolves.toMatchObject({ reads: expect.any(Array), present: expect.any(Function) });
      planned++;
    }
    expect(planned).toBeGreaterThan(0);
  });

  it("企业内置面板的可用性声明能排入候选页直接读取", async () => {
    let planned = 0;
    for (const [id, definition] of products.projections) {
      const projection = { ...definition, id };
      const inputs = shared.contractInputs(projection);
      for (const bound of boundProjectionOperations(projection)) {
        const owner = bound.owner;
        if (!owner?.handler.availability) continue;
        const declared = owner.handler.availability;

        const { target } = bound.binding;
        const row = target !== undefined && ("row" in target || "rowField" in target);
        const fixed = target && "input" in target ? inputs[target.input]
          : target && "literal" in target ? target.literal : undefined;
        const object = (Array.isArray(fixed) ? fixed[0] : fixed) as { className: string; primaryKey: string } | undefined
          ?? (row ? shared.sampleObject(owner.targetType ?? "@any") : undefined);
        const sample = object ? { kind: "object" as const, objectType: object.className, primaryKey: object.primaryKey } : null;
        const source = row && declared.row ? { from: "row" as const } : { from: "targets" as const, targets: [sample] };
        await expect(
          availability.planAvailability(declared, context, source),
          `${id}.${bound.name} (${bound.binding.operation.id}) 无法规划候选页可用性读取`,
        ).resolves.toMatchObject({ reads: expect.any(Array) });
        planned++;
      }
    }
    expect(planned).toBeGreaterThan(0);
  });
});
