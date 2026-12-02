import { describe, expect, it } from "vitest";
import { ontomatoBrand } from "@ontomato/design-tokens";
import { chartPalette, currentChartPalette, currentMode } from "../chart-palette";

/** DESIGN.md "Charts": dashboard and agent chart colours come from the brand source, not from a copy. */
describe("chart colours", () => {
  it("are the brand's dataviz palette and neutral roles in each mode", () => {
    for (const mode of ["light", "dark"] as const) {
      const palette = chartPalette(ontomatoBrand, mode);
      expect(palette.series).toEqual(ontomatoBrand.dataviz[mode]);
      expect(palette.text).toBe(ontomatoBrand[mode].ink);
      expect(palette.textSecondary).toBe(ontomatoBrand[mode].muted);
      expect(palette.line).toBe(ontomatoBrand[mode].line);
      expect(palette.surface).toBe(ontomatoBrand[mode].surface);
    }
  });

  it("reads the product brand when asked", () => {
    const palette = currentChartPalette();
    expect(palette.series).toEqual(ontomatoBrand.dataviz[currentMode()]);
    expect(palette.text).toBe(ontomatoBrand[currentMode()].ink);
  });
});
