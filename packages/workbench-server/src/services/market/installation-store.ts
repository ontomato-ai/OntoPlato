import { z } from "zod";
import {
  marketIdSchema, marketInstallationSchema, marketSourceLevelSchema,
  type MarketAccess, type MarketInstallation, type MarketInstallationsResponse, type MarketScope,
} from "@ontomato/contracts/market";
import { postStorage } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";

const PATH = "/internal/product-storage/market-installations";
const javaDomain = z.string().min(1).nullable();
export const javaMarketInstallationSchema = z.object({
  instanceId: marketInstallationSchema.shape.instanceId,
  domainId: javaDomain,
  facts: marketInstallationSchema.omit({ instanceId: true, scope: true }),
});
const javaDeploymentDependencySchema = z.object({
  instanceId: marketInstallationSchema.shape.instanceId,
  id: marketIdSchema,
  version: z.string().min(1),
  platformRange: z.string().min(1),
  checksum: z.string().min(1),
  sourceLevel: marketSourceLevelSchema,
});
const javaInventory = z.object({ domainId: javaDomain, installations: z.array(javaMarketInstallationSchema) });
const javaUpgradeInventory = z.object({
  domainId: javaDomain,
  installations: z.array(javaMarketInstallationSchema),
  deploymentDependencies: z.array(javaDeploymentDependencySchema),
});

function scopeOf(domainId: string | null): MarketScope {
  return domainId === null ? { kind: "deployment" } : { kind: "domain", domainId };
}

export function fromJavaMarketInstallation({ domainId, instanceId, facts }: z.infer<typeof javaMarketInstallationSchema>): MarketInstallation {
  return { ...facts, instanceId, scope: scopeOf(domainId) };
}

function toJava({ instanceId, scope, ...facts }: MarketInstallation) {
  return { instanceId, domainId: scope.kind === "domain" ? scope.domainId : null, facts };
}

export async function readMarketAccess(credentials: AssistantCredentials): Promise<MarketAccess> {
  const access = z.object({
    domainId: javaDomain, canRead: z.boolean(), canChange: z.boolean(),
    installations: z.array(javaMarketInstallationSchema).nullish(),
  }).parse(await postStorage("market-access", `${PATH}/access`, {}, credentials));
  return { scope: scopeOf(access.domainId), canRead: access.canRead, canChange: access.canChange,
    installations: access.installations?.map(fromJavaMarketInstallation) ?? null };
}

export async function marketDependencyInventory(credentials: AssistantCredentials): Promise<MarketInstallation[]> {
  const answer = z.array(javaMarketInstallationSchema).parse(
    await postStorage("market-dependency-inventory", `${PATH}/dependency-inventory`, {}, credentials));
  return answer.map(fromJavaMarketInstallation);
}

export interface MarketDeploymentDependencyFact {
  instanceId: string;
  id: string;
  version: string;
  platformRange: string;
  checksum: string;
  sourceLevel: MarketInstallation["sourceLevel"];
  scope: { kind: "deployment" };
}

export interface MarketUpgradeInventory {
  scope: MarketScope;
  installations: MarketInstallation[];
  deploymentDependencies: MarketDeploymentDependencyFact[];
}

export async function readMarketUpgradeInventory(credentials: AssistantCredentials): Promise<MarketUpgradeInventory> {
  const answer = javaUpgradeInventory.parse(
    await postStorage("market-upgrade-inventory", `${PATH}/upgrade-inventory`, {}, credentials));
  return {
    scope: scopeOf(answer.domainId),
    installations: answer.installations.map(fromJavaMarketInstallation),
    deploymentDependencies: answer.deploymentDependencies.map(item => ({ ...item, scope: { kind: "deployment" as const } })),
  };
}

export interface MarketInstallationStore {
  list(credentials: AssistantCredentials): Promise<MarketInstallationsResponse>;
  get(credentials: AssistantCredentials, instanceId: string): Promise<MarketInstallation>;
  save(credentials: AssistantCredentials, installation: MarketInstallation, replacing: boolean): Promise<MarketInstallation>;
  delete(credentials: AssistantCredentials, instanceId: string): Promise<void>;
}

export const javaMarketInstallations: MarketInstallationStore = {
  async list(credentials) {
    const answer = javaInventory.parse(await postStorage("market-list", `${PATH}/list`, {}, credentials));
    return { scope: scopeOf(answer.domainId), installations: answer.installations.map(fromJavaMarketInstallation) };
  },
  async get(credentials, instanceId) {
    const answer = javaMarketInstallationSchema.parse(await postStorage("market-get", `${PATH}/${instanceId}/get`, {}, credentials));
    return fromJavaMarketInstallation(answer);
  },
  async save(credentials, installation, replacing) {
    const operation = replacing ? "update" : "create";
    const answer = javaMarketInstallationSchema.parse(await postStorage(`market-${operation}`, `${PATH}/${operation}`,
      toJava(installation), credentials));
    return fromJavaMarketInstallation(answer);
  },
  async delete(credentials, instanceId) {
    await postStorage("market-delete", `${PATH}/${instanceId}/delete`, {}, credentials);
  },
};
