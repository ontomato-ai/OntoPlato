import { z } from "zod";
import { domainComponentIdSchema, domainComponentRuntimeSchema } from "@ontomato/contracts/domain-component-runtime";
import { knowledgeEditorFileLimit, type KnowledgeEditBase } from "@ontomato/contracts/episteme-document-editor";
import { knowledgeChunkingSchema } from "@ontomato/contracts/episteme";
import { readDomainComponent } from "../domain-components/catalog";
import { configuration, epistemePost, uploadKnowledge, type EpistemeCaller } from "./service";
import { knowledgeHash } from "./passages";
import { epistemeError } from "./errors";
import { HttpError } from "../../utils/errors";

type Row = Record<string, any>;
const bindings = z.record(z.string().min(1), domainComponentIdSchema);
export function knowledgeEditorBinding(domainId: string, locale?: string): string | undefined {
  const raw = process.env.EPISTEME_DOCUMENT_EDITORS;
  if (!raw) return undefined;
  let value: unknown;
  try { value = JSON.parse(raw); } catch { throw epistemeError(503, "KNOWLEDGE_EDITOR_CONFIGURATION", locale); }
  const result = bindings.safeParse(value);
  if (!result.success) throw epistemeError(503, "KNOWLEDGE_EDITOR_CONFIGURATION", locale);
  return result.data[domainId];
}

export async function documentEditContext(caller: EpistemeCaller, documentId: string, versionId: string, latestRequired = true) {
  if (caller.credentials.executionKind === "preview" || !(await configuration(caller)).actions.register)
    throw new HttpError(403, "Knowledge contribution permission is required", "KNOWLEDGE_ACTION_FORBIDDEN");
  return await epistemePost(caller, "document-edit-context", { document_id: documentId, version_id: versionId, latest_required: latestRequired }) as {
    document: Row; version: Row; byte_length: number;
  };
}

export async function openKnowledgeEditor(caller: EpistemeCaller, documentId: string, versionId: string) {
  const id = knowledgeEditorBinding(caller.domainId, caller.credentials.locale);
  if (!id) throw epistemeError(503, "KNOWLEDGE_EDITOR_UNAVAILABLE", caller.credentials.locale);
  const context = await documentEditContext(caller, documentId, versionId);
  const limit = knowledgeEditorFileLimit(String(context.version.filename));
  if (limit === null) throw epistemeError(415, "KNOWLEDGE_EDITOR_FORMAT", caller.credentials.locale);
  if (context.byte_length > limit) throw epistemeError(413, "KNOWLEDGE_EDITOR_LIMIT", caller.credentials.locale);
  return {
    base: { version_id: versionId, revision: context.document.revision, current_version_id: context.document.current_version_id ?? "" },
    filename: context.version.filename,
    component: await resolveFileEditor(caller, id),
  };
}

/** Resolve the same installed file editor for any authorized document owner. */
export async function resolveFileEditor(caller: EpistemeCaller, id: string) {
  const component = await readDomainComponent(caller, caller.credentials, id);
  const props = new Set(component.declaration.ports?.props?.map(port => port.name));
  const events = new Set(component.declaration.ports?.events?.map(port => port.name));
  if (!["documentFile", "mode", "exportRequest"].every(name => props.has(name)) ||
      !["document-status", "document-exported"].every(name => events.has(name)))
    throw epistemeError(503, "KNOWLEDGE_EDITOR_INCOMPATIBLE", caller.credentials.locale);
  return domainComponentRuntimeSchema.parse({ domainId: component.domainId, componentId: id, revision: component.revision, source: component.source });
}

export async function saveKnowledgeEdit(caller: EpistemeCaller, documentId: string, base: KnowledgeEditBase,
  file: { filename: string; bytes: Uint8Array }, key: string) {
  const { document, version } = await documentEditContext(caller, documentId, base.version_id, false);
  if (document.revision !== base.revision || (document.current_version_id ?? "") !== base.current_version_id)
    throw new HttpError(409, "The document changed. Keep your edits and reload the latest version.", "EPISTEME_DOCUMENT_REVISION_CHANGED");
  const limit = knowledgeEditorFileLimit(file.filename);
  if (limit === null || file.filename !== version.filename)
    throw epistemeError(415, "KNOWLEDGE_EDITOR_FORMAT", caller.credentials.locale);
  if (!file.bytes.length || file.bytes.length > limit)
    throw epistemeError(413, "KNOWLEDGE_EDITOR_LIMIT", caller.credentials.locale);
  const stored = typeof version.chunking_json === "string" ? JSON.parse(version.chunking_json) : version.chunking_json;
  // Corrections refer to old passage ordinals and must never be applied to newly edited source bytes.
  const chunking = knowledgeChunkingSchema.parse({ ...stored, corrections: [] });
  return uploadKnowledge(caller, file.bytes, file.filename, {
    space_id: document.space_id, document_id: documentId, title: document.title, document_type: document.document_type,
    chunking, activate: false, edited_from_version_id: base.version_id,
    expected_document_revision: base.revision, expected_current_version_id: base.current_version_id,
  }, `${key}:${knowledgeHash(JSON.stringify(base) + knowledgeHash(file.bytes))}`, true);
}
