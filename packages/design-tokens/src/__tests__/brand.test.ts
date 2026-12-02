import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  brandContrastFailures,
  brandProperties,
  brandStylesheet,
  findBrandDeclarations,
  installBrandTheme,
  installOntomatoTheme,
  ontomatoBrand,
  type BrandSource,
} from "..";
import { contrastRatio, mix } from "../color";

const unlinked: BrandSource = {
  ...ontomatoBrand,
  light: { ...ontomatoBrand.light, link: undefined },
  dark: { ...ontomatoBrand.dark, link: undefined },
};

describe("brand generation", () => {
  it("the product brand meets every contrast pair DESIGN.md requires, in light and dark", () => {
    expect(brandContrastFailures(ontomatoBrand)).toEqual([]);
  });

  it("keeps dark shell surfaces visibly layered", () => {
    expect(ontomatoBrand.dark.canvas).not.toBe(ontomatoBrand.dark.surface);
    expect(ontomatoBrand.dark.surface).not.toBe(ontomatoBrand.dark.raised);
    expect(ontomatoBrand.dark.sunken).not.toBe(ontomatoBrand.dark.surface);
  });

  it("the audit reports a failing pair with its mode", () => {
    const weak: BrandSource = { ...ontomatoBrand, dark: { ...ontomatoBrand.dark, placeholder: ontomatoBrand.dark.surface } };
    expect(brandContrastFailures(weak)).toEqual([
      "dark placeholder on surface: 1.00 < 4.5",
      expect.stringMatching(/^dark placeholder on raised: /),
    ]);
  });

  it("mixes the primary ladder from the primary and the surface", () => {
    for (const mode of ["light", "dark"] as const) {
      const c = ontomatoBrand[mode];
      const p = brandProperties(ontomatoBrand, mode);
      // The primary ladder is primary mixed with surface at 30/50/70/80%; status soft fills are 10% status over surface.
      for (const step of [3, 5, 7, 8]) {
        expect(p[`--el-color-primary-light-${step}`]).toBe(mix(c.primary, c.surface, step / 10));
        expect(p[`--sdk-color-primary-light-${step}`]).toBe(mix(c.primary, c.surface, step / 10));
      }
      expect(p["--el-color-danger-light-9"]).toBe(mix(c.danger, c.surface, 0.9));
      expect(p["--sdk-color-danger-light-9"]).toBe(mix(c.danger, c.surface, 0.9));
      expect(p["--sdk-bg-color"]).toBe(c.surface);
      expect(p["--sdk-text-color-primary"]).toBe(c.ink);
      expect(p["--brand-primary-tint"]).toBe(mix(c.primary, c.surface, 0.9));
    }
  });

  it("the audit checks primary-coloured text and ink on the selected background", () => {
    const { link: _darkLink, ...darkWithoutLink } = ontomatoBrand.dark;
    const fillOnly: BrandSource = {
      ...ontomatoBrand,
      dark: { ...darkWithoutLink, primary: "#3f43c4", primaryHover: "#373ab0", primaryPress: "#30339c", onPrimary: "#ffffff" },
    };
    expect(brandContrastFailures(fillOnly)).toEqual(
      expect.arrayContaining([expect.stringMatching(/^dark link on surface: /)])
    );
    expect(brandContrastFailures({ ...fillOnly, dark: { ...fillOnly.dark, link: "#8f92ff" } })).toEqual([]);
    const faintLink: BrandSource = { ...ontomatoBrand, light: { ...ontomatoBrand.light, link: "#9aa69a" } };
    expect(brandContrastFailures(faintLink)).toEqual(
      expect.arrayContaining([expect.stringMatching(/^light link on primary tint: /)])
    );
    const pale: BrandSource = { ...ontomatoBrand, light: { ...ontomatoBrand.light, primarySoft: "#62665c" } };
    expect(brandContrastFailures(pale)).toEqual(expect.arrayContaining([expect.stringMatching(/^light ink on selected: /)]));
  });

  it("links use primary unless the brand defines a link colour", () => {
    expect(brandProperties(unlinked, "light")["--brand-link"]).toBe(unlinked.light.primary);
    expect(brandProperties(ontomatoBrand, "light")["--brand-link"]).toBe(ontomatoBrand.light.link);
  });

  it("installs the stylesheet once and replaces it on a second call", () => {
    installBrandTheme(ontomatoBrand);
    installBrandTheme(ontomatoBrand);
    const styles = document.head.querySelectorAll("style#ontomato-brand");
    expect(styles.length).toBe(1);
    expect(styles[0].textContent).toBe(brandStylesheet(ontomatoBrand));
  });

  it("installs the product appearance with the product brand", () => {
    installOntomatoTheme();
    expect(document.head.querySelectorAll("style#ontomato-platform-appearance").length).toBe(1);
    expect(document.head.querySelector("style#ontomato-platform-appearance")?.textContent).toContain("--ui-fill:");
    expect(document.head.querySelector("style#ontomato-brand")?.textContent).toBe(brandStylesheet(ontomatoBrand));
  });

  it("the chart palette has as many categorical colours in dark mode as in light", () => {
    expect(ontomatoBrand.dataviz.dark).toHaveLength(ontomatoBrand.dataviz.light.length);
  });

  it("the single-source guard finds declarations in stylesheets, components and TypeScript, not reads", () => {
    expect(
      findBrandDeclarations({
        "a.css": ":root {\n  --el-color-primary: #000;\n  --spacing-sm: 8px;\n}",
        "b.vue": "<style>.x{--chart-3:red;color:var(--el-bg-color)}</style>",
        "c.ts": 'const p = { "--el-bg-color": "#fff", "--manager-x": "var(--el-color-primary)" };',
      })
    ).toEqual(["a.css: --el-color-primary", "b.vue: --chart-3", "c.ts: --el-bg-color"]);
  });

  it("contrast ratios match the WCAG reference values", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
  });

  it("maps Element Plus typography and shadow aliases to platform tokens in foundation CSS", () => {
    const foundation = readFileSync(resolve(__dirname, "../foundation.css"), "utf8");
    for (const alias of [
      "--el-font-size-extra-small: var(--text-xs);",
      "--el-font-size-small: var(--text-sm);",
      "--el-font-size-base: var(--text-base);",
      "--el-font-size-medium: var(--text-lg);",
      "--el-font-size-large: var(--text-xl);",
      "--el-font-family-mono: var(--font-mono);",
      "--el-box-shadow: var(--elevation-overlay);",
    ]) {
      expect(foundation).toContain(alias);
    }
  });
});
