import { createHash } from "node:crypto";
import { readdir, readFile, realpath, stat } from "node:fs/promises";
import { basename, relative, resolve, sep } from "node:path";
import { z } from "zod";
import { HttpError } from "../../utils/errors";
import { knowledgeAction, queryKnowledge, uploadKnowledge, type EpistemeCaller } from "./service";

const connector = z.discriminatedUnion("kind", [
  z.object({ id: z.string().min(1).max(100), kind: z.literal("directory"), root: z.string().min(1) }).strict(),
  z.object({ id: z.string().min(1).max(100), kind: z.literal("web"), url: z.string().url().refine(value => new URL(value).protocol === "https:"), filename: z.string().min(1).max(200) }).strict(),
  z.object({ id: z.string().min(1).max(100), kind: z.literal("confluence"),
    url: z.string().url().refine(value => { const url = new URL(value); return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash; }),
    page_ids: z.array(z.string().regex(/^[0-9]+$/)).min(1).max(100),
    authorization_env: z.string().regex(/^EPISTEME_CONNECTOR_[A-Z0-9_]+$/),
  }).strict(),
]);
const limit = 48 * 1024 * 1024;
type Connector = z.infer<typeof connector>;
type Item = { id: string; filename: string; bytes: Buffer };
const synchronizations = new Map<string, Promise<unknown>>();

function configured(): Connector[] {
  let raw: unknown;
  try { raw = JSON.parse(process.env.EPISTEME_CONNECTORS ?? "[]"); }
  catch { throw new HttpError(500, "Invalid connector configuration"); }
  const parsed = z.array(connector).max(100).safeParse(raw);
  if (!parsed.success || new Set(parsed.data.map(item => item.id)).size !== parsed.data.length)
    throw new HttpError(500, "Invalid connector configuration");
  return parsed.data;
}
export function connectorOptions() { return configured().map(({ id, kind }) => ({ id, kind })); }
async function download(url: string, headers?: Record<string, string>): Promise<Buffer> {
  const response = await fetch(url, { headers, redirect: "error", signal: AbortSignal.timeout(30000) });
  if (!response.ok || !response.body) throw new HttpError(502, "Connector source is unavailable");
  if (Number(response.headers.get("content-length")) > limit) throw new HttpError(413, "Connector file is too large");
  const chunks: Uint8Array[] = []; let size = 0;
  for await (const chunk of response.body as unknown as AsyncIterable<Uint8Array>) {
    size += chunk.byteLength;
    if (size > limit) throw new HttpError(413, "Connector file is too large");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}
async function files(item: Connector): Promise<Item[]> {
  if (item.kind === "confluence") {
    const authorization = process.env[item.authorization_env];
    if (!authorization) throw new HttpError(503, "Connector authorization is not configured");
    const result: Item[] = []; let total = 0;
    for (const pageId of new Set(item.page_ids)) {
      const url = `${item.url.replace(/\/$/, "")}/rest/api/content/${pageId}?expand=body.storage`;
      const bytes = await download(url, { Authorization: authorization, Accept: "application/json" });
      let page: { id: string; title: string; body: { storage: { value: string } } };
      try { page = z.object({ id: z.literal(pageId), title: z.string().min(1), body: z.object({ storage: z.object({ value: z.string() }) }) }).parse(JSON.parse(bytes.toString("utf8"))); }
      catch { throw new HttpError(502, "Connector returned an invalid page"); }
      const escape = (value: string) => value.replace(/[&<>"']/g, character => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]!);
      const html = Buffer.from(`<!doctype html><html><head><meta charset="utf-8"><title>${escape(page.title)}</title></head><body><h1>${escape(page.title)}</h1>${page.body.storage.value}</body></html>`);
      total += html.length;
      if (html.length > limit || total > 64 * 1024 * 1024) throw new HttpError(413, "Connector batch exceeds its limits");
      result.push({ id: pageId, filename: `confluence-${pageId}.html`, bytes: html });
    }
    return result;
  }
  if (item.kind === "web") {
    return [{ id: "page", filename: basename(item.filename), bytes: await download(item.url) }];
  }
  const root = await realpath(item.root), result: Item[] = [];
  let total = 0, entries = 0;
  async function visit(directory: string) {
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      if (++entries > 10000) throw new HttpError(413, "Connector directory exceeds its entry limit");
      if (entry.isSymbolicLink()) continue;
      const path = resolve(directory, entry.name);
      if (entry.isDirectory()) await visit(path);
      else if (entry.isFile()) {
        const resolved = await realpath(path), name = relative(root, resolved);
        if (name.startsWith(`..${sep}`) || name === ".." || name.startsWith(sep)) continue;
        if (!/\.(pdf|docx?|pptx?|xlsx?|md|markdown|html?|png|jpe?g|webp|tiff?|txt)$/i.test(name)) continue;
        const size = (await stat(resolved)).size;
        total += size;
        if (result.length >= 100 || size > limit || total > 64 * 1024 * 1024) throw new HttpError(413, "Connector batch exceeds its limits");
        result.push({ id: name.split(sep).join("/"), filename: entry.name, bytes: await readFile(resolved) });
      }
    }
  }
  await visit(root);
  return result.sort((a, b) => a.id.localeCompare(b.id));
}
export async function syncConnector(caller: EpistemeCaller, sourceId: string) {
  const key = JSON.stringify([caller.domainId, sourceId]);
  const previous = synchronizations.get(key) ?? Promise.resolve();
  const current = previous.catch(() => undefined).then(() => syncOwnedConnector(caller, sourceId));
  synchronizations.set(key, current);
  try { return await current; }
  finally { if (synchronizations.get(key) === current) synchronizations.delete(key); }
}

async function syncOwnedConnector(caller: EpistemeCaller, sourceId: string) {
  const source = (await queryKnowledge(caller, "source", { field: "id", operator: "=", value: sourceId }))[0];
  if (!source || source.owner_id !== caller.userId || source.state !== "active") throw new HttpError(404, "Active source unavailable");
  const configuration = configured().find(item => item.id === source.connector_id);
  if (!configuration) throw new HttpError(404, "Connector is no longer configured");
  const current = await queryKnowledge(caller, "source_item", { field: "source_id", operator: "=", value: sourceId });
  const results = [];
  for (const item of await files(configuration)) {
    const hash = createHash("sha256").update(item.bytes).digest("hex");
    const previous = current.find(row => row.external_id === item.id);
    if (previous?.content_hash === hash) { results.push({ external_id: item.id, state: "unchanged" }); continue; }
    const identity = createHash("sha256").update(JSON.stringify([sourceId, item.id, hash])).digest("hex");
    try {
      const document = previous && (await queryKnowledge(caller, "document", { field: "id", operator: "=", value: previous.document_id }))[0];
      if (previous && !document) throw new HttpError(404, "Previously synced document is unavailable");
      const result = await uploadKnowledge(caller, item.bytes, item.filename, {
        space_id: source.space_id, title: document?.title ?? item.filename, document_id: previous?.document_id,
        independent_document: !previous,
        document_type: document?.document_type, owner_id: document?.owner_id ?? caller.userId,
        effective_from: document?.effective_from, effective_to: document?.effective_to, review_at: document?.review_at,
        labels: document?.labels ? JSON.parse(String(document.labels)) : [], activate: true,
      }, `connector:${identity}`);
      await knowledgeAction(caller, "save-source-item", { space_id: source.space_id, source_id: sourceId, external_id: item.id,
        document_id: result.document_id, version_id: result.version_id }, `connector-item:${identity}`);
      results.push({ external_id: item.id, state: "synced", document_id: result.document_id, version_id: result.version_id });
    } catch (error) {
      results.push({ external_id: item.id, state: "failed", error: error instanceof Error ? error.message : "Sync failed" });
    }
  }
  return results;
}
