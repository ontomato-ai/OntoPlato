import assert from "node:assert/strict";
import test from "node:test";
import {
  ARTIFACT_CHART_SKILLS,
  ARTIFACT_MARKDOWN_PROMPT,
} from "./agent-artifact-markdown";
import {
  ONTOPLATO_SKILL_CALLBACKS,
  PLATFORM_SKILL_PROVIDER,
  SKILL_PACKAGE_MAX_BYTES,
  decodeSkillFileBytes,
  decodeSkillFileUtf8,
  encodeSkillFileBytes,
  encodeSkillFileUtf8,
  ontoplatoSkillConfigSchema,
  platformSkillRef,
  runtimeRegisterSkillRequestSchema,
  skillFileBase64ByteLength,
} from "./agent-runtime-skills";
import { domainSkillDefinitionSchema } from "./skills";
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

test("skill file Base64 contracts validate canonical encoding, decoded raw byte limits, and forbid encoding fields", () => {
  const sampleBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0xff]);
  const encoded = encodeSkillFileBytes(sampleBytes);
  assert.equal(skillFileBase64ByteLength(encoded), sampleBytes.byteLength);
  assert.deepEqual(decodeSkillFileBytes(encoded), sampleBytes);
  assert.equal(decodeSkillFileUtf8(encoded), null);

  assert.equal(skillFileBase64ByteLength(""), 0);
  assert.equal(skillFileBase64ByteLength("not base64!"), null);
  assert.equal(skillFileBase64ByteLength("AB=="), null); // non-zero trailing bits
  assert.equal(skillFileBase64ByteLength("AAAA\n"), null); // whitespace disallowed

  const skillMd = encodeSkillFileUtf8("---\nname: report-skill\ndescription: Binary assets\n---\n# Report\n");
  assert.equal(decodeSkillFileUtf8(skillMd), "---\nname: report-skill\ndescription: Binary assets\n---\n# Report\n");

  // 16 MiB raw binary file becomes ~21.3 MiB Base64 (> 20 MiB string length) and must pass both schemas.
  const sixteenMiB = new Uint8Array(16 * 1024 * 1024);
  sixteenMiB[0] = 0x50;
  const encoded16MiB = encodeSkillFileBytes(sixteenMiB);
  assert.ok(encoded16MiB.length > SKILL_PACKAGE_MAX_BYTES);

  assert.doesNotThrow(() =>
    domainSkillDefinitionSchema.parse({
      files: [
        { path: "SKILL.md", content: skillMd },
        { path: "templates/report.docx", content: encoded16MiB },
      ],
    }),
  );
  assert.doesNotThrow(() =>
    runtimeRegisterSkillRequestSchema.parse({
      skill: platformSkillRef("report-skill"),
      files: [
        { path: "SKILL.md", content: skillMd },
        { path: "templates/report.docx", content: encoded16MiB },
      ],
    }),
  );

  // Exceeding 20 MiB raw decoded bytes must fail both schemas.
  const over20MiB = encodeSkillFileBytes(new Uint8Array(SKILL_PACKAGE_MAX_BYTES));
  assert.throws(() =>
    domainSkillDefinitionSchema.parse({
      files: [
        { path: "SKILL.md", content: skillMd },
        { path: "templates/too-big.bin", content: over20MiB },
      ],
    }),
  );
  assert.throws(() =>
    runtimeRegisterSkillRequestSchema.parse({
      skill: platformSkillRef("report-skill"),
      files: [
        { path: "SKILL.md", content: skillMd },
        { path: "templates/too-big.bin", content: over20MiB },
      ],
    }),
  );

  // Extra `encoding` field must be rejected.
  assert.throws(() =>
    domainSkillDefinitionSchema.parse({
      files: [{ path: "SKILL.md", content: skillMd, encoding: "base64" }],
    }),
  );
  assert.throws(() =>
    runtimeRegisterSkillRequestSchema.parse({
      skill: platformSkillRef("report-skill"),
      files: [{ path: "SKILL.md", content: skillMd, encoding: "base64" }],
    }),
  );
});
