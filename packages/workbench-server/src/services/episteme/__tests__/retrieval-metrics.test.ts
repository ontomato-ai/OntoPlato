import { expect, it } from "vitest";
import { evidenceOutcome } from "../retrieval-metrics";

it("distinguishes missing retrieval from a retrieved source that was not cited", () => {
  expect(evidenceOutcome(["policy"], ["other"], ["other"], "answered", "all")).toMatchObject({ passed: false, failureStage: "retrieval" });
  expect(evidenceOutcome(["policy"], ["policy", "other"], ["other"], "answered", "all"))
    .toMatchObject({ passed: false, retrievalMatched: true, citationMatched: false, failureStage: "citation", answerCorrect: null });
});

it("accepts explicitly equivalent sources without weakening strict evaluations", () => {
  const expected = ["policy", "handbook"];
  expect(evidenceOutcome(expected, ["handbook"], ["handbook"], "answered", "any").passed).toBe(true);
  expect(evidenceOutcome(expected, ["handbook"], ["handbook"], "answered", "all").passed).toBe(false);
  expect(evidenceOutcome(expected, ["policy"], [], "insufficient", "any").passed).toBe(false);
});

it("requires insufficient evidence for a no-answer case", () => {
  expect(evidenceOutcome([], [], [], "insufficient", "all").passed).toBe(true);
  expect(evidenceOutcome([], [], [], "answered", "all")).toMatchObject({ passed: false, failureStage: "answer" });
});
