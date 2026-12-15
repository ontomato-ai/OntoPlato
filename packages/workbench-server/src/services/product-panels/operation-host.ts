import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import { config } from "../../config/application";
import { environment } from "../../config/environment";
import { buildBackendHeaders } from "../../utils/backend-client";
import type { AssistantSkillView } from "../assistant/skills";
import type { PanelOperationActor, PanelOperationHost } from "./server-operations";

export function operationHost(
  initiator: PanelOperationActor,
  skillView?: AssistantSkillView,
  executor = initiator,
  location?: PanelOperationHost["location"],
): PanelOperationHost {
  const { credentials } = executor;
  const request = (url: string, init: NonNullable<Parameters<typeof fetch>[1]>, credentials: PanelOperationActor["credentials"]) => {
    const headers = new Headers(buildBackendHeaders(credentials.token, undefined, credentials.locale, credentials.apiKey, credentials.headers));
    if (init.body instanceof FormData) headers.delete("Content-Type");
    new Headers(init.headers).forEach((value,key) => headers.set(key,value));
    if (credentials.executionKind === "preview") headers.set(EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader);
    return fetch(url,{...init,redirect:"error",headers});
  };
  return {
    locale: credentials.locale,
    ...(location ? { location } : {}),
    initiator, executor, skillView,
    request: (path, init, as) => {
      const entry = path.slice(DATA_QUERY_GATEWAY.length);
      // Every request a preview executor sends carries its identity; each write entry refuses that identity itself.
      return request(config.dataQuery.baseUrl.replace(/\/$/u,"") + entry, init, as === "initiator" ? initiator.credentials : credentials);
    },
    requestWorkbench: (path, init) =>
      request(environment.workbenchInternalUrl().replace(/\/$/u,"") + "/api" + path, init, credentials),
  };
}
