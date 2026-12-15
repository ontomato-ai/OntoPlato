import { expect, it } from "vitest";
import { isAppBuilderKind } from "../definition";

it("matches only the single domain app-builder kind", () => {
  expect(isAppBuilderKind("app-builder")).toBe(true);
  expect(isAppBuilderKind("app-builder:variant")).toBe(false);
  expect(isAppBuilderKind("app-builder-unrelated")).toBe(false);
});
