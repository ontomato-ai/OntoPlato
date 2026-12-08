import { expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";
import { knowledgeHealth, readKnowledgeHealth } from "../governance";
import { epistemePost, queryKnowledge } from "../service";

vi.mock("../service", () => ({ epistemePost: vi.fn(), queryKnowledge: vi.fn() }));

it("finds issues only in the supplied authorized scope and does not treat old claims as current conflicts", () => {
  const report = knowledgeHealth({
    documents: [{ id: "d1", title: "Guide", state: "active", current_version_id: "v2", current_parse_revision: 1, owner_id: "reader", review_at: "2025-01-01" }],
    versions: [], passages: [{ id: "current", document_id: "d1", version_id: "v2", parse_revision: 1 }],
    mentions: [{ document_id: "d1", passage_id: "current", state: "confirmed" }],
    assertions: [{ id: "a", document_id: "d1", passage_id: "old", subject_class: "P", subject_id: "1", predicate: "interval", value_json: "7", state: "applied", evidence_state: "changed" },
      { id: "b", document_id: "d1", passage_id: "current", subject_class: "P", subject_id: "1", predicate: "interval", value_json: "14", state: "confirmed" }],
    qa: [{ question: "Missing rule", state: "unanswered" }, { question: "missing rule", state: "unanswered" }],
  });
  expect(report.metrics).toMatchObject({ coverage: 1, freshness: 0, conflicts: 0, unanswered: 1 });
  expect(report.issues.map(row => row.kind)).toEqual(["expired", "unsupported"]);
  expect(report.gaps).toEqual([{ question: "missing rule", count: 2 }]);
});

it("keeps restricted documents and workbench QA out of an agent health report", async () => {
  vi.mocked(epistemePost).mockImplementation(async (_, path, input) => {
    if (path === "egress" && (input as { document_id: string }).document_id === "restricted") throw new HttpError(403, "Restricted");
    return { objectKnowledge: true, qa: true };
  });
  vi.mocked(queryKnowledge).mockImplementation(async (_, kind) => {
    if (kind === "document") return [{ id: "public", title: "Public reference" }, { id: "restricted", title: "Restricted reference" }];
    return [];
  });
  const caller = { domainId: "domain", userId: "reader", credentials: {} };
  const report = await readKnowledgeHealth(caller, "space", "external");
  expect(report.metrics.documents).toBe(1);
  expect(report.issues.every(row => row.documentId === "public")).toBe(true);
  expect(queryKnowledge).not.toHaveBeenCalledWith(caller, "qa", expect.anything());
});
