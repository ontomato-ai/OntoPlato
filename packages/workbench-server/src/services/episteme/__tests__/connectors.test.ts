import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createHash } from "node:crypto";

vi.mock("../service", () => ({ knowledgeAction: vi.fn(), queryKnowledge: vi.fn(), uploadKnowledge: vi.fn() }));
import { knowledgeAction, queryKnowledge, uploadKnowledge, type EpistemeCaller } from "../service";
import { connectorOptions, syncConnector } from "../connectors";

const caller = { domainId: "domain", userId: "owner" } as EpistemeCaller;
const source = { id: "source", connector_id: "wiki", space_id: "space", owner_id: "owner", state: "active" };
beforeEach(() => {
  vi.resetAllMocks();
  vi.stubEnv("EPISTEME_CONNECTORS", JSON.stringify([{ id: "wiki", kind: "confluence", url: "https://wiki.example.com/wiki", page_ids: ["42"], authorization_env: "EPISTEME_CONNECTOR_WIKI" }]));
  vi.stubEnv("EPISTEME_CONNECTOR_WIKI", "Bearer synthetic-test-token");
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind) => kind === "source" ? [source] : []);
  vi.mocked(uploadKnowledge).mockResolvedValue({ document_id: "document", version_id: "version" });
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => new Response(JSON.stringify({ id: "42", title: "Inspection", body: { storage: { value: "<p>Inspect weekly.</p>" } } }), { headers: { "content-type": "application/json" } })));
});
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

it("imports a collaborative page through ordinary ingestion without exposing connector credentials", async () => {
  expect(connectorOptions()).toEqual([{ id: "wiki", kind: "confluence" }]);
  expect(await syncConnector(caller, "source")).toEqual([expect.objectContaining({ external_id: "42", state: "synced" })]);
  expect(fetch).toHaveBeenCalledWith("https://wiki.example.com/wiki/rest/api/content/42?expand=body.storage", expect.objectContaining({ redirect: "error" }));
  const [, bytes, filename, metadata] = vi.mocked(uploadKnowledge).mock.calls[0];
  expect(Buffer.from(bytes).toString()).toContain("<p>Inspect weekly.</p>");
  expect(filename).toBe("confluence-42.html");
  expect(metadata).toMatchObject({ space_id: "space", independent_document: true });
  expect(JSON.stringify(vi.mocked(knowledgeAction).mock.calls)).not.toContain("synthetic-test-token");
});

it("serializes concurrent syncs and skips a page already stored by the first sync", async () => {
  let stored: Record<string, unknown> | undefined;
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind) => kind === "source" ? [source] : stored ? [stored] : []);
  vi.mocked(knowledgeAction).mockImplementation(async (_, __, payload) => {
    const bytes = vi.mocked(uploadKnowledge).mock.calls[0][1];
    stored = { ...payload, content_hash: createHash("sha256").update(bytes).digest("hex") };
    return {};
  });
  const [first, second] = await Promise.all([syncConnector(caller, "source"), syncConnector(caller, "source")]);
  expect(first[0].state).toBe("synced");
  expect(second[0].state).toBe("unchanged");
  expect(uploadKnowledge).toHaveBeenCalledTimes(1);
});

it("refuses an unowned source before requesting an external page", async () => {
  await expect(syncConnector({ ...caller, userId: "reader" }, "source")).rejects.toMatchObject({ status: 404 });
  expect(fetch).not.toHaveBeenCalled();
});

it("does not bind an item when ingestion fails", async () => {
  vi.mocked(uploadKnowledge).mockRejectedValue(new Error("Ingestion incomplete"));
  expect(await syncConnector(caller, "source")).toEqual([expect.objectContaining({ state: "failed" })]);
  expect(knowledgeAction).not.toHaveBeenCalled();
});

it("keeps the original document and governance metadata when a collaborative page changes", async () => {
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind) => kind === "source" ? [source]
    : kind === "source_item" ? [{ external_id: "42", document_id: "existing", content_hash: "old" }]
    : kind === "document" ? [{ id: "existing", title: "Reviewed title", document_type: "procedure", owner_id: "owner", labels: '["public"]', review_at: "2027-01-01" }] : []);
  await syncConnector(caller, "source");
  expect(uploadKnowledge).toHaveBeenCalledWith(caller, expect.any(Buffer), "confluence-42.html", expect.objectContaining({
    document_id: "existing", independent_document: false, title: "Reviewed title", document_type: "procedure", labels: ["public"], review_at: "2027-01-01",
  }), expect.any(String));
});
