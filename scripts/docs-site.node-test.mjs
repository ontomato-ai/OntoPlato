import assert from "node:assert/strict";
import { test } from "node:test";
import {
  markdownRoutePath,
  rewriteExternalMarkdownLinks,
  rewriteLinkTarget,
} from "../docs/.vitepress/site-utils.mjs";
import { validateManifest } from "./docs-site.mjs";

const docsRoot = "/repo/docs";
const sourcePath = "/repo/docs/zh/capabilities/actions-and-workflows.md";
const options = {
  sourcePath,
  docsRoot,
  repositoryRef: "a".repeat(40),
  repositoryUrl: "https://github.com/ontomato-ai/OntoPlato",
};

test("docs version manifest requires one latest root version and unique branches and paths", () => {
  const valid = {
    versions: [
      { label: "5.0", branch: "release/5.0", path: "/", latest: true },
      { label: "Next", branch: "develop", path: "/next/" },
    ],
  };
  assert.equal(validateManifest(valid), valid);
  assert.throws(() => validateManifest({ versions: [] }), /non-empty/);
  assert.throws(
    () =>
      validateManifest({
        versions: [
          { label: "5.0", branch: "release/5.0", path: "/", latest: true },
          { label: "Next", branch: "develop", path: "/next/", latest: true },
        ],
      }),
    /exactly one latest/,
  );
  assert.throws(
    () =>
      validateManifest({
        versions: [
          { label: "5.0", branch: "release/5.0", path: "/", latest: true },
          { label: "Copy", branch: "release/5.1", path: "/", },
        ],
      }),
    /duplicate docs version path/,
  );
});

test("markdown routes remove the Chinese locale prefix and turn README files into index pages", () => {
  assert.equal(markdownRoutePath("zh/README.md"), "index.md");
  assert.equal(markdownRoutePath("zh/capabilities/model-and-data.md"), "capabilities/model-and-data.md");
  assert.equal(markdownRoutePath("en/README.md"), "en/index.md");
  assert.equal(markdownRoutePath("en/reference/interfaces.md"), "en/reference/interfaces.md");
});

test("links escaping docs are rewritten to the same repository revision", () => {
  assert.equal(
    rewriteLinkTarget("../../../skills/zh/ontoplato-query/SKILL.md#use", options),
    `https://github.com/ontomato-ai/OntoPlato/blob/${"a".repeat(40)}/skills/zh/ontoplato-query/SKILL.md#use`,
  );
  assert.equal(
    rewriteLinkTarget("../../../deploy/identity-plugins.example.yaml", options),
    `https://github.com/ontomato-ai/OntoPlato/blob/${"a".repeat(40)}/deploy/identity-plugins.example.yaml`,
  );
});

test("links inside docs and external links are left unchanged", () => {
  for (const href of [
    "../quickstart.md",
    "../../assets/architecture-light.svg",
    "https://example.com/docs/page",
    "#anchor",
    "/already-site-absolute",
  ]) {
    assert.equal(rewriteLinkTarget(href, options), href, href);
  }
});

test("markdown copy rewriting skips fenced code blocks", () => {
  const input = [
    "[skill](../../../skills/zh/ontoplato-query/SKILL.md)",
    "",
    "```md",
    "[not-a-link](../../../skills/zh/ontoplato-query/SKILL.md)",
    "```",
    "",
  ].join("\n");
  const output = rewriteExternalMarkdownLinks(input, options);
  assert.match(output, /github\.com\/ontomato-ai\/OntoPlato\/blob/);
  assert.match(output, /```md\n\[not-a-link\]\(\.\.\/\.\.\/\.\.\/skills/);
});

test("markdown copy rewriting skips inline code and rewrites reference definitions", () => {
  const input = [
    "`[example](../../../skills/zh/ontoplato-query/SKILL.md)`",
    "[skill][query-skill]",
    "",
    "[query-skill]: ../../../skills/zh/ontoplato-query/SKILL.md",
    "",
  ].join("\n");
  const output = rewriteExternalMarkdownLinks(input, options);
  assert.match(output, /^`\[example\]\(\.\.\/\.\.\/\.\.\/skills/m);
  assert.match(output, /\[query-skill\]: https:\/\/github\.com\/ontomato-ai\/OntoPlato\/blob/);
});
