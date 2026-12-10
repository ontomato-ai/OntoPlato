import {
  affectedEntryRootsSchema, type ApplicationEntryRootsChanged, type ReadAffectedEntryRootsRequest,
} from "@ontomato/contracts/entry-dependencies";
import { z } from "zod";
import { config } from "../../config/application";
import { environment } from "../../config/environment";
import { transaction } from "../../infrastructure/postgres-transaction";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { backendPost } from "../../utils/backend-client";
import { entryDependencyCompiler } from "./entry-dependency-compiler";
import { deleteBoundEntryDependencies, saveBoundEntryDependencies } from "./entry-dependency-store";

const affectedRootsResponse = z.object({ success: z.literal(true), data: z.object({ entries: affectedEntryRootsSchema }) });

async function request(path: string, body: ReadAffectedEntryRootsRequest) {
  const response = await backendPost("entry-dependencies", config.dataQuery.baseUrl + path, body, {
    headers: { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": environment.agentRuntime().queryServiceToken },
    retries: 1,
  });
  return JSON.parse(response.text);
}

export async function readAffectedEntryRoots(domainId: string | null, panelIds: string[]) {
  const result = affectedRootsResponse.parse(await request("/platform/applications/service/affected-entry-roots", { domainId, panelIds }));
  return result.data.entries;
}

export async function syncApplicationEntryBoundDependencies({ domainId, entryId, before, after }: ApplicationEntryRootsChanged) {
  const afterBound = after.boundPanelRoot;
  const beforeBound = before.boundPanelRoot;
  if (!afterBound && !beforeBound) return;
  await transaction(async client => {
    await lockProducts(client, { domainId });
    if (afterBound) {
      const compile = entryDependencyCompiler(client, domainId);
      await saveBoundEntryDependencies(client, domainId, entryId, afterBound, await compile(afterBound.panelId, afterBound.inputs));
    } else if (beforeBound) {
      await deleteBoundEntryDependencies(client, domainId, entryId);
    }
  });
}
