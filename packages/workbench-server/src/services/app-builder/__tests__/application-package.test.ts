import { describe, expect, it } from "vitest";
import AdmZip from "adm-zip";
import { createApplicationPackage, inspectApplicationPackage, relocatePackageSource, type PackageSource } from "../application-package";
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

describe("portable application package", () => {
  it("round-trips source and derives external requirements without packaging business rows", () => {
    const inspected = inspectApplicationPackage(bundle(), sdk);
    expect(inspected.source).toEqual(source);
    expect(inspected.dependencies).toEqual(expect.arrayContaining([{ kind: "COMPONENT", id: "@ontomato/sdk:ObjectList" }, { kind: "OBJECT_TYPE", id: "inspection" }]));
    expect(inspected.dependencies.some(item => item.id === "inspection-panel")).toBe(false);
    expect(new AdmZip(bundle()).getEntries().map(item => item.entryName)).toContain("ontoplato-package.json");
  });

  it("imports two copies with independent IDs, routes and private initial permissions", () => {
    const first = parseApplicationSource(relocatePackageSource(source, "app-first"));
    const second = parseApplicationSource(relocatePackageSource(source, "app-second"));
    expect(first.kind).toBe("panel-app");
    if (first.kind !== "panel-app" || second.kind !== "panel-app") throw new Error("Expected applications");
    expect(first.application.entry.path).toBe("/applications/app-first");
    expect(first.application.panelUses[0].path).toBe("/applications/app-first/main");
    expect(first.application.initialOpenEntryIds).toEqual([]);
    expect(first.panels[0].input.visibility).toBe("private");
    expect(first.panels[0].input.manifest.members.records.target).toEqual({ projectionId: first.projections[0].id });
    expect(first.panels[0].input.content.module).toContain('"/applications/app-first/main"');
    expect(first.panels[0].id).not.toBe(second.panels[0].id);
    expect(first.projections[0].input.data).toEqual(source.projections[0].input.data);
  });

  it("rejects tampering, duplicate entries, unlisted files and incompatible protocols", () => {
    const corrupt = new AdmZip(bundle());
    corrupt.updateFile("panels/inspection-panel/panel.html", Buffer.from("changed"));
    expect(() => inspectApplicationPackage(corrupt.toBuffer(), sdk)).toThrow(/checksum/);
    const unlisted = new AdmZip(bundle());
    unlisted.addFile(".env", Buffer.from("secret"));
    expect(() => inspectApplicationPackage(unlisted.toBuffer(), sdk)).toThrow(/Unsupported/);
    expect(() => inspectApplicationPackage(bundle(), { ...sdk, messageBridge: 2 })).toThrow(/Incompatible/);
    expect(() => createApplicationPackage("Inspection", [...files(), files()[0]], sdk)).toThrow(/Duplicate/);
  });

  it("keeps binary assets intact and rejects traversal paths and false dependency inventories", () => {
    const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
    const packed = createApplicationPackage("Inspection", [...files(), { path: "assets/check.png", encoding: "base64", content: png }], sdk);
    expect(inspectApplicationPackage(packed, sdk).source.assets[0].bytes.toString("base64")).toBe(png);
    const wrong = new AdmZip(bundle());
    const manifest = JSON.parse(wrong.readAsText("ontoplato-package.json"));
    manifest.dependencies = [];
    wrong.updateFile("ontoplato-package.json", Buffer.from(JSON.stringify(manifest)));
    expect(() => inspectApplicationPackage(wrong.toBuffer(), sdk)).toThrow(/dependency inventory/);
    expect(() => createApplicationPackage("Inspection", [...files(), { path: "panels/../panel.html", encoding: "utf8", content: "bad" }], sdk)).toThrow(/Invalid source path/);
  });

  it("exports only supported source files and refuses unresolved conflict markers", () => {
    const exported = createApplicationPackage("Inspection", [...files(), { path: ".env", encoding: "utf8", content: "secret" }], sdk);
    expect(new AdmZip(exported).getEntry(".env")).toBeNull();
    const conflicting = files().map(file => file.path.endsWith("panel.html") ? { ...file, content: "<<<<<<< current\nconflict\n=======\nother\n>>>>>>> incoming" } : file);
    expect(() => createApplicationPackage("Inspection", conflicting, sdk)).toThrow(/conflicts/);
  });
});
