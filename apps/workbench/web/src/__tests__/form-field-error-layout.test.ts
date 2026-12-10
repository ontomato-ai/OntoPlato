import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import { createApp, defineComponent, h, type VNodeChild } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus, { ElForm } from "element-plus";
import publicEn from "@ontomato/platform-core/locales/en";
import type { PanelFormField } from "@ontomato/contracts/panel-projection";
import FormFieldFrame from "../../../../../packages/apps-sdk/src/base/FormFieldFrame.vue";

/*
 * A field error the shared form draws stays in the layout: a long one wraps within the field and
 * pushes the next field down instead of overlapping its label, in an array card too; a one-line error stays where
 * Element Plus drew it and moves nothing. The test runs without a layout engine, so it reads the error box's computed
 * geometry from the same stylesheets the product loads: Element Plus first, then the design foundation.
 */

const repoRoot = resolve(import.meta.dirname, "../../../../..");
const requireFromHere = createRequire(resolve(import.meta.dirname, "form-field-error-layout.test.ts"));
const stylesheets = [
  readFileSync(requireFromHere.resolve("element-plus/theme-chalk/el-form-item.css"), "utf8"),
  readFileSync(resolve(repoRoot, "packages/design-tokens/src/components.css"), "utf8"),
];

/** The longest class-name hint of the new object type dialog (an M3 domain), as the data engine words it, with the namespaces listed. */
function m3NamespaceError(language: string) {
  const messages = JSON.parse(readFileSync(resolve(repoRoot, `packages/data-engine-core/conf-defaults/lang/${language}.json`), "utf8")) as
    { key: string; value: string }[];
  return messages.find(({ key }) => key === "Admin.class.m3NamespaceError")!.value.replace("%s", "e2ecn, e2e_other, knowledge_base");
}

const cleanups: (() => void)[] = [];
afterEach(() => {
  while (cleanups.length) cleanups.pop()!();
  document.head.querySelectorAll("style").forEach((style) => style.remove());
  document.body.innerHTML = "";
});

function field(label: string): PanelFormField {
  return { path: `/${label}`, label, valueSchema: { type: "string" }, required: false, readOnly: false, control: { kind: "text" } };
}

function mountFields(render: () => VNodeChild) {
  for (const css of stylesheets) {
    const style = document.createElement("style");
    style.textContent = css;
    document.head.append(style);
  }
  const root = document.createElement("div");
  document.body.append(root);
  const app = createApp(defineComponent({ render: () => h(ElForm, { labelPosition: "top" }, { default: render }) }));
  app.use(ElementPlus);
  app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } }));
  app.mount(root);
  cleanups.push(() => app.unmount());
  return root;
}

/** A length as the browser resolves it for a 12px error: px, em and `calc()` sums of those; unset is 0. */
function px(value: string, fontSize: number): number {
  if (value === "") return 0;
  const terms = value.replace(/^calc\((.*)\)$/, "$1").replace(/\s+-\s+/g, " + -").split(" + ");
  return terms.reduce((sum, term) => {
    const length = /^(-?[\d.]+)(px|em)$/.exec(term.trim());
    expect(length, `unexpected length term "${term}" in "${value}"`).not.toBeNull();
    return sum + Number(length![1]) * (length![2] === "em" ? fontSize : 1);
  }, 0);
}

async function errorBox(root: HTMLElement, path: string) {
  const error = await vi.waitFor(() => {
    const found = root.querySelector<HTMLElement>(`[data-field="${path}"] > .el-form-item__content > .el-form-item__error`);
    expect(found, `expected an error under ${path}`).not.toBeNull();
    return found;
  });
  const style = getComputedStyle(error!);
  const fontSize = px(style.fontSize, 16);
  const lineHeight = Number(style.lineHeight) * fontSize;
  const marginTop = px(style.marginTop, fontSize);
  const paddingTop = px(style.paddingTop, fontSize);
  const marginBottom = px(style.marginBottom, fontSize);
  return {
    error: error!,
    style,
    fontSize,
    /** Where the first line's glyphs start below the control, as Element Plus's `top: 100%; padding-top: 2px` put them. */
    firstGlyphOffset: marginTop + paddingTop + (lineHeight - fontSize) / 2,
    /** How far the error pushes what follows its field, for an error of `lines` lines. */
    pushFor: (lines: number) => style.position === "absolute" ? 0 : marginTop + paddingTop + lines * lineHeight + marginBottom,
    lineHeight,
  };
}

it.each(["zh-CN", "en", "de", "fr"])("keeps the long %s M3 class-name error in the layout so it wraps within the field and pushes the next field down", async (language) => {
  const longError = m3NamespaceError(language);
  const root = mountFields(() => [
    h(FormFieldFrame, { field: field("name"), path: "/name", error: longError }, () => h("input")),
    h(FormFieldFrame, { field: field("primaryKey"), path: "/primaryKey" }, () => h("input")),
  ]);
  const box = await errorBox(root, "/name");
  expect(box.error.textContent).toBe(longError);
  expect(box.style.position).toBe("static");
  expect(box.style.width).toBe("100%");
  expect(box.style.overflowWrap).toBe("anywhere");
  // Every line after the first moves the next field down by one line.
  expect(box.pushFor(3)).toBeCloseTo(2 * box.lineHeight);
});

it("leaves a one-line field error where Element Plus drew it, moving nothing", async () => {
  const root = mountFields(() => [
    h(FormFieldFrame, { field: field("name"), path: "/name", error: "This field is required." }, () => h("input")),
    h(FormFieldFrame, { field: field("primaryKey"), path: "/primaryKey" }, () => h("input")),
  ]);
  const box = await errorBox(root, "/name");
  expect(box.fontSize).toBe(12);
  expect(box.firstGlyphOffset).toBeCloseTo(2);
  expect(box.pushFor(1)).toBeCloseTo(0);
});

it("gives every line of a field error in an array card room, so the next row's label stays clear", async () => {
  const root = mountFields(() =>
    h(FormFieldFrame, { field: field("sources"), path: "/sources" }, () =>
      h("div", { class: "sdk-form-row-fields" }, [
        h(FormFieldFrame, { field: field("name"), path: "/sources/0/name", error: "This field is required." }, () => h("input")),
        h(FormFieldFrame, { field: field("readOnly"), path: "/sources/0/readOnly" }, () => h("input")),
      ])));
  const nested = await errorBox(root, "/sources/0/name");
  expect(nested.style.position).toBe("static");
  expect(nested.firstGlyphOffset).toBeCloseTo(2);
  // The card's fields have no bottom margin, so even the first line takes its own room.
  expect(nested.pushFor(1)).toBeCloseTo(nested.firstGlyphOffset + nested.fontSize + (nested.lineHeight - nested.fontSize) / 2);
  expect(nested.pushFor(1)).toBeGreaterThan(nested.fontSize);
});
