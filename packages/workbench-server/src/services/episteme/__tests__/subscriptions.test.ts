import { beforeEach, expect, it, vi } from "vitest";

vi.mock("../definition-scope", () => ({ resolveKnowledgeDefinitionScope: vi.fn() }));
vi.mock("../service", () => ({ epistemePost: vi.fn(), queryKnowledge: vi.fn() }));
import { resolveKnowledgeDefinitionScope } from "../definition-scope";
import { epistemePost, queryKnowledge, type EpistemeCaller } from "../service";
import { listKnowledgeNotifications } from "../subscriptions";

const caller = { userId: "user" } as EpistemeCaller;
const change = { id: "change", document_id: "doc", version_id: "v1", kind: "publish", created_at: "2026-01-02T00:00:00Z", object_refs_json: JSON.stringify([{ class_name: "Asset", object_id: "a" }]) };
beforeEach(() => { vi.resetAllMocks(); });

it("only returns changes in the current Definition scope and marks receipts", async () => {
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind) => kind === "subscription" ? [
    { id: "sub", title: "Assets", state: "active", created_by: "user", created_at: "2026-01-01T00:00:00Z", scope_json: JSON.stringify({ kind: "definition", definition_id: "definition" }) },
  ] : kind === "change" ? [change] : [{ subscription_id: "sub", change_id: "change" }]);
  vi.mocked(resolveKnowledgeDefinitionScope).mockResolvedValue({ objects: [{ className: "Asset", objectId: "a" }] } as never);
  expect(await listKnowledgeNotifications(caller, "space")).toEqual([expect.objectContaining({ change_id: "change", read: true })]);
  vi.mocked(resolveKnowledgeDefinitionScope).mockRejectedValue(new Error("Access revoked"));
  expect(await listKnowledgeNotifications(caller, "space")).toEqual([]);
});

it("does not return old events or events for an object whose access is revoked", async () => {
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind) => kind === "subscription" ? [
    { id: "sub", state: "active", created_by: "user", created_at: "2026-01-03T00:00:00Z", scope_json: JSON.stringify({ kind: "object", class_name: "Asset", object_id: "a" }) },
  ] : kind === "change" ? [change] : []);
  expect(await listKnowledgeNotifications(caller, "space")).toEqual([]);
  vi.mocked(epistemePost).mockRejectedValue(new Error("Access revoked"));
  expect(await listKnowledgeNotifications(caller, "space")).toEqual([]);
});
