import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";

// Run only against an explicitly selected local acceptance domain.
const base = process.env.EPISTEME_BASE_URL?.replace(/\/$/, "");
const token = process.env.EPISTEME_TOKEN;
if (!base || !token) throw new Error("Set EPISTEME_BASE_URL and EPISTEME_TOKEN for an isolated acceptance domain");
const prefix = randomUUID();
const headers = { tk: token };
async function json(path, body) {
  const response = await fetch(`${base}/api/episteme${path}`, {
    method: body ? "POST" : "GET", headers: { ...headers, "Content-Type": "application/json", "Idempotency-Key": randomUUID() },
    body: body ? JSON.stringify(body) : undefined,
  });
  const value = await response.json();
  assert(response.ok, `${path}: ${JSON.stringify(value)}`);
  return value;
}
const space = await json("/actions/save-space", { title: `Acceptance ${prefix}` });
async function upload(text, options = {}) {
  const form = new FormData();
  form.set("metadata", JSON.stringify({ space_id: space.id, title: "Version acceptance", document_type: "acceptance", ...options }));
  form.append("files", new Blob([text]), "acceptance.md");
  const response = await fetch(`${base}/api/episteme/upload?wait=true`, { method: "POST", headers: { ...headers, "Idempotency-Key": randomUUID() }, body: form });
  const value = await response.json();
  assert(response.ok, JSON.stringify(value));
  return value.results[0];
}
const draftText = `# Evidence ${prefix}\n\nInspect the equipment weekly.`;
const [first, concurrent] = await Promise.all([upload(draftText, { activate: false }), upload(draftText, { activate: false })]);
assert.equal(concurrent.version_id, first.version_id);
let detail = await json(`/documents/${first.document_id}`);
assert.equal(detail.document.state, "draft");
assert.equal(detail.versions.length, 1);
assert.equal(detail.versions[0].parse_revision, 1);
const originalEvidence = [detail.passages, detail.mentions, detail.assertions].map(rows => rows.map(row => row.id).sort());
const repeatedDraft = await upload(draftText, { activate: false });
assert.equal(repeatedDraft.version_id, first.version_id);
detail = await json(`/documents/${first.document_id}`);
assert.deepEqual([detail.passages, detail.mentions, detail.assertions].map(rows => rows.map(row => row.id).sort()), originalEvidence);
assert.equal((await json("/search", { space_id: space.id, query: prefix, mode: "keyword" })).length, 0);
assert((await json("/search", { space_id: space.id, query: "Evidence", mode: "keyword", state: "draft" })).length);
await json("/actions/publish", { document_id: first.document_id, version_id: first.version_id, revision: detail.document.revision });
const next = await upload(`# Evidence ${prefix}\n\nInspect the equipment daily.`, { document_id: first.document_id });
const replay = await upload(`# Evidence ${prefix}\n\nInspect the equipment daily.`, { document_id: first.document_id });
assert.equal(replay.version_id, next.version_id);
const changes = await json(`/documents/${first.document_id}/diff?from=${first.version_id}&to=${next.version_id}`);
assert(changes.some(change => change.kind === "modified"));
assert(changes.some(change => change.kind === "unchanged"));
for (const mode of ["keyword", "vector", "hybrid"]) {
  const hits = await json("/search", { space_id: space.id, query: "Inspect equipment", mode });
  assert(hits.length && hits.every(hit => hit.version_id === next.version_id));
}
detail = await json(`/documents/${first.document_id}`);
await json("/actions/update-document", { document_id: first.document_id, revision: detail.document.revision, effective_to: "2000-01-01T00:00:00Z" });
assert.equal((await json("/search", { space_id: space.id, query: prefix, mode: "keyword" })).length, 0);
detail = await json(`/documents/${first.document_id}`);
await json("/actions/offline", { document_id: first.document_id, revision: detail.document.revision });
assert.equal((await json(`/documents/${first.document_id}`)).document.state, "offline");
console.log(JSON.stringify({ passed: true, spaceId: space.id, documentId: first.document_id, checks: ["draft", "publish", "immutable versions", "concurrent and sequential draft deduplication", "paragraph diff", "keyword/vector/hybrid retrieval", "expiry", "offline"] }));
