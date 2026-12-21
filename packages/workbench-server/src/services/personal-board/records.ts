import type { StoredProductRecord, PersonalProductKey } from "@ontomato/contracts/java-product-storage";
import { productPanelInputSchema, productPanelSchema, productProjectionInputSchema, productProjectionSchema } from "@ontomato/contracts/product-panels";
import { personalProductStorage } from "../../infrastructure/personal-product-storage-client";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { requirePersonalBoardLogin } from "./identity";

export function getPersonalProducts(owner: ProductOwner, credentials: AssistantCredentials, keys: PersonalProductKey[]) {
  // Java emits a null dependency field when this flag is omitted; the shared record schema expects an array or absence.
  return personalProductStorage.get({ domainId: owner.domainId, keys, includeDependencies: true }, credentials);
}

export async function requirePersonalPanel(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  requirePersonalBoardLogin(credentials);
  const { items: [record] } = await getPersonalProducts(owner, credentials, [{ kind: "PANEL", id }]);
  if (!record) throw new HttpError(404, "Personal board not found", "PERSONAL_BOARD_UNAVAILABLE");
  return record;
}

function metadata(record: StoredProductRecord) {
  const { id, domainId, ownerId, revision, createdAt, updatedAt } = record;
  return { id, domainId, ownerId, revision, createdAt, updatedAt, editable: true };
}

export function personalPanel(record: StoredProductRecord) {
  return productPanelSchema.parse({ ...productPanelInputSchema.parse(record.definition), ...metadata(record), name: record.name });
}

export function personalProjection(record: StoredProductRecord) {
  return productProjectionSchema.parse({ ...productProjectionInputSchema.parse(record.definition), ...metadata(record), name: record.name });
}
