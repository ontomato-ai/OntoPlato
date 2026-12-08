import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { createDatagovSyncReader } from "../../api/routes/datagov-sync";
import { HttpError } from "../../utils/errors";
import { ownerReadRegistration } from "./registered-data-read";

const appId = "app-datagov-workbench";

export const datagovSyncRead = ownerReadRegistration(APPLICATION, "datagovSyncRecords", context => {
  const { credentials, entryApplication, params, owner } = context;
  if (entryApplication?.applicationId !== appId || credentials.executionKind === "preview"
      || new Headers(credentials.headers).has(AGENT_EXECUTION_HEADER) || !owner.domainId)
    throw new HttpError(403, "Data governance application entry is required");
  const path = params.request;
  if (typeof path !== "string" || !/^\/releases(?:\?page=(?:[1-9]\d?|100)|\/[1-9]\d{0,18})$/.test(path))
    throw new HttpError(400, "Invalid synchronization read");
  const reader = createDatagovSyncReader();
  if (!reader) throw new HttpError(503, "Synchronization read is not enabled");
  return { async present() {
    const reply = await reader(credentials.token, path);
    const data = runtimeJsonObjectSchema.parse(reply.data);
    return { primaryKey: appId, className: APPLICATION, label: "Data governance synchronization", fields: { data: { kind: "json", value: data } } };
  } };
});
