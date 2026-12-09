import { z } from "zod";
import { knowledgeCapabilities, type KnowledgeCapability } from "./capabilities";
import { epistemePost, queryKnowledge, type EpistemeCaller } from "./service";

/** Read-only tools use the active run's execution identity, never a saved administrator token. */
export async function agentKnowledgeTools(caller: EpistemeCaller): Promise<KnowledgeCapability[]> {
  const visible = await epistemePost(caller, "read-capabilities", {});
  if (!visible.search) return [];
  async function cite(rows: Record<string, unknown>[]) {
    const ids = [...new Set(rows.map(row => String(row.document_id ?? row.id)))];
    const documents = ids.length ? await queryKnowledge(caller, "document", { field: "id", operator: "in", value: ids }) : [];
    const titles = new Map(documents.map(document => [String(document.id), String(document.title)]));
    return rows.map(row => {
      const documentId = String(row.document_id ?? row.id);
      const source = `#/episteme?documentId=${encodeURIComponent(documentId)}${row.document_id ? `&passageId=${encodeURIComponent(String(row.id))}` : ""}`;
      const title = titles.get(documentId) ?? String(row.title ?? documentId);
      return { id: row.id, document_id: documentId, version_id: row.version_id, title, text: row.text,
        version_no: row.version_no, historical: row.historical, location: row.location, heading_path: row.heading_path, state: row.state,
        source_url: source, citation: `[${title.replaceAll("[", "\\[").replaceAll("]", "\\]")}](${source})` };
    });
  }
  const tools = knowledgeCapabilities(caller, visible, {}).map(tool => ({ ...tool,
    execute: async (input: Record<string, unknown>) => {
      const result = await tool.execute(input);
      if (["search_knowledge", "get_passage", "get_document"].includes(tool.name) && Array.isArray(result)) return cite(result);
      if (tool.name === "get_document" && result && typeof result === "object" && "document" in result
        && Array.isArray((result as Record<string, unknown>).passages)) {
        const documentResult = result as Record<string, unknown>;
        const document = documentResult.document as Record<string, unknown>;
        const passages = documentResult.passages as Record<string, unknown>[];
        return { ...documentResult, passages: await cite(passages.map(passage => ({ ...passage, document_id: document.id, title: document.title }))) };
      }
      if (tool.name === "get_passage" && result && typeof result === "object" && "passage" in result) {
        const passageResult = result as Record<string, unknown>;
        const passage = passageResult.passage as Record<string, unknown>;
        const documentMeta = passageResult.document as Record<string, unknown>;
        const document = { document_id: documentMeta.id, title: documentMeta.title };
        const citeRow = async (row: Record<string, unknown> | null) => row ? (await cite([{ ...document, ...row }]))[0] : null;
        const context = passageResult.context as { previous: Record<string, unknown> | null; next: Record<string, unknown> | null };
        return { ...passageResult, passage: await citeRow(passage), context: {
          previous: await citeRow(context.previous), next: await citeRow(context.next),
        } };
      }
      if (tool.name === "get_object_knowledge" && result && typeof result === "object" && "passages" in result && Array.isArray(result.passages))
        return { ...result, passages: await cite(result.passages) };
      return result;
    },
  }));
  tools.push({ name: "list_knowledge_spaces", title: "List readable document knowledge spaces", input: z.object({}).strict(),
    execute: async () => (await queryKnowledge(caller, "space")).map(row => ({ id: row.id, title: row.title })) });
  if (visible.objectKnowledge) {
    tools.push({ name: "list_knowledge_object_types", title: "List readable business object types", input: z.object({}).strict(),
      execute: () => epistemePost(caller, "object-types", {}) });
    tools.push({ name: "find_knowledge_objects", title: "Find business objects by name or account before reading linked knowledge",
      input: z.object({ class_name: z.string().min(1), query: z.string().max(200), limit: z.number().int().min(1).max(50).default(10) }).strict(),
      execute: input => epistemePost(caller, "object-options", input) });
  }
  return tools;
}
