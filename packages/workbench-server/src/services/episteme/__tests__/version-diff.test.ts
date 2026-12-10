import { expect, it } from "vitest";
import { compareKnowledgeVersions } from "../version-diff";

it("does not collapse duplicate paragraphs while detecting added and deleted evidence", () => {
  const before = [{ id: "1", text: "Same", ordinal: 0 }, { id: "2", text: "Same", ordinal: 1 }, { id: "3", text: "Removed", ordinal: 2 }];
  const after = [{ id: "4", text: "Same", ordinal: 0 }, { id: "5", text: "Different", ordinal: 1 }];
  const changes = compareKnowledgeVersions(before, after);
  expect(changes.map(change => change.kind)).toEqual(["unchanged", "modified", "deleted"]);
  expect(changes[1].before?.id).toBe("2");
  expect(before[1].text).toBe("Same");
});

it("retains unchanged evidence when an earlier paragraph is inserted", () => {
  const before = [{ id: "1", text: "Original", ordinal: 0 }];
  const after = [{ id: "2", text: "Inserted", ordinal: 0 }, { id: "3", text: "Original", ordinal: 1 }];
  expect(compareKnowledgeVersions(before, after).map(change => change.kind)).toEqual(["added", "unchanged"]);
});
