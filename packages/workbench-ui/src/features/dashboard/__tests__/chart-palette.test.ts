import { afterEach, describe, expect, it } from "vitest";
import { enterpriseBrand as productBrand } from "@enterprise/brand-enterprise";
import type { BrandSource } from "@ontomato/design-tokens";
import { installWorkbenchBrand, workbenchBrand } from "../../../brand";
import { chartPalette, currentChartPalette, currentMode } from "../chart-palette";

/** A modified product brand shows the charts follow whichever brand is installed. */
const other: BrandSource = {
  ...productBrand,
  light: { ...productBrand.light, ink: "#101010", surface: "#fafafa" },
  dataviz: {
    light: ["#111111", "#222222", "#333333", "#444444", "#555555", "#666666", "#777777", "#888888"],
    dark: ["#999999", "#aaaaaa", "#bbbbbb", "#cccccc", "#dddddd", "#eeeeee", "#121212", "#232323"],
  },
};

afterEach(() => {
  installWorkbenchBrand(productBrand);
});

/** DESIGN.md "Charts": dashboard and agent chart colours come from the brand source, not from a copy. */
describe("chart colours", () => {
  it("are the brand's dataviz palette and neutral roles in each mode", () => {
    for (const mode of ["light", "dark"] as const) {
      const palette = chartPalette(productBrand, mode);
      expect(palette.series).toEqual(productBrand.dataviz[mode]);
      expect(palette.text).toBe(productBrand[mode].ink);
      expect(palette.textSecondary).toBe(productBrand[mode].muted);
      expect(palette.line).toBe(productBrand[mode].line);
      expect(palette.surface).toBe(productBrand[mode].surface);
    }
  });

  it("follow the installed brand, read when asked", () => {
    installWorkbenchBrand(other);
    expect(workbenchBrand()).toBe(other);
    const palette = currentChartPalette();
    expect(palette.series).toEqual(other.dataviz[currentMode()]);
    expect(palette.text).toBe(other[currentMode()].ink);
  });
});
