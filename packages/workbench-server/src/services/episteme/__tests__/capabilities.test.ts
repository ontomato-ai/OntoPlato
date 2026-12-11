import { afterEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ epistemePost: vi.fn(), knowledgeAction: vi.fn(), queryKnowledge: vi.fn(), searchKnowledgeService: vi.fn(), uploadKnowledge: vi.fn() }));
vi.mock("../service", () => mocks);
vi.mock("../answer", () => ({ answerKnowledge: vi.fn() }));
vi.mock("../governance", () => ({ readKnowledgeHealth: vi.fn() }));
import { knowledgeCapabilities } from "../capabilities";

const caller = { domainId: "domain", userId: "reader", credentials: {} } as any;
afterEach(() => { vi.resetAllMocks(); });

it("returns a document with only its readable current-version passage directory", async () => {
  const document = { id: "doc-1", current_version_id: "version-2", current_parse_revision: 3 };
  const currentVersion = { id: "version-2", document_id: "doc-1", version_no: 2 };
  mocks.queryKnowledge.mockImplementation(async (_caller: unknown, kind: string) => {
    if (kind === "document") return [document];
    if (kind === "version") return [currentVersion];
    if (kind === "passage") return [
      { id: "current", document_id: "doc-1", version_id: "version-2", parse_revision: 3 },
      { id: "old-parse", document_id: "doc-1", version_id: "version-2", parse_revision: 2 },
      { id: "old-version", document_id: "doc-1", version_id: "version-1", parse_revision: 1 },
    ];
    return [];
  });
  const capability = knowledgeCapabilities(caller, { document: true }, {}).find(item => item.name === "get_document")!;

  await expect(capability.execute({ id: "doc-1" })).resolves.toEqual({
    document, version: currentVersion,
    passages: [{ id: "current", document_id: "doc-1", version_id: "version-2", parse_revision: 3 }],
  });
});

it("checks document export before returning its passage directory to an external caller", async () => {
  mocks.queryKnowledge.mockImplementation(async (_caller: unknown, kind: string) => kind === "document"
    ? [{ id: "doc-1", current_version_id: null, current_parse_revision: null }] : []);
  const capability = knowledgeCapabilities(caller, { document: true }, {}).find(item => item.name === "get_document")!;
  mocks.epistemePost.mockRejectedValue(new Error("egress forbidden"));

  await expect(capability.execute({ id: "doc-1" })).rejects.toThrow("egress forbidden");
  expect(mocks.epistemePost).toHaveBeenCalledWith(caller, "egress", { document_id: "doc-1", destination: "external" });
});

it("returns a current passage with only authorized adjacent passages and source location", async () => {
  const document = { id: "doc-1", title: "Guide", state: "active", current_version_id: "version-2", current_parse_revision: 3 };
  const currentPassage = { id: "p2", document_id: "doc-1", space_id: "space", version_id: "version-2", parse_revision: 3, ordinal: 2, location: { page: 2 } };
  mocks.queryKnowledge.mockImplementation(async (_caller: unknown, kind: string, condition: any) => {
    if (kind === "passage" && condition.field === "id") return [currentPassage];
    if (kind === "document") return [document];
    if (kind === "passage") return [
      { id: "p1", ordinal: 1, version_id: "version-2", parse_revision: 3 },
      currentPassage,
      { id: "p3", ordinal: 3, version_id: "version-2", parse_revision: 3 },
      { id: "old", ordinal: 2, version_id: "version-2", parse_revision: 2 },
    ];
    return [];
  });
  mocks.epistemePost.mockResolvedValue([{ id: "p2" }, { id: "p1" }]);
  const capability = knowledgeCapabilities(caller, { passage: true }, {}).find(item => item.name === "get_passage")!;

  await expect(capability.execute({ id: "p2" })).resolves.toEqual({
    passage: currentPassage,
    document: { id: "doc-1", title: "Guide" },
    context: { previous: { id: "p1", ordinal: 1, version_id: "version-2", parse_revision: 3 }, next: null },
  });
});
