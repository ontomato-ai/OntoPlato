import assert from "node:assert/strict";
import test from "node:test";
import {
  ARTIFACT_CHART_SKILLS,
  ARTIFACT_MARKDOWN_PROMPT,
} from "./agent-artifact-markdown";
import {
  ONTOPLATO_SKILL_CALLBACKS,
  PLATFORM_SKILL_PROVIDER,
  ontoplatoSkillConfigSchema,
  platformSkillRef,
} from "./agent-runtime-skills";
import { nonChartViewWidgetSchema } from "./object-views";

test("platformSkillRef uses the unified platform provider namespace", () => {
  assert.equal(PLATFORM_SKILL_PROVIDER, "platform");
  assert.deepEqual(platformSkillRef("ontoplato-chart"), {
    namespace: { kind: "provider", provider: "platform" },
    name: "ontoplato-chart",
  });
  assert.deepEqual(ARTIFACT_CHART_SKILLS, [platformSkillRef("ontoplato-chart")]);
  assert.match(ARTIFACT_MARKDOWN_PROMPT, /ontoplato-chart/);
});

test("ontoplatoSkillConfigSchema applies defaults and enforces strict callback, scope, and shortcut rules", () => {
  assert.deepEqual(ontoplatoSkillConfigSchema.parse({}), {
    callbacks: [],
    selectionScope: "all",
    shortcuts: [],
  });
  assert.deepEqual(
    ontoplatoSkillConfigSchema.parse({
      callbacks: [...ONTOPLATO_SKILL_CALLBACKS],
      selectionScope: "system-only",
    }),
    {
      callbacks: ["retrieval", "retrieval-session", "knowledge-submit", "governance", "page-control", "diagnosis-evidence"],
      selectionScope: "system-only",
      shortcuts: [],
    },
  );
  const withShortcut = ontoplatoSkillConfigSchema.parse({
    shortcuts: [
      {
        id: "create-ppt",
        label: {
          en: "Create PPT",
          "zh-CN": "制作 PPT",
          "zh-TW": "製作 PPT",
          ja: "PPT を作成",
          de: "PPT erstellen",
          fr: "Créer un PPT",
          it: "Crea PPT",
          ar: "إنشاء PPT",
        },
        prompt: {
          en: "Create a PPT",
          "zh-CN": "制作 PPT",
          "zh-TW": "製作 PPT",
          ja: "PPT を作成",
          de: "PPT erstellen",
          fr: "Créer un PPT",
          it: "Crea PPT",
          ar: "إنشاء PPT",
        },
        promptWithLatestReport: {
          en: "Use {{latestReportPath}}",
          "zh-CN": "基于 {{latestReportPath}}",
          "zh-TW": "基於 {{latestReportPath}}",
          ja: "{{latestReportPath}} を基に",
          de: "Basierend auf {{latestReportPath}}",
          fr: "À partir de {{latestReportPath}}",
          it: "Basandosi su {{latestReportPath}}",
          ar: "بناءً على {{latestReportPath}}",
        },
      },
    ],
  });
  assert.equal(withShortcut.shortcuts.length, 1);
  assert.equal(withShortcut.shortcuts[0]?.id, "create-ppt");
  assert.throws(() =>
    ontoplatoSkillConfigSchema.parse({
      shortcuts: [withShortcut.shortcuts[0], withShortcut.shortcuts[0]],
    }),
  );
  assert.throws(() => ontoplatoSkillConfigSchema.parse({ callbacks: ["unknown-callback"] }));
  assert.throws(() => ontoplatoSkillConfigSchema.parse({ selectionScope: "domain-only" }));
  assert.throws(() => ontoplatoSkillConfigSchema.parse({ extraField: true }));
});

test("object view default skillId points to ontoplato-chart", () => {
  const widget = nonChartViewWidgetSchema.parse({
    id: "w1",
    kind: "text",
    title: "Summary",
    span: 12,
  });
  assert.equal(widget.skillId, "ontoplato-chart");
});
