import { expect, it } from "vitest";
import type { KnowledgeDocumentGraph } from "@ontomato/contracts/episteme";
import { documentConnections, graphNeighborhood } from "../document-graph";

const mention = (documentId: string, passageId = documentId) => ({ documentId, passageId, versionId: `${documentId}-version` });
it("counts shared identities once, preserves homonyms and excludes unreadable document references", () => {
  const data: KnowledgeDocumentGraph = {
    documents: ["a", "b", "c", "isolated"].map(id => ({ id, title: id, state: "active", documentType: "manual" })),
    objects: [
      { className: "Pump", objectId: "1", label: "Same name", mentions: [mention("a"), mention("a", "second"), mention("b"), mention("hidden")] },
      { className: "Pump", objectId: "2", label: "Same name", mentions: [mention("a"), mention("b"), mention("c")] },
    ],
  };
  const edges = documentConnections(data);
  expect(edges.find(row => row.source === "a" && row.target === "b")?.objects.map(row => row.objectId)).toEqual(["1", "2"]);
  expect(edges.some(row => row.source === "hidden" || row.target === "hidden")).toBe(false);
  expect(edges.some(row => row.source === "a" && row.target === "a")).toBe(false);
  expect(graphNeighborhood("isolated", edges, 2)).toEqual(new Set(["isolated"]));
});
it("expands neighborhoods one breadth-first level at a time", () => {
  const edges = [{ id: "ab", source: "a", target: "b", objects: [] }, { id: "bc", source: "b", target: "c", objects: [] }];
  expect(graphNeighborhood("a", edges, 1)).toEqual(new Set(["a", "b"]));
  expect(graphNeighborhood("a", edges, 2)).toEqual(new Set(["a", "b", "c"]));
});
