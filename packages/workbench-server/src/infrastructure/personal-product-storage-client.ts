import {
  JAVA_PERSONAL_PRODUCT_STORAGE_PATHS as paths, JAVA_PRODUCT_STORAGE_PATHS,
  productStorageRevisionsRequestSchema, productStorageRevisionsResponseSchema,
  personalProductGetRequestSchema, personalProductGetResponseSchema,
  personalProductListRequestSchema, personalProductListResponseSchema,
  personalProductBatchUpsertRequestSchema, personalProductBatchUpsertResponseSchema,
  personalProductDeleteRequestSchema, personalProductDeleteResponseSchema,
  type PersonalProductGetRequest, type PersonalProductListRequest,
  type PersonalProductBatchUpsertRequest, type PersonalProductDeleteRequest,
} from "@ontomato/contracts/java-product-storage";
import { requirePersonalBoardLogin } from "./personal-identity";
import type { AssistantCredentials } from "../utils/assistant-credentials";
import { HttpError } from "../utils/errors";
import { parseProductStorageConflict, postStorage } from "./product-storage-client";

async function personalPost(method: keyof typeof paths, input: unknown, credentials: AssistantCredentials) {
  requirePersonalBoardLogin(credentials);
  try {
    return await postStorage(`personal-${method}`, paths[method], input, credentials);
  } catch (error) {
    const conflict = parseProductStorageConflict(error);
    if (conflict?.kind === "REVISION_CONFLICT" || conflict?.kind === "ID_CONFLICT")
      throw new HttpError(409, conflict.message, conflict.kind);
    if (conflict?.kind === "OBJECT_NOT_FOUND")
      throw new HttpError(404, conflict.message, conflict.kind);
    throw error;
  }
}

export const personalProductStorage = {
  async get(input: PersonalProductGetRequest, credentials: AssistantCredentials) {
    return personalProductGetResponseSchema.parse(await personalPost("get", personalProductGetRequestSchema.parse(input), credentials));
  },
  async list(input: PersonalProductListRequest, credentials: AssistantCredentials) {
    return personalProductListResponseSchema.parse(await personalPost("list", personalProductListRequestSchema.parse(input), credentials));
  },
  async batchUpsert(input: PersonalProductBatchUpsertRequest, credentials: AssistantCredentials) {
    return personalProductBatchUpsertResponseSchema.parse(await personalPost("batchUpsert",
      personalProductBatchUpsertRequestSchema.parse(input), credentials));
  },
  async delete(input: PersonalProductDeleteRequest, credentials: AssistantCredentials) {
    return personalProductDeleteResponseSchema.parse(await personalPost("delete", personalProductDeleteRequestSchema.parse(input), credentials));
  },
};

export async function readPanelScopes(domainId: string, panelIds: readonly string[], credentials: AssistantCredentials) {
  requirePersonalBoardLogin(credentials);
  if (panelIds.length === 0) return new Map<string, "personal" | "domain">();
  const input = productStorageRevisionsRequestSchema.parse({
    domainId, targets: panelIds.map(id => ({ kind: "PANEL", id })), includePersonal: true,
  });
  const raw = await postStorage("revisions", JAVA_PRODUCT_STORAGE_PATHS.revisions, input, credentials);
  const { items } = productStorageRevisionsResponseSchema.parse(raw);
  return new Map(items.map(item => [item.id, item.scope]));
}
