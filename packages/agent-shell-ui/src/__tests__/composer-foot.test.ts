import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

/*
 * The room under the composer is one value: the conversation's composer and a page's own stand as far above the bottom
 * edge as each other. It is defined once, as a token, and both read it — neither writes a distance of its own. The
 * rendered distance itself is the browser's to lay out and is checked on the deployed page.
 */
const source = (relative: string) => readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");
const style = (relative: string) => source(relative).split("<style")[1]!;

it("defines the room under the composer once, and both composers read it", () => {
  const tokens = source("../../../design-tokens/src/foundation.css");
  expect(tokens.match(/--shell-composer-foot:/g)).toHaveLength(1);

  // Under the conversation, at a page's own foot, and floating over a page open beside the conversation.
  const conversation = style("../components/ShellConversation.vue").split(".dock {")[1]!.split("}")[0]!;
  const page = style("../components/PageComposer.vue").split(".page-ask {")[1]!.split("}")[0]!;
  const beside = style("../components/ShellPagePane.vue").split(".pane-dock {")[1]!.split("}")[0]!;
  for (const rules of [conversation, page, beside]) expect(rules).toMatch(/padding:[^;]*var\(--shell-composer-foot\);/);
  // The page's composer floats over the foot of the page (never sticky in flow or shortening the content box).
  expect(page).toMatch(/pointer-events:\s*none;/);
  expect(page).not.toMatch(/position:\s*sticky;/);
  // Folded, the round button retains the shared action treatment.
  const unfold = [...style("../components/ShellComposer.vue").matchAll(/\n\.composer-unfold \{([^}]*)\}/g)].map((rule) => rule[1]).join("");
  expect(unfold).toMatch(/pointer-events:\s*auto;/);
  expect(unfold).toMatch(/background:\s*var\(--el-color-primary\);/);
  expect(unfold).toMatch(/color:\s*var\(--on-primary\);/);
  expect(unfold).toMatch(/box-shadow:/);
  expect(unfold).not.toMatch(/box-shadow:\s*var\(--elevation-composer\);/);
  expect(style("../components/ShellComposer.vue")).toMatch(/\.composer-unfold:hover\s*\{[^}]*background:\s*var\(--brand-primary-hover\);/s);
});

/*
 * Under a conversation the input stands in a column: a flexible basis there would override the height its lines set, and
 * the box would stay one line however much is written. It does not flex in that column; floating, it shares a line with
 * send and takes what that line leaves. (The test page has no layout, so this reads the stylesheet; the rendered height
 * is checked on the deployed page.)
 */
it("lets the conversation's input keep the height its lines set", () => {
  const rules = style("../components/ShellComposer.vue");
  const input = [...rules.matchAll(/\ntextarea \{([^}]*)\}/g)].map((rule) => rule[1]).join("");
  expect(input).toMatch(/flex: none;/);
  expect(input).not.toMatch(/flex: 1;/);
  const floating = [...rules.matchAll(/\n\.composer\.floating \.composer-input-main \{([^}]*)\}/g)].map((rule) => rule[1]).join("");
  expect(floating).toMatch(/flex: 1 1 auto;/);
});

it("keeps the default send icon as the shared platform action", () => {
  const composer = source("../components/ShellComposer.vue");
  expect(composer).toContain('<ArrowUp v-else :size="16" aria-hidden="true" />');
  expect(composer).toContain('<Send v-else-if="sendIcon === \'plane\'" :size="13" aria-hidden="true" />');
});

/*
 * Until the reader drags it, the folded button starts above a full-page list's pagination row, not on it: measured on the
 * deployed member, panel and projection lists from 800px to 1920px wide, that row's top stands at most 56px above the page
 * area's bottom (a 24px gutter and a 32px row). The button's default is defined once, in its own rule; the page pane only
 * moves it sideways. (The test page has no layout, so this resolves the stylesheet's distance from the tokens.)
 */
const LIST_PAGINATION_TOP = 56;

it("starts the folded button above a full-page list's pagination row", () => {
  const tokens = source("../../../design-tokens/src/foundation.css");
  const resolve = (value: string): number => {
    const reference = /^var\((--[\w-]+)\)$/.exec(value.trim());
    if (!reference) return Number.parseFloat(/^(\d+(?:\.\d+)?)px$/.exec(value.trim())![1]!);
    return resolve(new RegExp(`${reference[1]}:\\s*([^;]+);`).exec(tokens)![1]!);
  };
  const unfold = [...style("../components/ShellComposer.vue").matchAll(/\n\.composer-unfold \{([^}]*)\}/g)].map((rule) => rule[1]).join("");
  const bottom = /\bbottom:\s*([^;]+);/.exec(unfold)![1]!;
  expect(resolve(bottom)).toBeGreaterThanOrEqual(LIST_PAGINATION_TOP);
  const besidePage = style("../components/ShellPagePane.vue").split(".pane-dock > :deep(.composer-unfold) {")[1]!.split("}")[0]!;
  expect(besidePage).not.toMatch(/\bbottom:/);
});
