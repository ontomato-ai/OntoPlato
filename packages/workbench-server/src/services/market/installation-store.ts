import { z } from "zod";
import {
  marketInstallationSchema, type MarketInstallation, type MarketInstallationsResponse, type MarketScope,
} from "@ontomato/contracts/market";
import { postStorage } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";

const PATH = "/internal/product-storage/market-installations";
const javaDomain = z.string().min(1).nullable();
const javaInstallation = z.object({
  instanceId: marketInstallationSchema.shape.instanceId,
  domainId: javaDomain,
  facts: marketInstallationSchema.omit({ instanceId: true, scope: true }),
});
const javaInventory = z.object({ domainId: javaDomain, installations: z.array(javaInstallation) });

function scopeOf(domainId: string | null): MarketScope {
  return domainId === null ? { kind: "deployment" } : { kind: "domain", domainId };
}

function fromJava({ domainId, instanceId, facts }: z.infer<typeof javaInstallation>): MarketInstallation {
  return { ...facts, instanceId, scope: scopeOf(domainId) };
}

function toJava({ instanceId, scope, ...facts }: MarketInstallation) {
  return { instanceId, domainId: scope.kind === "domain" ? scope.domainId : null, facts };
}

export interface MarketInstallationStore {
  changeScope(credentials: AssistantCredentials): Promise<MarketScope>;
  list(credentials: AssistantCredentials): Promise<MarketInstallationsResponse>;
  get(credentials: AssistantCredentials, instanceId: string): Promise<MarketInstallation>;
  save(credentials: AssistantCredentials, installation: MarketInstallation, replacing: boolean): Promise<MarketInstallation>;
  delete(credentials: AssistantCredentials, instanceId: string): Promise<void>;
}

export const javaMarketInstallations: MarketInstallationStore = {
  async changeScope(credentials) {
    const answer = z.object({ domainId: javaDomain }).parse(
      await postStorage("market-change-scope", `${PATH}/change-scope`, {}, credentials));
    return scopeOf(answer.domainId);
  },
  async list(credentials) {
    const answer = javaInventory.parse(await postStorage("market-list", `${PATH}/list`, {}, credentials));
    return { scope: scopeOf(answer.domainId), installations: answer.installations.map(fromJava) };
  },
  async get(credentials, instanceId) {
    const answer = javaInstallation.parse(await postStorage("market-get", `${PATH}/${instanceId}/get`, {}, credentials));
    return fromJava(answer);
  },
  async save(credentials, installation, replacing) {
    const operation = replacing ? "update" : "create";
    const answer = javaInstallation.parse(await postStorage(`market-${operation}`, `${PATH}/${operation}`,
      toJava(installation), credentials));
    return fromJava(answer);
  },
  async delete(credentials, instanceId) {
    await postStorage("market-delete", `${PATH}/${instanceId}/delete`, {}, credentials);
  },
};
