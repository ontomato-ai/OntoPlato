import { expect, it } from "vitest";
import { checkedSentences } from "../answer";

it("discards a sentence if any of its evidence indices do not resolve to supplied sources", () => {
  const citation = { kind: "passage" as const, id: "v2-rule", title: "Inspection policy", href: "#/episteme?passageId=v2-rule" };
  expect(checkedSentences({ sentences: [
    { text: "Inspect every 14 days.", evidence: [0, 0] },
    { text: "Schedule two reviewers.", evidence: [0, 4] },
  ] }, [{ citation, content: "Inspect every 14 days." }])).toEqual([
    { text: "Inspect every 14 days.", citations: [citation] },
  ]);
});
