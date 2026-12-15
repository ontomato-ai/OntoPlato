import { z } from "zod";
import { panelRecordSchema } from "@ontomato/contracts/panel-projection";
import { AGENT_DEFINITION, RAIL_DEFAULT } from "@ontomato/contracts/platform-object-types";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { defaultRegisteredJavaCall, ownerReadRegistration } from "../product-panels/registered-data-read";

/**
 * The domain's rail defaults as the ontology service lists them, with each agent named the way the workbench names it
 * everywhere else: the preset agents' shipped names are translated here, where they are owned.
 */
export const railDefaultsDataReadRegistration = ownerReadRegistration(RAIL_DEFAULT, "list", context => ({
  call: defaultRegisteredJavaCall(context),
  async present(payload) {
    const rows = z.array(panelRecordSchema).parse(payload);
    if (!rows.some(row => row.className === AGENT_DEFINITION)) return rows;
    const names = new Map((await assistantStore.channelAgents(context.owner.domainId))
      .map(agent => [agent.id, assistantName(agent, context.credentials.locale)]));
    return rows.map(row => row.className === AGENT_DEFINITION && names.has(row.primaryKey)
      ? { ...row, label: names.get(row.primaryKey)! }
      : row);
  },
}));
