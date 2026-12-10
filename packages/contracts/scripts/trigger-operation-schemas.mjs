import { writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { z } from "zod";
import { zodToJsonSchema } from "zod-to-json-schema";
import { panelFormSaveInputSchema } from "../src/panel-projection.ts";
import * as schedules from "../src/platform-schedules.ts";

export const triggerOperationSchemasFile = new URL("../src/trigger-operation-schemas.json", import.meta.url);

export function triggerOperationSchemas() {
  const revision = schedules.platformTaskEnabledSchema.shape.revision;
  const schemas = {
    create: panelFormSaveInputSchema.omit({ revision: true }).strict(),
    save: panelFormSaveInputSchema.extend({ revision }).strict(),
    empty: z.object({}).strict(),
    enabled: schedules.platformTaskEnabledSchema,
    status: schedules.platformTaskStatusUpdateSchema,
    revision: z.object({ revision }).strict(),
    id: z.object({ id: z.string().min(1) }).strict(),
    task: schedules.platformTaskSchema,
    run: schedules.platformTaskRunSchema,
    httpErrorCode: schedules.platformScheduleHttpErrorCodeSchema,
    // A Trigger detail read has no form or run to attach to its refusal.
    recordError: schedules.platformScheduleErrorSchema.innerType().extend({
      error: schedules.platformScheduleErrorSchema.innerType().shape.error.pick({ code: true, message: true })
        .extend({ code: schedules.platformScheduleHttpErrorCodeSchema.exclude(["FORM_CHANGED"]) }),
    }),
  };
  return JSON.stringify(Object.fromEntries(Object.entries(schemas).map(([name, schema]) =>
    [name, zodToJsonSchema(schema, { effectStrategy: "input" })])), null, 2) + "\n";
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await writeFile(triggerOperationSchemasFile, triggerOperationSchemas());
}
