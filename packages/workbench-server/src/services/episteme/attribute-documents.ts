import { z } from "zod";
import { HttpError } from "../../utils/errors";
import { epistemePost, queryKnowledge, uploadKnowledge, type EpistemeCaller } from "./service";

type Row = Record<string, any>;

const hasControlCharacters = (value: string) => [...value].some(character => {
  const codePoint = character.codePointAt(0)!;
  return codePoint < 32 || codePoint === 127;
});
const selectorText = z.string().trim().min(1).max(200).refine(
  value => !hasControlCharacters(value),
  "must not contain control characters",
);

export const attributeDocumentSelectorSchema = z.object({
  class_name: selectorText,
  object_id: selectorText,
  attribute_name: selectorText,
}).strict();

export const linkAttributeDocumentSchema = attributeDocumentSelectorSchema.extend({
  document_id: selectorText,
  space_id: selectorText,
}).strict();

export const appendAttributeDocumentSchema = attributeDocumentSelectorSchema.extend({
  section_title: z.string().trim().min(1).max(300).refine(
    value => !hasControlCharacters(value),
    "must not contain control characters",
  ),
  content: z.string().trim().min(1).max(20000),
}).strict();

export const agentAppendAttributeDocumentSchema = appendAttributeDocumentSchema.extend({
  idempotency_key: z.string().trim().min(1).max(200),
}).strict();

export type LinkAttributeDocumentInput = z.infer<typeof linkAttributeDocumentSchema>;
export type AppendAttributeDocumentInput = z.infer<typeof appendAttributeDocumentSchema>;
export type AgentAppendAttributeDocumentInput = z.infer<typeof agentAppendAttributeDocumentSchema>;

export interface AttributeDocumentBinding {
  linked: true;
  class_name: string;
  object_id: string;
  attribute_name: string;
  document_id: string;
  space_id: string;
  title?: string;
}

/** Link an existing knowledge document to one object-instance attribute under the caller's permissions. */
export async function linkAttributeDocument(
  caller: EpistemeCaller,
  input: LinkAttributeDocumentInput,
): Promise<Row> {
  if (caller.credentials.executionKind === "preview")
    throw new HttpError(403, "Preview cannot write knowledge");
  return await epistemePost(caller, "attribute-document-binding", { ...input, operation: "save" }) as Row;
}

/**
 * Append a Markdown section to the document linked to one object-instance attribute.
 * The host resolves the binding and preserves the current document metadata and revision checks.
 */
export async function appendAttributeDocument(
  caller: EpistemeCaller,
  input: AppendAttributeDocumentInput,
  idempotencyKey: string,
  options: {
    background?: boolean;
    authorizeBinding?: (binding: AttributeDocumentBinding) => Promise<void>;
  } = {},
) {
  if (caller.credentials.executionKind === "preview")
    throw new HttpError(403, "Preview cannot write knowledge");
  const binding = await epistemePost(caller, "attribute-document-binding", {
    operation: "get",
    class_name: input.class_name,
    object_id: input.object_id,
    attribute_name: input.attribute_name,
  }) as Partial<AttributeDocumentBinding>;
  if (!binding.linked || !binding.document_id || !binding.space_id)
    throw new HttpError(404, "No knowledge document is linked to this business object's attribute");
  const resolved = binding as AttributeDocumentBinding;
  if (options.authorizeBinding) await options.authorizeBinding(resolved);
  await epistemePost(caller, "object-knowledge", {
    space_id: resolved.space_id,
    class_name: input.class_name,
    object_id: input.object_id,
  });
  const document = await queryKnowledge(caller, "document", { field: "id", operator: "=", value: resolved.document_id });
  const target = document[0];
  if (!target || String(target.space_id) !== resolved.space_id)
    throw new HttpError(404, "The linked document is unavailable in this knowledge space");
  if (target.state !== "active" || !target.current_version_id)
    throw new HttpError(409, "The linked document is not active");
  const versionId = String(target.current_version_id);
  const context = await epistemePost(caller, "document-edit-context", {
    document_id: target.id,
    version_id: versionId,
    latest_required: false,
  }) as { document: Row; version: Row };
  const filename = String(context.version.filename ?? "");
  if (!/\.(md|markdown|txt)$/i.test(filename))
    throw new HttpError(415, "Document updates currently support Markdown and text files");
  const source = await epistemePost(caller, "document-edit-source", {
    document_id: target.id,
    version_id: versionId,
  }) as { bytes: string; document: Row; version: Row };
  const original = new TextDecoder("utf-8", { fatal: true }).decode(Buffer.from(source.bytes, "base64"));
  const separator = original.length === 0 || original.endsWith("\n\n") ? "" : original.endsWith("\n") ? "\n" : "\n\n";
  const updated = `${original}${separator}## ${input.section_title}\n\n${input.content}\n`;
  const chunking = typeof context.version.chunking_json === "string"
    ? JSON.parse(context.version.chunking_json)
    : context.version.chunking_json;
  const metadata = {
    space_id: target.space_id,
    document_id: target.id,
    title: target.title,
    document_type: target.document_type,
    chunking,
    activate: true,
    edited_from_version_id: versionId,
    expected_document_revision: context.document.revision,
    expected_current_version_id: context.document.current_version_id ?? "",
  };
  return options.background === true
    ? uploadKnowledge(caller, new TextEncoder().encode(updated), filename, metadata, idempotencyKey, true)
    : uploadKnowledge(caller, new TextEncoder().encode(updated), filename, metadata, idempotencyKey);
}
