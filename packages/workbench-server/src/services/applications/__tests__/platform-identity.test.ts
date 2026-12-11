import { expect, it } from "vitest";
import { readBuiltinApplication } from "./fixtures";

it("disables standalone open for the permissions built-in and leaves data-governance unchanged", () => {
  expect(readBuiltinApplication("permissions").allowStandalone).toBe(false);
  expect(readBuiltinApplication("data-governance").allowStandalone).toBeUndefined();
});
