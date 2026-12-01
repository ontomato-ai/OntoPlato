import { describe, expect, it } from "vitest";
import { brandContrastFailures } from "@ontomato/design-tokens";
import { enterpriseBrand } from "..";

describe("enterprise brand source", () => {
  it("meets every contrast pair DESIGN.md requires, in light and dark", () => {
    expect(brandContrastFailures(enterpriseBrand)).toEqual([]);
  });

  it("has the same number of categorical chart colours in each mode", () => {
    expect(enterpriseBrand.dataviz.light.length).toBe(enterpriseBrand.dataviz.dark.length);
  });

  it("keeps dark shell surfaces visibly layered", () => {
    expect(enterpriseBrand.dark.canvas).not.toBe(enterpriseBrand.dark.surface);
    expect(enterpriseBrand.dark.surface).not.toBe(enterpriseBrand.dark.raised);
    expect(enterpriseBrand.dark.sunken).not.toBe(enterpriseBrand.dark.surface);
  });

});
