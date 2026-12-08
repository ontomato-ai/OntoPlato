import { expect, it } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { APP_BUILDER, APP_BUILDER_SKILL } from "../definition";

it("declares the unified platform skill set for the app-builder system agent", () => {
  expect(APP_BUILDER_SKILL).toEqual(platformSkillRef("ontoplato-app-builder"));
  expect(APP_BUILDER.skills).toEqual([
    platformSkillRef("ontoplato-app-builder"),
    platformSkillRef("ontoplato-capability-builder"),
    platformSkillRef("ontoplato-query"),
    platformSkillRef("ontoplato-page-operator"),
  ]);
});
