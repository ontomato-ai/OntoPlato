import { expect, it } from "vitest";
import { presentAuthorizationEdges } from "../ontology";

it("keeps policy edges within the caller's application maintenance scope", async () => {
  const nodes = ["managed", "visible"].map(assetId => ({
    id: `asset:${assetId}`, assetId, name: assetId, kind: "application", category: "bundle" as const,
  }));
  const facts = {
    rolePolicies: [
      { roleId: "reader", policyId: "selected", kind: "OBJECT" as const },
      { roleId: "outsider", policyId: "outside", kind: "OBJECT" as const },
    ],
    entries: [
      { id: "managed/main", applicationId: "managed", names: { en: "Main" }, pageKey: "main" },
      { id: "visible/main", applicationId: "visible", names: { en: "Outside" }, pageKey: "main" },
    ],
    policyGrants: [
      { policyId: "selected", targetKind: "APPLICATION", targetKey: "managed", verb: "EDIT", levelLabel: "Edit" },
      { policyId: "selected", targetKind: "ENTRY", targetKey: "managed/main", verb: "ENTER", levelLabel: "Enter" },
      { policyId: "outside", targetKind: "ENTRY", targetKey: "visible/main", verb: "ENTER", levelLabel: "Enter" },
      { policyId: "outside", targetKind: "PANEL", targetKey: "managed", verb: "USE", levelLabel: "Use" },
      { policyId: "outside", targetKind: "APPLICATION", targetKey: "managed", verb: "USE", levelLabel: "Use" },
    ],
  };
  const graph = presentAuthorizationEdges(
    { graph: { nodes, edges: [] }, maintainableApplicationIds: new Set(["managed"]) }, facts,
  );
  expect(graph.edges.filter(edge => edge.storage === "governance")).toEqual([
    { source: "policy:selected", target: "asset:managed", relation: "edit", storage: "governance", label: "Edit" },
    { source: "policy:selected", target: "entry:managed/main", relation: "enter", storage: "governance", label: "Enter" },
    { source: "grant:role:reader", target: "policy:selected", relation: "uses-policy", storage: "governance" },
  ]);
  expect(graph.nodes).toContainEqual({ id: "entry:managed/main", kind: "entry", category: "ontology", name: "Main" });
});

it("filters wildcard policy grants (* and <appId>/*) out of product asset graph nodes and edges", () => {
  const nodes = [
    { id: "asset:managed", assetId: "managed", name: "managed", kind: "application", category: "bundle" as const },
    { id: "panel:p-1", assetId: "p-1", name: "p-1", kind: "panel", category: "ontology" as const },
  ];
  const facts = {
    rolePolicies: [{ roleId: "admin", policyId: "p-admin", kind: "OBJECT" as const }],
    entries: [{ id: "managed/main", applicationId: "managed", names: { en: "Main" }, pageKey: "main" }],
    policyGrants: [
      { policyId: "p-admin", targetKind: "ENTRY", targetKey: "*", verb: "ENTER", levelLabel: "Enter" },
      { policyId: "p-admin", targetKind: "ENTRY", targetKey: "managed/*", verb: "ENTER", levelLabel: "Enter" },
      { policyId: "p-admin", targetKind: "PANEL", targetKey: "*", verb: "EDIT", levelLabel: "Edit" },
      { policyId: "p-admin", targetKind: "APPLICATION", targetKey: "*", verb: "EDIT", levelLabel: "Edit" },
    ],
  };
  const graph = presentAuthorizationEdges(
    { graph: { nodes, edges: [] }, maintainableApplicationIds: new Set(["managed"]) }, facts,
  );
  expect(graph.edges.filter(edge => edge.storage === "governance")).toEqual([]);
  expect(graph.nodes.some(node => node.id.includes("*"))).toBe(false);
});
