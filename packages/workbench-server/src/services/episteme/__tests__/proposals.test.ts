import { beforeEach, expect, it, vi } from "vitest";

vi.mock("../answer", () => ({ completeKnowledgeJson: vi.fn() }));
vi.mock("../service", () => ({ configuration: vi.fn(), epistemePost: vi.fn(), knowledgeAction: vi.fn(), queryKnowledge: vi.fn(), searchKnowledgeService: vi.fn() }));
import { completeKnowledgeJson } from "../answer";
import { configuration, epistemePost, knowledgeAction, queryKnowledge, searchKnowledgeService, type EpistemeCaller } from "../service";
import { generateKnowledgeProposals } from "../proposals";

const caller = {} as EpistemeCaller;
const evidence = [{ id: "p1", document_id: "d1", text: "Inspection checkpoints have independent identities." },
  { id: "p2", document_id: "d2", text: "Checkpoints differ from equipment assets." }];
const valid = { proposals: [{ kind: "type", title: "Checkpoint", details: {
  name: "inspection_checkpoint", description: "A physical inspection point", closest_existing: "Asset", reuse_reason: "An inspection point need not be equipment",
}, evidence: [0, 1] }] };

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(configuration).mockResolvedValue({ actions: { "save-proposal": "save", "apply-schema-proposal": "apply" } } as never);
  vi.mocked(searchKnowledgeService).mockResolvedValue(evidence);
  vi.mocked(queryKnowledge).mockResolvedValue([]);
  vi.mocked(epistemePost).mockImplementation(async (_, operation) => operation === "object-types" ? [{ name: "Asset", primaryKey: "id" }]
    : operation === "revalidate" ? evidence : undefined as never);
  vi.mocked(knowledgeAction).mockResolvedValue({ id: "proposal" });
});

it("repairs incomplete model proposals before attempting an admitted write", async () => {
  vi.mocked(completeKnowledgeJson).mockResolvedValueOnce({ proposals: [{ ...valid.proposals[0], details: { name: "inspection_checkpoint" } }] })
    .mockResolvedValueOnce(valid);
  expect(await generateKnowledgeProposals(caller, { space_id: "space", kind: "schema", query: "Inspection checkpoints" })).toEqual([{ id: "proposal" }]);
  expect(knowledgeAction).toHaveBeenCalledWith(caller, "save-proposal", expect.objectContaining({ details: valid.proposals[0].details }), expect.any(String));
});

it("reports invalid model output as a dependency failure without persisting incomplete proposals", async () => {
  vi.mocked(completeKnowledgeJson).mockResolvedValue({ proposals: [{ ...valid.proposals[0], details: {} }] });
  await expect(generateKnowledgeProposals(caller, { space_id: "space", kind: "schema", query: "Inspection checkpoints" }))
    .rejects.toMatchObject({ status: 502 });
  expect(knowledgeAction).not.toHaveBeenCalled();
});

it("does not save a generated proposal after its source was withdrawn during model generation", async () => {
  vi.mocked(completeKnowledgeJson).mockResolvedValue(valid);
  vi.mocked(epistemePost).mockImplementation(async (_, operation) => operation === "object-types" ? [{ name: "Asset", primaryKey: "id" }]
    : operation === "revalidate" ? [evidence[0]] : undefined as never);
  expect(await generateKnowledgeProposals(caller, { space_id: "space", kind: "schema", query: "Inspection checkpoints" })).toEqual([]);
  expect(knowledgeAction).not.toHaveBeenCalled();
});
