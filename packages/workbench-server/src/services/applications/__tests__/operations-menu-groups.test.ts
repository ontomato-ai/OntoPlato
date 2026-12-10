import { expect, it } from "vitest";
import { isFrameConversationEntry } from "@ontomato/contracts/product-panels";
import { workbenchApplications } from "../builtins";

/**
 * The conversation shell lists Quality diagnosis pages in declaration order and starts a group heading whenever the
 * group changes, while catalogue menus order groups by `sort`: a page declared out of place splits or reorders a group.
 */
it("lists Quality diagnosis pages under find issues, find the cause and verify fixes in that order", () => {
  const declaration = workbenchApplications.find(app => app.id === "operations")!.declaration;
  const sections: { group: string | undefined; pages: string[] }[] = [];
  for (const use of declaration.panelUses!) {
    if (isFrameConversationEntry(use) || use.inMenu === false) continue;
    if (sections.at(-1)?.group !== use.groupKey) sections.push({ group: use.groupKey, pages: [] });
    sections.at(-1)!.pages.push(use.id);
  }

  expect(sections).toEqual([
    { group: "find-issues", pages: ["user-feedback", "ops-autotest-results"] },
    { group: "find-cause", pages: ["ops-turn-evidence", "ops-knowledge", "ops-live-logs", "ops-dsl-console"] },
    { group: "verify-fixes", pages: ["ops-autotest-cases", "ops-test-run"] },
  ]);
  expect([...declaration.groups].sort((left, right) => left.sort - right.sort).map(group => group.key))
    .toEqual(sections.map(section => section.group));
});
