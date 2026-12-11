import { expect, it } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { skillRegistryManager } from "../../../core/skills/registry/manager";
import { APP_BUILDER_SKILL, appBuilderSkills } from "../definition";

it("gives the app-builder system agent every platform skill in the catalogue, without a list of its own", async () => {
  expect(APP_BUILDER_SKILL).toEqual(platformSkillRef("ontoplato-app-builder"));
  for (const locale of ["en", "zh-CN"]) {
    const catalogue = (await skillRegistryManager.publicSkills(locale)).map(meta => meta.id);
    expect(catalogue).toEqual(expect.arrayContaining([
      "ontoplato-app-builder", "ontoplato-capability-builder", "ontoplato-query", "ontoplato-page-operator",
    ]));
    expect(await appBuilderSkills(locale)).toEqual(catalogue.map(name => platformSkillRef(name)));
  }
});
