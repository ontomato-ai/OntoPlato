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

it("exports all four reviewed capability kinds with their exact provenance", async () => {
  const { exportCapabilityProposal } = await import("../proposals");
  for (const kind of ["definition", "metric", "workflow", "skill"]) {
    vi.mocked(queryKnowledge).mockResolvedValue([{ id: "proposal", space_id: "space", kind, state: "confirmed", reviewed_by: "reviewer",
      title: "Inspection rule", details_json: JSON.stringify({ name: "inspection", description: "Inspection rule", content: "Over 30 days is overdue" }),
      sources_json: JSON.stringify([{ document_id: "d1", version_id: "v1", passage_id: "p1" }]) }]);
    vi.mocked(epistemePost).mockResolvedValue([{ id: "p1" }]);
    expect(await exportCapabilityProposal(caller, "space", "proposal")).toMatchObject({ kind, status: "REVIEWED_PROPOSAL", reviewedBy: "reviewer",
      sources: [{ document_id: "d1", version_id: "v1", passage_id: "p1" }] });
  }
});

it("refuses unreviewed, cross-space and withdrawn-evidence capability handoffs", async () => {
  const { exportCapabilityProposal } = await import("../proposals");
  const proposal = { space_id: "space", kind: "skill", state: "proposed", sources_json: JSON.stringify([{ document_id: "d1", version_id: "v1", passage_id: "p1" }]) };
  vi.mocked(queryKnowledge).mockResolvedValue([proposal]);
  await expect(exportCapabilityProposal(caller, "space", "proposal")).rejects.toMatchObject({ status: 404 });
  proposal.state = "confirmed";
  await expect(exportCapabilityProposal(caller, "another-space", "proposal")).rejects.toMatchObject({ status: 404 });
  vi.mocked(epistemePost).mockResolvedValue([]);
  await expect(exportCapabilityProposal(caller, "space", "proposal")).rejects.toMatchObject({ status: 409 });
});

it("orders a cold-start batch by dependencies and preserves one shared batch identity", async () => {
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind, condition: any) => kind === "document" ? [
    { id: "d1", state: "active", space_id: "space", current_version_id: "v1", current_parse_revision: 1 },
    { id: "d2", state: "active", space_id: "space", current_version_id: "v2", current_parse_revision: 1 },
  ] : kind === "passage" ? evidence.filter(row => row.document_id === (condition.value === "v1" ? "d1" : "d2")).map(row => ({ ...row, parse_revision: 1 })) : []);
  vi.mocked(completeKnowledgeJson).mockResolvedValue({ proposals: [
    { kind: "relationship", title: "Assigned site", details: { name: "assigned_site", description: "Site assignment", closest_existing: "none", reuse_reason: "Empty business model", class_name: "equipment", from_field: "site_id", to_class: "site", to_field: "id" }, evidence: [0, 1] },
    { kind: "property", title: "Site ID", details: { name: "site_id", description: "Site identifier", closest_existing: "none", reuse_reason: "Empty business model", class_name: "equipment", value_type: "varchar" }, evidence: [0, 1] },
    ...["equipment", "site"].map(name => ({ kind: "type", title: name, details: { name, description: name, closest_existing: "none", reuse_reason: "Empty business model" }, evidence: [0, 1] })),
  ] });
  vi.mocked(epistemePost).mockImplementation(async (_, operation) => operation === "object-types" ? [] : operation === "revalidate" ? evidence : undefined as never);
  await generateKnowledgeProposals(caller, { space_id: "space", kind: "bootstrap", document_ids: ["d1", "d2"], query: "Bootstrap equipment and sites" });
  const writes = vi.mocked(knowledgeAction).mock.calls.map(call => call[2]);
  expect(writes.map(row => row.kind)).toEqual(["type", "type", "property", "relationship"]);
  expect(new Set(writes.map(row => (row.details as any).batch_id)).size).toBe(1);
  expect(writes.every(row => (row.details as any).mode === "bootstrap")).toBe(true);
});
