import type { KnowledgeDocumentGraph } from "@ontomato/contracts/episteme";

export type GraphObject = KnowledgeDocumentGraph["objects"][number];
export interface DocumentConnection { id: string; source: string; target: string; objects: GraphObject[] }

/** One undirected edge per document pair; repeated mentions never inflate its strength. */
export function documentConnections(data: KnowledgeDocumentGraph): DocumentConnection[] {
  const available = new Set(data.documents.map(row => row.id));
  const edges = new Map<string, DocumentConnection>();
  for (const object of data.objects) {
    const ids = [...new Set(object.mentions.map(row => row.documentId))].filter(id => available.has(id)).sort();
    for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++) {
      const source = ids[i], target = ids[j], id = JSON.stringify([source, target]);
      const edge = edges.get(id) ?? { id, source, target, objects: [] };
      if (!edge.objects.some(row => row.className === object.className && row.objectId === object.objectId)) edge.objects.push(object);
      edges.set(id, edge);
    }
  }
  return [...edges.values()].sort((a, b) => b.objects.length - a.objects.length || a.id.localeCompare(b.id));
}

export function graphNeighborhood(id: string, edges: readonly DocumentConnection[], depth: number) {
  const ids = new Set([id]);
  for (let step = 0; step < depth; step++) {
    const next = new Set(ids);
    for (const edge of edges) {
      if (ids.has(edge.source)) next.add(edge.target);
      if (ids.has(edge.target)) next.add(edge.source);
    }
    next.forEach(value => ids.add(value));
  }
  return ids;
}
