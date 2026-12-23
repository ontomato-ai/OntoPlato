import { SYNC_MODEL } from "@ontomato/contracts/platform-object-types";
import type { RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { governanceApi, governanceSession } from "../data-sync/governance-session";
import { modelingMethods } from "./methods.mjs";

export const gewuSourceOverviewRead: RegisteredDataReadRegistration = {
  typeId: SYNC_MODEL,
  method: "gewuSourceOverview",
  plan: ({ owner }) => ({
    reads: [],
    async present() {
      const { projectId } = await governanceSession(owner);
      const methods = modelingMethods({ projectId }, async (path, options) => {
        if (options || !path.startsWith("/v1/")) throw new Error("Expected a governance read");
        return governanceApi(owner, "GET", path.slice(3).split("?")[0]!);
      });
      return methods.sourceOverview!();
    },
  }),
};
