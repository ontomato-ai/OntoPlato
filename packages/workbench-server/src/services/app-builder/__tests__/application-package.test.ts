import { describe, expect, it } from "vitest";
import AdmZip from "adm-zip";
import type { ApplicationRelocationPlan } from "@ontomato/contracts/application-catalogue";
import { HttpError } from "../../../utils/errors";
import {
  applyPackageRelocation,
  createApplicationPackage,
  findUnconfirmedImportReferences,
  inspectApplicationPackage,
  toUnconfirmedImportRef,
  type PackageSource,
} from "../application-package";
import { parseApplicationSource, serializeApplicationSource } from "../source-codec";

const sdk = { version: "1.1.2", executionContext: 1, hostTransport: 1, messageBridge: 1 };
const source: PackageSource = {
  kind: "panel-app",
  application: {
    declaration: { names: { en: "Inspection" }, descriptions: {}, icon: "app-window", groups: [] },
    entry: { path: "/inspection", renderer: "panels" },
    initialOpenEntryIds: ["main"],
    panelUses: [{ id: "main", pageKey: "main", path: "/inspection/main", names: { en: "Inspection" }, panelId: "inspection-panel" }],
  },
  panels: [{ id: "inspection-panel", input: { name: "Inspection", description: "", visibility: "domain", manifest: { components: {}, state: {}, members: { records: { target: { projectionId: "inspection-list" } } } }, content: { html: '<Projection slot="records" />', module: 'const route = "/inspection/main"; const target = "inspection-panel";' } } }],
  projections: [{ id: "inspection-list", input: { name: "Records", description: "", visibility: "domain", componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {}, data: { rows: { source: { type: { kind: "ObjectType", id: "inspection" } }, read: "query", params: {} } }, operations: {} } }],
  assets: [],
};
function files() { return serializeApplicationSource({ ...source, kind: "panel", appId: "app-original", panels: source.panels.map(p => ({ ...p, revision: 1 })), projections: source.projections.map(p => ({ ...p, revision: 1 })), assets: [] }); }
function bundle() { return createApplicationPackage("Inspection", files(), sdk); }

function ownerRelocationPlan(appId: string): ApplicationRelocationPlan {
  return {
    entry: { path: `/applications/${appId}`, renderer: "panels" },
    panelUses: [{
      id: "main",
      pageKey: `${appId}:main`,
      path: `/applications/${appId}/main`,
      names: { en: "Inspection" },
      panelId: `${appId}-panel-1`,
    }],
    initialOpenEntryIds: [],
    panelIdMap: { "inspection-panel": `${appId}-panel-1` },
    projectionIdMap: { "inspection-list": `${appId}-projection-1` },
    pathMap: { "/inspection": `/applications/${appId}`, "/inspection/main": `/applications/${appId}/main` },
    pageKeyMap: { main: `${appId}:main` },
  };
}

function catchHttpError(fn: () => unknown): HttpError {
  try {
    fn();
  } catch (error) {
    expect(error).toBeInstanceOf(HttpError);
    return error as HttpError;
  }
  throw new Error("Expected HttpError");
}

describe("portable application package", () => {
  it("round-trips source and derives external requirements without packaging business rows", () => {
    const inspected = inspectApplicationPackage(bundle(), sdk);
    expect(inspected.source).toEqual(source);
    expect(inspected.dependencies).toEqual(expect.arrayContaining([
      { kind: "COMPONENT", id: "@ontomato/sdk:ObjectList", source: "sdk", locations: ["projections/inspection-list.json"] },
      { kind: "OBJECT_TYPE", id: "inspection" },
    ]));
    expect(inspected.dependencies.some(item => item.id === "inspection-panel")).toBe(false);
    expect(new AdmZip(bundle()).getEntries().map(item => item.entryName)).toContain("ontoplato-package.json");
  });

  it("separates COMPONENT_PACKAGE from COMPONENT dependencies with recognizable sources and locations", () => {
    const domainCompId = "domain-component:11111111-1111-4111-8111-111111111111";
    const richSource: PackageSource = {
      ...source,
      application: {
        ...source.application,
        delivery: {
          panels: [],
          projections: [],
          packages: ["charts", "domain-package:charts"],
          agents: [],
          skills: [],
        },
      },
      panels: [{
        id: "inspection-panel",
        input: {
          ...source.panels[0].input,
          manifest: {
            ...source.panels[0].input.manifest,
            components: {
              "status-pill": domainCompId,
              "plat-badge": "charts:StatusPill",
              "dom-badge": "domain-package:charts:StatusPill",
            },
          },
        },
      }],
      projections: [
        {
          id: "regional",
          input: {
            ...source.projections[0].input,
            componentId: "domain-package:charts:Pie",
          },
        },
        {
          id: "sales",
          input: {
            ...source.projections[0].input,
            componentId: "charts:Pie",
          },
        },
      ],
    };

    const richFiles = serializeApplicationSource({
      ...richSource,
      kind: "panel",
      appId: "app-rich",
      panels: richSource.panels.map(p => ({ ...p, revision: 1 })),
      projections: richSource.projections.map(p => ({ ...p, revision: 1 })),
      assets: [],
    });
    const inspected = inspectApplicationPackage(createApplicationPackage("Rich", richFiles, sdk), sdk);
    expect(inspected.source).toEqual(richSource);
    const deps = inspected.dependencies;
    expect(deps).toEqual(expect.arrayContaining([
      {
        kind: "COMPONENT_PACKAGE",
        id: "charts",
        source: "platform-package",
        locations: [
          "application.json#delivery.packages",
          "panels/inspection-panel/panel.json#manifest.components.plat-badge",
          "projections/sales.json",
        ],
      },
      {
        kind: "COMPONENT_PACKAGE",
        id: "domain-package:charts",
        source: "domain-package",
        locations: [
          "application.json#delivery.packages",
          "panels/inspection-panel/panel.json#manifest.components.dom-badge",
          "projections/regional.json",
        ],
      },
      {
        kind: "COMPONENT",
        id: "charts:Pie",
        source: "platform-package",
        locations: ["projections/sales.json"],
      },
      {
        kind: "COMPONENT",
        id: "domain-package:charts:Pie",
        source: "domain-package",
        locations: ["projections/regional.json"],
      },
      {
        kind: "COMPONENT",
        id: domainCompId,
        source: "domain-component",
        locations: ["panels/inspection-panel/panel.json#manifest.components.status-pill"],
      },
      {
        kind: "COMPONENT",
        id: "charts:StatusPill",
        source: "platform-package",
        locations: ["panels/inspection-panel/panel.json#manifest.components.plat-badge"],
      },
      {
        kind: "COMPONENT",
        id: "domain-package:charts:StatusPill",
        source: "domain-package",
        locations: ["panels/inspection-panel/panel.json#manifest.components.dom-badge"],
      },
    ]));
  });

  it("marks domain-relative references unconfirmed on import relocation while keeping SDK and platform packages bound", () => {
    const domainCompId = "domain-component:11111111-1111-4111-8111-111111111111";
    const richSource: PackageSource = {
      ...source,
      application: {
        ...source.application,
        delivery: {
          panels: [],
          projections: [],
          packages: ["charts", "domain-package:charts"],
          agents: [],
          skills: [],
        },
      },
      panels: [{
        id: "inspection-panel",
        input: {
          ...source.panels[0].input,
          manifest: {
            ...source.panels[0].input.manifest,
            components: {
              "status-pill": domainCompId,
              "plat-badge": "charts:StatusPill",
              "dom-badge": "domain-package:charts:StatusPill",
            },
          },
        },
      }],
      projections: [
        {
          id: "inspection-list",
          input: {
            ...source.projections[0].input,
            componentId: "domain-package:charts:Pie",
          },
        },
      ],
    };

    const plan = ownerRelocationPlan("app-import");
    const relocatedFiles = applyPackageRelocation(richSource, "app-import", plan);
    const appDoc = JSON.parse(relocatedFiles.find(f => f.path === "application.json")!.content);
    const panelDoc = JSON.parse(relocatedFiles.find(f => f.path === "panels/app-import-panel-1/panel.json")!.content);
    const projDoc = JSON.parse(relocatedFiles.find(f => f.path === "projections/app-import-projection-1.json")!.content);

    expect(appDoc.delivery.packages).toEqual(["charts", toUnconfirmedImportRef("domain-package:charts")]);
    expect(panelDoc.manifest.components["plat-badge"]).toBe("charts:StatusPill");
    expect(panelDoc.manifest.components["status-pill"]).toBe(toUnconfirmedImportRef(domainCompId));
    expect(panelDoc.manifest.components["dom-badge"]).toBe(toUnconfirmedImportRef("domain-package:charts:StatusPill"));
    expect(projDoc.componentId).toBe(toUnconfirmedImportRef("domain-package:charts:Pie"));

    const unconfirmed = findUnconfirmedImportReferences(relocatedFiles);
    expect(unconfirmed.map(item => [item.location, item.originalId, item.source])).toEqual([
      ["application.json#delivery.packages", "domain-package:charts", "domain-package"],
      ["panels/app-import-panel-1/panel.json#manifest.components.dom-badge", "domain-package:charts:StatusPill", "domain-package"],
      ["panels/app-import-panel-1/panel.json#manifest.components.status-pill", domainCompId, "domain-component"],
      ["projections/app-import-projection-1.json", "domain-package:charts:Pie", "domain-package"],
    ]);
  });

  it("does not misclassify a platform package named 'unconfirmed' or 'domain-package' as unconfirmed or domain-relative", () => {
    const edgeSource: PackageSource = {
      ...source,
      application: {
        ...source.application,
        delivery: {
          panels: [],
          projections: [],
          packages: ["unconfirmed", "domain-package"],
          agents: [],
          skills: [],
        },
      },
      panels: [{
        id: "inspection-panel",
        input: {
          ...source.panels[0].input,
          manifest: {
            ...source.panels[0].input.manifest,
            components: {
              "unconfirmed-badge": "unconfirmed:Pill",
              "domain-pkg-named-badge": "domain-package:Pill",
            },
          },
        },
      }],
      projections: [
        {
          id: "inspection-list",
          input: {
            ...source.projections[0].input,
            componentId: "unconfirmed:Pie",
          },
        },
        {
          id: "second-list",
          input: {
            ...source.projections[0].input,
            componentId: "domain-package:Pie",
          },
        },
      ],
    };

    const plan: ApplicationRelocationPlan = {
      ...ownerRelocationPlan("app-edge"),
      projectionIdMap: { "inspection-list": "app-edge-projection-1", "second-list": "app-edge-projection-2" },
    };
    const relocatedFiles = applyPackageRelocation(edgeSource, "app-edge", plan);
    expect(findUnconfirmedImportReferences(relocatedFiles)).toEqual([]);

    const appDoc = JSON.parse(relocatedFiles.find(f => f.path === "application.json")!.content);
    const panelDoc = JSON.parse(relocatedFiles.find(f => f.path === "panels/app-edge-panel-1/panel.json")!.content);
    const proj1 = JSON.parse(relocatedFiles.find(f => f.path === "projections/app-edge-projection-1.json")!.content);
    const proj2 = JSON.parse(relocatedFiles.find(f => f.path === "projections/app-edge-projection-2.json")!.content);
    expect(appDoc.delivery.packages).toEqual(["unconfirmed", "domain-package"]);
    expect(panelDoc.manifest.components["unconfirmed-badge"]).toBe("unconfirmed:Pill");
    expect(panelDoc.manifest.components["domain-pkg-named-badge"]).toBe("domain-package:Pill");
    expect(proj1.componentId).toBe("unconfirmed:Pie");
    expect(proj2.componentId).toBe("domain-package:Pie");
  });

  it("applies the owner relocation plan so two imports have independent IDs, pageKeys, routes and private defaults", () => {
    const first = parseApplicationSource(applyPackageRelocation(source, "app-first", ownerRelocationPlan("app-first")));
    const second = parseApplicationSource(applyPackageRelocation(source, "app-second", ownerRelocationPlan("app-second")));
    expect(first.kind).toBe("panel-app");
    if (first.kind !== "panel-app" || second.kind !== "panel-app") throw new Error("Expected applications");
    expect(first.application.entry.path).toBe("/applications/app-first");
    expect(first.application.panelUses[0].path).toBe("/applications/app-first/main");
    expect(first.application.panelUses[0].pageKey).toBe("app-first:main");
    expect(second.application.panelUses[0].pageKey).toBe("app-second:main");
    expect(first.application.panelUses[0].pageKey).not.toBe(second.application.panelUses[0].pageKey);
    expect(first.application.initialOpenEntryIds).toEqual([]);
    expect(first.panels[0].input.visibility).toBe("private");
    expect(first.panels[0].input.manifest.members.records.target).toEqual({ projectionId: first.projections[0].id });
    expect(first.panels[0].input.content.module).toContain('"/applications/app-first/main"');
    expect(first.panels[0].id).not.toBe(second.panels[0].id);
    expect(first.projections[0].input.data).toEqual(source.projections[0].input.data);
  });

  it("preserves entry id and declaration metadata when an owned panel ID matches an entry id", () => {
    const collidingSource: PackageSource = {
      ...source,
      application: {
        ...source.application,
        declaration: { names: { en: "main" }, descriptions: {}, icon: "main", groups: [] },
        panelUses: [{ id: "main", pageKey: "main", path: "/inspection/main", names: { en: "main" }, panelId: "main" }],
      },
      panels: [{ ...source.panels[0], id: "main" }],
    };
    const plan: ApplicationRelocationPlan = {
      ...ownerRelocationPlan("app-same"),
      panelIdMap: { main: "app-same-panel-1" },
    };
    const relocated = parseApplicationSource(applyPackageRelocation(collidingSource, "app-same", plan));
    expect(relocated.kind).toBe("panel-app");
    if (relocated.kind !== "panel-app") throw new Error("Expected application");
    const entry = relocated.application.panelUses[0];
    expect(entry.id).toBe("main");
    expect(entry.pageKey).toBe("app-same:main");
    if (!("panelId" in entry)) throw new Error("Expected panel entry");
    expect(entry.panelId).toBe("app-same-panel-1");
    expect(relocated.application.declaration.names.en).toBe("main");
    expect(relocated.application.declaration.icon).toBe("main");
  });

  it("rejects tampering, duplicate entries, unlisted files and incompatible protocols with stable codes and reader-language messages", () => {
    const corrupt = new AdmZip(bundle());
    corrupt.updateFile("panels/inspection-panel/panel.html", Buffer.from("changed"));
    const checksumErr = catchHttpError(() => inspectApplicationPackage(corrupt.toBuffer(), sdk, "zh-CN"));
    expect(checksumErr.code).toBe("APPLICATION_PACKAGE_CHECKSUM_MISMATCH");
    expect(checksumErr.localized).toBe(true);
    expect(checksumErr.message).toContain("panels/inspection-panel/panel.html");
    expect(checksumErr.message).not.toMatch(/^Package file checksum mismatch/);

    const unlisted = new AdmZip(bundle());
    unlisted.addFile(".env", Buffer.from("secret"));
    const unlistedErr = catchHttpError(() => inspectApplicationPackage(unlisted.toBuffer(), sdk, "zh-CN"));
    expect(unlistedErr.code).toBe("APPLICATION_PACKAGE_UNSUPPORTED_FILE");
    expect(unlistedErr.localized).toBe(true);
    expect(unlistedErr.message).toContain(".env");

    const sdkErr = catchHttpError(() => inspectApplicationPackage(bundle(), { ...sdk, messageBridge: 2 }, "zh-CN"));
    expect(sdkErr.code).toBe("APPLICATION_PACKAGE_INCOMPATIBLE_SDK");
    expect(sdkErr.localized).toBe(true);
    expect(sdkErr.message).toContain("messageBridge");

    const dupErr = catchHttpError(() => createApplicationPackage("Inspection", [...files(), files()[0]], sdk, "zh-CN"));
    expect(dupErr.code).toBe("APPLICATION_PACKAGE_DUPLICATE_PATHS");
    expect(dupErr.localized).toBe(true);

    const invalidZipErr = catchHttpError(() => inspectApplicationPackage(Buffer.from("not-a-zip"), sdk, "zh-CN"));
    expect(invalidZipErr.code).toBe("APPLICATION_PACKAGE_INVALID");
    expect(invalidZipErr.localized).toBe(true);
    expect(invalidZipErr.technicalDetail).toBeTruthy();
    expect(invalidZipErr.problem?.detail).toBeTruthy();
  });

  it("keeps binary assets intact and rejects traversal paths and false dependency inventories", () => {
    const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
    const packed = createApplicationPackage("Inspection", [...files(), { path: "assets/check.png", encoding: "base64", content: png }], sdk);
    expect(inspectApplicationPackage(packed, sdk).source.assets[0].bytes.toString("base64")).toBe(png);
    const wrong = new AdmZip(bundle());
    const manifest = JSON.parse(wrong.readAsText("ontoplato-package.json"));
    manifest.dependencies = [];
    wrong.updateFile("ontoplato-package.json", Buffer.from(JSON.stringify(manifest)));
    const depErr = catchHttpError(() => inspectApplicationPackage(wrong.toBuffer(), sdk, "en"));
    expect(depErr.code).toBe("APPLICATION_PACKAGE_DEPENDENCIES_MISMATCH");
    expect(() => createApplicationPackage("Inspection", [...files(), { path: "panels/../panel.html", encoding: "utf8", content: "bad" }], sdk)).toThrow(/Invalid source path/);
  });

  it("exports only supported source files and refuses unresolved conflict markers", () => {
    const exported = createApplicationPackage("Inspection", [...files(), { path: ".env", encoding: "utf8", content: "secret" }], sdk);
    expect(new AdmZip(exported).getEntry(".env")).toBeNull();
    const conflicting = files().map(file => file.path.endsWith("panel.html") ? { ...file, content: "<<<<<<< current\nconflict\n=======\nother\n>>>>>>> incoming" } : file);
    const conflictErr = catchHttpError(() => createApplicationPackage("Inspection", conflicting, sdk, "en"));
    expect(conflictErr.code).toBe("APPLICATION_PACKAGE_CONFLICTS");
  });
});
