import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "node:test";

const enterprise = resolve(import.meta.dirname, "..");
const publicRoot = resolve(enterprise, "../ontomato");
const promptRoot = "src/main/resources/ontology-prompts";
const entries = [
  "data-retrieval/system.md",
  "generation/abc_program_describer.md",
  "generation/metric_view_maker.md",
];
const placeholders = (text) => [...text.matchAll(/\{\{[A-Za-z_][A-Za-z0-9_]*\}\}/g)].map(([value]) => value).sort();
const code = (text) => [...text.matchAll(/```python\r?\n([\s\S]*?)```/g)].map((match) => match[1]);

for (const entry of entries) {
  test(`Chinese ${entry} keeps the public template contract`, () => {
    const english = readFileSync(resolve(publicRoot, "packages/data-engine-core", promptRoot, "en", entry), "utf8");
    const chinese = readFileSync(resolve(enterprise, "packages/data-engine-enterprise", promptRoot, "zh", entry), "utf8");
    assert.deepEqual(placeholders(chinese), placeholders(english), "Template placeholders must stay aligned");
    assert.deepEqual(code(chinese), code(english), "Protocol examples must stay byte-identical");
  });
}
