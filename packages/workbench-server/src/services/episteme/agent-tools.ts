import { z } from "zod";
import { knowledgeMediaLocationSchema } from "@ontomato/contracts/episteme";
import { HttpError } from "../../utils/errors";
import { knowledgeCapabilities, type KnowledgeCapability } from "./capabilities";
import { configuration, epistemePost, queryKnowledge, uploadKnowledge, type EpistemeCaller } from "./service";

/** Read-only tools use the active run's execution identity, never a saved administrator token. */
export async function agentKnowledgeTools(caller: EpistemeCaller, selectedSpaces: readonly string[] = []): Promise<KnowledgeCapability[]> {
  const visible = await epistemePost(caller, "read-capabilities", {});
  if (!visible.search) return [];
  const restricted = selectedSpaces.length > 0;
  const scopes = async () => restricted ? (await queryKnowledge(caller, "space")).filter(row => selectedSpaces.includes(String(row.id))) : [];
  async function requireDocument(documentId: string) {
    if (!restricted) return;
    for (const space of await scopes()) {
      const docs = await queryKnowledge(caller, "document", { operator: "logic", and: [
        { field: "space_id", operator: "=", value: space.id }, { field: "id", operator: "=", value: documentId },
      ] });
      if (docs.length) return;
    }
    throw new HttpError(403, "Document is outside the agent's knowledge scope");
  }
  async function cite(rows: Record<string, unknown>[]) {
    const ids = [...new Set(rows.map(row => String(row.document_id ?? row.id)))];
    const documents = ids.length ? await queryKnowledge(caller, "document", { field: "id", operator: "in", value: ids }) : [];
    const titles = new Map(documents.map(document => [String(document.id), String(document.title)]));
    return rows.map(row => {
      const documentId = String(row.document_id ?? row.id);
      const source = `#/episteme?documentId=${encodeURIComponent(documentId)}${row.document_id ? `&passageId=${encodeURIComponent(String(row.id))}` : ""}${typeof row.version_id === "string" ? `&versionId=${encodeURIComponent(row.version_id)}` : ""}`;
      let rawLocation = row.location;
      if (typeof rawLocation === "string") {
        try { rawLocation = JSON.parse(rawLocation); } catch { rawLocation = undefined; }
      }
      const position = knowledgeMediaLocationSchema.safeParse(rawLocation);
      const frame = position.success && position.data.track === "video" && row.kind === "image";
      const title = titles.get(documentId) ?? String(row.title ?? documentId);
      return { id: row.id, document_id: documentId, version_id: row.version_id, title, text: row.text,
        ...(typeof row.kind === "string" ? { kind: row.kind } : {}),
        ...(frame ? { frame_available: Boolean(row.image_ref) } : {}),
        version_no: row.version_no, historical: row.historical, location: row.location, heading_path: row.heading_path, state: row.state,
        source_url: source, citation: `[${title.replaceAll("[", "\\[").replaceAll("]", "\\]")}](${source})` };
    });
  }
  const tools = knowledgeCapabilities(caller, visible, {}).map(tool => ({ ...tool,
    execute: async (input: Record<string, unknown>) => {
      if (restricted && "space_id" in input && !(await scopes()).some(space => space.id === input.space_id))
        throw new HttpError(403, "Knowledge space is outside the agent's scope");
      if (tool.name === "get_document") await requireDocument(String(input.id));
      if (tool.name === "get_passage" && restricted) {
        const [passage] = await queryKnowledge(caller, "passage", { field: "id", operator: "=", value: input.id });
        if (!passage) throw new HttpError(404, "Passage unavailable");
        await requireDocument(String(passage.document_id));
      }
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
    execute: async () => (restricted ? await scopes() : await queryKnowledge(caller, "space")).map(row => ({ id: row.id, title: row.title })) });
  if (visible.objectKnowledge) {
    tools.push({ name: "list_knowledge_object_types", title: "List readable business object types", input: z.object({}).strict(),
      execute: () => epistemePost(caller, "object-types", {}) });
    tools.push({ name: "find_knowledge_objects", title: "Find business objects by name or account before reading linked knowledge",
      input: z.object({ class_name: z.string().min(1), query: z.string().max(200), limit: z.number().int().min(1).max(50).default(10) }).strict(),
      execute: input => epistemePost(caller, "object-options", input) });
  }
  const { actions } = await configuration(caller);
  if (actions.register && actions["submit-parsed"] && actions["submit-extracted"] && actions.index && actions.publish) {
    const linkAttributeInput = z.object({ class_name: z.string().min(1).max(200), object_id: z.string().min(1).max(200),
      attribute_name: z.string().min(1).max(200),
      document_id: z.string().min(1).max(200), space_id: z.string().min(1).max(200) }).strict();
    tools.push({ name: "link_knowledge_document_to_attribute", title: "Link a knowledge document to a business object's attribute",
      input: linkAttributeInput,
      execute: async raw => {
        const input = linkAttributeInput.parse(raw);
        if (restricted && !(await scopes()).some(item => String(item.id) === String(input.space_id)))
          throw new HttpError(403, "Knowledge space is outside the agent's scope");
        return epistemePost(caller, "attribute-document-binding", { ...input, operation: "save" });
      } });
    const appendAttributeInput = z.object({ class_name: z.string().min(1).max(200),
      object_id: z.string().min(1).max(200), attribute_name: z.string().min(1).max(200),
      section_title: z.string().min(1).max(300), content: z.string().min(1).max(20000),
      idempotency_key: z.string().min(1).max(200) }).strict();
    tools.push({ name: "append_attribute_knowledge", title: "Append content to the document linked to a business object attribute",
      input: appendAttributeInput,
      execute: async raw => {
        const input = appendAttributeInput.parse(raw);
        const binding = await epistemePost(caller, "attribute-document-binding", {
          operation: "get", class_name: input.class_name, object_id: input.object_id, attribute_name: input.attribute_name,
        }) as { linked: boolean; object_id?: string; document_id?: string; space_id?: string };
        if (!binding.linked || !binding.document_id || !binding.space_id)
          throw new HttpError(404, "No knowledge document is linked to this business object's attribute");
        if (restricted && !(await scopes()).some(item => String(item.id) === String(binding.space_id)))
          throw new HttpError(403, "Knowledge space is outside the agent's scope");
        await epistemePost(caller, "object-knowledge", {
          space_id: binding.space_id, class_name: input.class_name, object_id: input.object_id,
        });
        const document = await queryKnowledge(caller, "document", { field: "id", operator: "=", value: binding.document_id });
        const target = document[0];
        if (!target || String(target.space_id) !== binding.space_id)
          throw new HttpError(404, "The linked document is unavailable in this knowledge space");
        if (target.state !== "active" || !target.current_version_id)
          throw new HttpError(409, "The linked document is not active");
        const versionId = String(target.current_version_id);
        const context = await epistemePost(caller, "document-edit-context", {
          document_id: target.id, version_id: versionId, latest_required: false,
        }) as { document: Record<string, unknown>; version: Record<string, unknown> };
        const filename = String(context.version.filename ?? "");
        if (!/\.(md|markdown|txt)$/i.test(filename))
          throw new HttpError(415, "Agent document updates currently support Markdown and text files");
        const source = await epistemePost(caller, "document-edit-source", {
          document_id: target.id, version_id: versionId,
        }) as { bytes: string; document: Record<string, unknown>; version: Record<string, unknown> };
        const original = new TextDecoder("utf-8", { fatal: true }).decode(Buffer.from(source.bytes, "base64"));
        const separator = original.length === 0 || original.endsWith("\n\n") ? "" : original.endsWith("\n") ? "\n" : "\n\n";
        const sectionTitle = `${input.class_name}/${input.object_id}.${input.attribute_name} · ${input.section_title.trim()}`;
        const updated = `${original}${separator}## ${sectionTitle}\n\n${input.content.trim()}\n`;
        const chunking = typeof context.version.chunking_json === "string"
          ? JSON.parse(context.version.chunking_json) : context.version.chunking_json;
        return uploadKnowledge(caller, new TextEncoder().encode(updated), filename, {
          space_id: target.space_id, document_id: target.id, title: target.title,
          document_type: target.document_type, chunking, activate: true,
          edited_from_version_id: versionId,
          expected_document_revision: context.document.revision,
          expected_current_version_id: context.document.current_version_id ?? "",
        }, input.idempotency_key);
      } });
  }
  return tools;
}
