import { z } from "zod";
import { SYNC_MODEL } from "../platform-object-identifiers";
import { dataSyncTypes } from "./data-sync";
import type { OwnerObjectDeclaration } from "../platform-read-declarations";

// Extend the existing governance-model owner with a separate, non-shareable
// inventory read. Never project connection settings, sample values or secrets.
const model = dataSyncTypes[SYNC_MODEL]!;
export const gewuModelReadOwner: OwnerObjectDeclaration = {
  ...model,
  reads: {
    ...model.reads,
    gewuSourceOverview: {
      source: "type", parameterMode: "fixed", params: {},
      result: {
        id: "platform:SyncModel/GeWuSourceOverview",
        meaning: "The current reader's governance project and visible source tables, without connection configuration.",
        schema: z.object({
          projectId: z.number().int().positive(),
          ontologyId: z.number().int().positive().nullable(),
          sources: z.array(z.object({
            sourceId: z.number().int().positive(),
            name: z.string().nullable(),
            tableCount: z.number().int().nonnegative(),
            tables: z.array(z.object({ name: z.string(), schema: z.string().nullable() })),
          })),
        }),
      },
    },
  },
};
