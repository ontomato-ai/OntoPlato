import { z } from "zod";
import { DELETE_ACTION, TRIAL_ACTION } from "@ontomato/contracts/panel-client-requests";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import type { ProductOwner } from "../product-governance/service-authentication";
import { actionOwner, readObjectActions } from "./catalog";
import { describeServerOperation, panelServerOperation } from "../product-panels/server-operations";

const actionCountSchema = z.object({ total: z.number().int().nonnegative() }).strict();

export function createActionReadAdapter(_reader: ProductOwner, viewer: AssistantCredentials, _callerUserName?: string) {
  const owner = actionOwner(viewer);
  return {
    async count() {
      const { total } = actionCountSchema.parse(await owner("action-count", "/action/queryList", { countOnly: true }));
      return { rows: [], total };
    },
    /** The published object Actions for an author's type table: `readObjectActions` as this viewer. */
    objectActions: (objectType?: string) => readObjectActions(viewer, objectType),
    [`${TRIAL_ACTION}.describe`]() {
      return describeServerOperation(panelServerOperation(TRIAL_ACTION), viewer.locale);
    },
    [`${DELETE_ACTION}.describe`]() {
      return describeServerOperation(panelServerOperation(DELETE_ACTION), viewer.locale);
    },
  };
}
