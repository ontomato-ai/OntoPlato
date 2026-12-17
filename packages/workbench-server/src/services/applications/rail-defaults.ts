import { z } from "zod";
import { panelRecordQuerySchema, panelRecordSchema } from "@ontomato/contracts/panel-projection";
import { AGENT_DEFINITION, RAIL_DEFAULT } from "@ontomato/contracts/platform-object-types";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import {
  defaultRegisteredJavaCall, ownerFactsRegistration, ownerReadRegistration, readyPayload,
} from "../product-panels/registered-data-read";
import { applicationGalleryRead } from "./gallery";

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

function railDefaultListRead(targetGroup: "apps" | "agents") {
  return { call: { type: RAIL_DEFAULT, name: "list", parameters: { targetGroup } } };
}

/**
 * The application gallery's addable rows, marked with whether each is already in this domain's rail defaults. The rows
 * keep the gallery's application and agent identities so the panel's add operation targets the same item either way.
 */
export const railDefaultCandidatesDataReadRegistration = ownerFactsRegistration(
  RAIL_DEFAULT, "candidates",
  context => {
    const gallery = applicationGalleryRead(context.owner, context.credentials, {
      ...(typeof context.params.category === "string" && { category: context.params.category }),
      ...(typeof context.params.search === "string" && { search: context.params.search }),
    });
    const galleryFact = {
      ...(gallery.call && { call: gallery.call }),
      ...(gallery.visibility && { visibleKinds: gallery.visibility }),
    };
    return {
      facts: [
        galleryFact,
        railDefaultListRead("apps"),
        railDefaultListRead("agents"),
      ],
      async present(_owner, [galleryResult, appDefaults, agentDefaults]) {
        const galleryReady = readyPayload(galleryResult);
        const result = panelRecordQuerySchema.parse(
          await gallery.present(galleryReady.payload, galleryReady.visibility),
        );
        const railDefaults = new Set(
          [readyPayload(appDefaults), readyPayload(agentDefaults)]
            .flatMap(defaults => z.array(panelRecordSchema).parse(defaults.payload))
            .map(row => `${row.className}:${row.primaryKey}`),
        );
        return {
          ...result,
          rows: result.rows.map(row => ({
            ...row,
            fields: {
              ...row.fields,
              railDefault: railDefaults.has(`${row.className}:${row.primaryKey}`),
            },
          })),
        };
      },
    };
  },
);
