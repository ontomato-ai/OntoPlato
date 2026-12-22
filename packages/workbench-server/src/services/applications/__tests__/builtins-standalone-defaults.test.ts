import { expect, it } from "vitest";
import { allowsStandalone } from "@ontomato/contracts/platform-identity";
import { readBuiltinApplication } from "./fixtures";

it("disables standalone open for the platform's shell applications", () => {
  for (const id of ["application-gallery", "home", "agents", "dashboards", "schedules", "operations", "app-builder"]) {
    expect(allowsStandalone(readBuiltinApplication(id)), id).toBe(false);
  }
});
