import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const base = dirname(fileURLToPath(import.meta.url));

function readSource(name) {
  return readFileSync(join(base, "..", name), "utf8");
}

function cssRuleBody(css, selector) {
  const match = css.match(new RegExp(`${selector.replaceAll(".", "\\.")}\\s*\\{(?<body>[^}]*)\\}`, "s"));
  assert.ok(match?.groups?.body, `${selector} rule is missing`);
  return match.groups.body;
}

function cssDeclaration(ruleBody, property) {
  const match = ruleBody.match(new RegExp(`${property}:\\s*(?<value>[^;]+);`, "s"));
  assert.ok(match?.groups?.value, `${property} declaration is missing`);
  return match.groups.value.replaceAll(/\s+/g, "").trim();
}

test("shared card grid keeps empty tracks instead of stretching a few cards", () => {
  const gridCss = readSource("card-grid.css");
  const columns = cssDeclaration(cssRuleBody(gridCss, ".sdk-card-grid"), "grid-template-columns");

  assert.match(columns, /^repeat\(auto-fill,minmax\(min\(100%,.+\),1fr\)\)$/);
  assert.doesNotMatch(columns, /auto-fit/);
});

test("ObjectList and ScheduledTaskSummaryList consume the single shared card grid rule", () => {
  const consumers = [
    ["ObjectList.vue", "sdk-object-list-cards"],
    ["ScheduledTaskSummaryList.vue", "sdk-sts-cards"],
  ];

  for (const [name, containerClass] of consumers) {
    const source = readSource(name);
    assert.match(source, new RegExp(`class="[^"]*\\bsdk-card-grid\\b[^"]*\\b${containerClass}\\b`));
    assert.match(source, /<style[^>]+src="\.\/card-grid\.css"/);
    assert.equal(cssRuleBody(source, `.${containerClass}`).includes("grid-template-columns"), false);
  }
});
