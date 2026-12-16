import { describe, expect, it } from "vitest";
import type { ComponentDeclaration } from "@ontomato/contracts/component-declaration";
import type { ProductPanelInput, ProductProjectionInput } from "@ontomato/contracts/product-panels";
import type { WorkspaceFile } from "@ontomato/contracts/workspaces";
import { HttpError } from "../../../utils/errors";
import {
  applyPackageRelocation,
  type PackageSource,
} from "../application-package";
import {
  assertNoUnconfirmedImportReferences,
  verifyApplicationComponentDependencies,
  type OperatorComponentContext,
} from "../component-dependencies";

const owner = { domainId: "target-domain", userId: "operator-1" };
const zhCredentials = { token: "tok", locale: "zh-CN" };
const enCredentials = { token: "tok", locale: "en" };

const pieDeclaration: ComponentDeclaration = {
  componentId: "charts:Pie",
  role: "presentation",
  meaning: "Displays a pie chart from query rows.",
  group: "Analytics",
  data: {
    rows: { results: ["panelRecordQuery"], required: true },
  },
  ports: { props: [], events: [], slots: [] },
};

const pillDeclaration: ComponentDeclaration = {
  componentId: "charts:StatusPill",
  role: "presentation",
  meaning: "Displays a formatted status pill.",
  ports: { props: [], events: [], slots: [] },
};

const baseApplication: PackageSource["application"] = {
  declaration: { names: { en: "Sales" }, descriptions: {}, icon: "app-window", groups: [] },
  entry: { path: "/applications/app-sales", renderer: "panels" },
  initialOpenEntryIds: ["main"],
  panelUses: [{ id: "main", pageKey: "app-sales:main", path: "/applications/app-sales/main", names: { en: "Sales" }, panelId: "report" }],
  delivery: { panels: [], projections: [], packages: [], agents: [], skills: [] },
};

function makeProjection(componentId: string, withRows = true): { id: string; input: ProductProjectionInput } {
  return {
    id: "regional",
    input: {
      name: "Regional",
      description: "",
      visibility: "private",
      componentId: componentId as ProductProjectionInput["componentId"],
      inputs: {},
      outputs: {},
      config: {},
      data: withRows
        ? { rows: { source: { type: { kind: "ObjectType", id: "Order" } }, read: "query", params: {} } }
        : {},
      operations: {},
    },
  };
}

function makePanel(components: Record<string, string> = {}): { id: string; input: ProductPanelInput } {
  return {
    id: "report",
    input: {
      name: "Report",
      description: "",
      visibility: "private",
      manifest: {
        state: {},
        members: { regional: { target: { projectionId: "regional" } } },
        components: components as ProductPanelInput["manifest"]["components"],
      },
      content: { html: '<projection slot="regional"></projection>' },
    },
  };
}

function makeContext(overrides: Partial<OperatorComponentContext>): OperatorComponentContext {
  return {
    resolveComponent: async () => ({ status: "missing", source: "domain-package" }),
    resolvePackage: async () => ({ status: "missing", source: "domain-package" }),
    listAvailableComponents: async () => [],
    ...overrides,
  };
}

async function catchHttp(fn: () => Promise<unknown>): Promise<HttpError> {
  try {
    await fn();
  } catch (error) {
    expect(error).toBeInstanceOf(HttpError);
    return error as HttpError;
  }
  throw new Error("Expected HttpError");
}

describe("component dependency verification (preview & publish)", () => {
  it("cannot be bypassed by deleting IMPORT.md when unconfirmed domain references remain", () => {
    const source: PackageSource = {
      kind: "panel-app",
      application: {
        ...baseApplication,
        delivery: { panels: [], projections: [], packages: ["domain-package:charts"], agents: [], skills: [] },
      },
      panels: [makePanel({ badge: "domain-component:11111111-1111-4111-8111-111111111111" })],
      projections: [makeProjection("domain-package:charts:Pie")],
      assets: [],
    };
    const relocated = applyPackageRelocation(source, "app-imported", {
      entry: { path: "/applications/app-imported", renderer: "panels" },
      panelUses: [{ id: "main", pageKey: "app-imported:main", path: "/applications/app-imported/main", names: { en: "Sales" }, panelId: "report-1" }],
      initialOpenEntryIds: [],
      panelIdMap: { report: "report-1" },
      projectionIdMap: { regional: "regional-1" },
      pathMap: { "/applications/app-sales": "/applications/app-imported", "/applications/app-sales/main": "/applications/app-imported/main" },
      pageKeyMap: { "app-sales:main": "app-imported:main" },
    });
    // Simulate deleting IMPORT.md (only managed source files remain).
    const withoutImportMd: WorkspaceFile[] = relocated.filter(file => file.path !== "IMPORT.md");

    let caughtZh: HttpError | undefined;
    try {
      assertNoUnconfirmedImportReferences(withoutImportMd, "zh-CN");
    } catch (error) {
      caughtZh = error as HttpError;
    }
    expect(caughtZh).toBeInstanceOf(HttpError);
    expect(caughtZh!.status).toBe(409);
    expect(caughtZh!.code).toBe("COMPONENT_DEPENDENCY_UNCONFIRMED");
    expect(caughtZh!.localized).toBe(true);
    expect(caughtZh!.problem?.code).toBe("COMPONENT_DEPENDENCY_UNCONFIRMED");
    expect(caughtZh!.message).toContain("待确认");
    expect(caughtZh!.message).toContain("domain-package:charts");
  });

  it("refuses missing domain package without falling back to same-named platform package", async () => {
    const ctx = makeContext({
      // Platform package exists, but domain package is missing.
      resolveComponent: async id => id === "charts:Pie"
        ? { status: "available", source: "platform-package", label: "charts:Pie", packageRef: "charts", declaration: pieDeclaration }
        : { status: "missing", source: "domain-package" },
      resolvePackage: async ref => ref === "charts"
        ? { status: "available", source: "platform-package" }
        : { status: "missing", source: "domain-package" },
    });

    const err = await catchHttp(() => verifyApplicationComponentDependencies(
      owner,
      zhCredentials,
      {
        application: baseApplication,
        panels: [makePanel()],
        projections: [makeProjection("domain-package:charts:Pie")],
      },
      ctx,
    ));
    expect(err.status).toBe(404);
    expect(err.code).toBe("COMPONENT_UNAVAILABLE");
    expect(err.localized).toBe(true);
    expect(err.problem?.code).toBe("COMPONENT_UNAVAILABLE");
    expect(err.message).toContain("projections/regional.json");
    expect(err.message).toContain("本域组件包");
    expect(err.message).toContain("domain-package:charts:Pie");
  });

  it("refuses missing delivery.packages entry with COMPONENT_PACKAGE_NOT_FOUND", async () => {
    const ctx = makeContext({
      resolvePackage: async () => ({ status: "missing", source: "domain-package" }),
    });
    const err = await catchHttp(() => verifyApplicationComponentDependencies(
      owner,
      enCredentials,
      {
        application: {
          ...baseApplication,
          delivery: { panels: [], projections: [], packages: ["domain-package:charts"], agents: [], skills: [] },
        },
        panels: [],
        projections: [],
      },
      ctx,
    ));
    expect(err.status).toBe(404);
    expect(err.code).toBe("COMPONENT_PACKAGE_NOT_FOUND");
    expect(err.localized).toBe(true);
    expect(err.problem?.code).toBe("COMPONENT_PACKAGE_NOT_FOUND");
    expect(err.message).toContain("domain-package:charts");
  });

  it("refuses unauthorized component usage with 403 OBJECT_FORBIDDEN", async () => {
    const ctx = makeContext({
      resolveComponent: async () => ({ status: "forbidden", source: "domain-package" }),
    });
    const err = await catchHttp(() => verifyApplicationComponentDependencies(
      owner,
      zhCredentials,
      {
        application: baseApplication,
        panels: [makePanel()],
        projections: [makeProjection("domain-package:charts:Pie")],
      },
      ctx,
    ));
    expect(err.status).toBe(403);
    expect(err.code).toBe("OBJECT_FORBIDDEN");
    expect(err.localized).toBe(true);
    expect(err.problem?.code).toBe("OBJECT_FORBIDDEN");
    expect(err.message).toContain("使用权限");
  });

  it("refuses incompatible projection wiring and data-bearing direct slot components with 400 COMPONENT_DEPENDENCY_INCOMPATIBLE", async () => {
    const ctx = makeContext({
      resolveComponent: async id => id === "domain-package:charts:Pie"
        ? { status: "available", source: "domain-package", label: "charts:Pie", packageRef: "domain-package:charts", declaration: pieDeclaration }
        : { status: "available", source: "platform-package", label: "charts:StatusPill", packageRef: "charts", declaration: pillDeclaration },
    });

    // Missing required `rows` datum on Pie projection.
    const missingDataErr = await catchHttp(() => verifyApplicationComponentDependencies(
      owner,
      zhCredentials,
      {
        application: baseApplication,
        panels: [makePanel()],
        projections: [makeProjection("domain-package:charts:Pie", false)],
      },
      ctx,
    ));
    expect(missingDataErr.status).toBe(400);
    expect(missingDataErr.code).toBe("COMPONENT_DEPENDENCY_INCOMPATIBLE");
    expect(missingDataErr.localized).toBe(true);
    expect(missingDataErr.problem?.detail).toContain("data.rows");

    // Trying to put a data-bearing component (`charts:Pie`) into manifest.components direct slot.
    const slotDataErr = await catchHttp(() => verifyApplicationComponentDependencies(
      owner,
      enCredentials,
      {
        application: baseApplication,
        panels: [makePanel({ "illegal-pie": "domain-package:charts:Pie" })],
        projections: [],
      },
      ctx,
    ));
    expect(slotDataErr.status).toBe(400);
    expect(slotDataErr.code).toBe("COMPONENT_DEPENDENCY_INCOMPATIBLE");
    expect(slotDataErr.localized).toBe(true);
    expect(slotDataErr.problem?.detail).toContain("must be placed via a projection");
  });

  it("passes when operator explicitly confirmed compatible authorized platform and domain package entries", async () => {
    const ctx = makeContext({
      resolvePackage: async ref => ({
        status: "available",
        source: ref.startsWith("domain-package:") ? "domain-package" : "platform-package",
      }),
      resolveComponent: async id => id.endsWith(":Pie")
        ? { status: "available", source: "domain-package", label: "charts:Pie", packageRef: "domain-package:charts", declaration: pieDeclaration }
        : { status: "available", source: "platform-package", label: "charts:StatusPill", packageRef: "charts", declaration: pillDeclaration },
    });

    await expect(verifyApplicationComponentDependencies(
      owner,
      zhCredentials,
      {
        application: {
          ...baseApplication,
          delivery: { panels: [], projections: [], packages: ["charts", "domain-package:charts"], agents: [], skills: [] },
        },
        panels: [makePanel({ "status-pill": "charts:StatusPill" })],
        projections: [makeProjection("domain-package:charts:Pie", true)],
      },
      ctx,
    )).resolves.toBeUndefined();
  });
});
