import { z } from "zod";
import { entryDependencySchema, type EntryRoots, type InitialEntryRoot } from "@ontomato/contracts/entry-dependencies";
import { config } from "../../config/application";
import { environment } from "../../config/environment";
import { backendPost } from "../../utils/backend-client";

const path = "/platform/applications/service/entry-dependencies";
const dependenciesResponse = z.object({
  success: z.literal(true),
  data: z.object({
    entries: z.array(z.object({ entryKey: z.string(), dependencies: z.array(entryDependencySchema) })),
  }),
});

async function read(domainId: string, selection: { entryKeys: string[] } | { candidates: InitialEntryRoot[] }) {
  const response = await backendPost("entry-dependencies", config.dataQuery.baseUrl + path, { domainId, ...selection }, {
    headers: { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": environment.agentRuntime().queryServiceToken },
  });
  return dependenciesResponse.parse(JSON.parse(response.text)).data.entries;
}

export function readRegisteredEntryDependencies(domainId: string, entryKeys: string[]) {
  return read(domainId, { entryKeys });
}

export function readCandidateEntryDependencies(domainId: string, candidates: InitialEntryRoot[]) {
  return read(domainId, { candidates });
}

export async function verifyBoundEntryDependencies(domainId: string, entryId: string, roots: EntryRoots) {
  await readCandidateEntryDependencies(domainId, [{ entryId, roots }]);
}
