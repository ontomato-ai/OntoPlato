import type { PanelMember } from "@ontomato/contracts/panel-manifest";
import { formatOperationTargetTypes, projectionOperationTargetMatches } from "@ontomato/contracts/panel-projection";
import { customerOntologyReads, customerRelationReads, platformObjectTypes, platformReadResultShapes } from "@ontomato/contracts/platform-object-types";
import { platformTypeTableResponseSchema, type PlatformTypeTableOperation } from "@ontomato/contracts/platform-type-table";
import { retiredProductReadResultGuidance, type ProductProjectionInput } from "@ontomato/contracts/product-panels";
import { isQueryRuntimeGrant, type AssistantCredentials } from "../../utils/assistant-credentials";
import { requireDomainId } from "../../utils/request-identity";
import { createActionReadAdapter } from "../action/panel-reads";
import { createOntologyModelReadAdapter } from "../ontology-model/model-reads";
import { HttpError } from "../../utils/errors";
import { cachedZodToJsonSchema } from "../../utils/zod-json-schema";
import type { ProductOwner } from "../product-governance/service-authentication";
import { registeredPanelOperation } from "./server-operations";
import { allowsOperationDraft, boundProjectionOperations } from "./operation-bindings";
import type { PortMismatchIssue } from "./port-mismatch";

function unavailableCustomerTypes(error: unknown) {
  if (!(error instanceof HttpError && error.status === 403)) throw error;
  return { unavailable: { reason: error.message } };
}

async function customerTypeCatalogue(owner: ProductOwner, viewer: AssistantCredentials) {
  const adapter = createOntologyModelReadAdapter(owner, viewer);
  const [names, interfaces] = await Promise.all([
    adapter.objectTypeNames().catch(unavailableCustomerTypes),
    adapter.interfaceTypes().catch(unavailableCustomerTypes),
  ]);
  if ("unavailable" in names) return names;
  if ("unavailable" in interfaces) return interfaces;
  return { names, interfaces };
}

export function platformTypeEntries() {
  return new Map(Object.entries(platformObjectTypes).map(([id, { operations, ...entry }]) => [
    id, {
      ...entry,
      operations: operations?.flatMap(operationId => {
        const operation = registeredPanelOperation(operationId);
        return operation ? [operation.declaration] : [];
      }),
    },
  ]));
}

export async function readPanelTypeTable(owner: ProductOwner, viewer: AssistantCredentials) {
  if (isQueryRuntimeGrant(viewer.token || viewer.headers?.tk)) {
    throw new HttpError(401, "Normal user authentication is required.");
  }
  requireDomainId(owner);
  const objectTypes = platformTypeEntries();
  const [catalogue, { actions, unavailableActions }] = await Promise.all([
    customerTypeCatalogue(owner, viewer),
    createActionReadAdapter(owner, viewer).objectActions(),
  ]);
  if ("names" in catalogue) {
    for (const primaryKey of catalogue.names) {
      if (!objectTypes.has(primaryKey)) objectTypes.set(primaryKey, { reads: customerOntologyReads, operations: undefined });
    }
    for (const declaration of catalogue.interfaces) {
      const primaryKey = declaration.name;
      if (!objectTypes.has(primaryKey)) {
        objectTypes.set(primaryKey, {
          reads: { query: customerOntologyReads.query },
          operations: undefined,
        });
      }
    }
  }
  const untargetedOperations: PlatformTypeTableOperation[] = [];
  for (const { className, declaration, affects } of actions) {
    if (className === null) {
      untargetedOperations.push({
        ...declaration,
        ...(affects && affects.length > 0 && { affects }),
      });
      continue;
    }
    const entry = objectTypes.get(className);
    if (entry) (entry.operations ??= []).push(declaration);
    else objectTypes.set(className, { reads: undefined, operations: [declaration] });
  }
  const resultShapes = new Map<string, import("@ontomato/contracts/panel-read-results").PanelReadResultShape>();
  for (const read of Object.values(customerRelationReads)) {
    const shape = platformReadResultShapes.get(read.result);
    if (shape) resultShapes.set(shape.id, shape);
  }
  for (const [typeId, entry] of objectTypes) {
    for (const [method, read] of Object.entries(entry.reads ?? {})) {
      if (resultShapes.has(read.result)) continue;
      const shape = platformReadResultShapes.get(read.result);
      if (!shape) throw new HttpError(500, `Read result '${read.result}' for ${typeId}.${method} has no owner-declared shape`, "PANEL_READ_RESULT_UNDECLARED");
      resultShapes.set(read.result, shape);
    }
  }
  const resultSchemas = Object.fromEntries([...resultShapes].map(([id, shape]) => [id, {
    ...cachedZodToJsonSchema(shape.schema, { effectStrategy: "input" }),
    description: shape.meaning,
    ...(shape.replaces?.length && { "x-ontomato-replaces": [...shape.replaces] }),
  }]));
  return platformTypeTableResponseSchema.parse({
    objectTypes: Object.fromEntries(objectTypes),
    ...(untargetedOperations.length > 0 && { operations: untargetedOperations }),
    resultSchemas,
    retiredResultGuidance: retiredProductReadResultGuidance,
    ...(unavailableActions.length > 0 && { unavailableActions }),
    ...("unavailable" in catalogue && { customerTypesUnavailable: catalogue.unavailable }),
  });
}

function operationTargetCheck(loadActions?: () => ReturnType<ReturnType<typeof createActionReadAdapter>["objectActions"]>) {
  let objectActions: ReturnType<ReturnType<typeof createActionReadAdapter>["objectActions"]> | undefined;
  return async (
    projection: Pick<ProductProjectionInput, "inputs" | "operations" | "data">,
    wiring?: Pick<PanelMember, "inputs" | "readOperationInputs" | "operationDrafts">,
  ): Promise<PortMismatchIssue | undefined> => {
    for (const { name, binding, owner: platform } of boundProjectionOperations(projection)) {
      const ref = binding.operation;
      if (ref.kind === "Action" && !loadActions) {
        return { code: "operationRequiresDomainAction", params: { operation: name } };
      }
      const catalog = ref.kind === "Action"
        ? await (objectActions ??= loadActions!()) : undefined;
      const operation = catalog ? catalog.actions.find(action => action.declaration.id === ref.id) : platform;
      if (!operation) {
        const unavailable = catalog?.unavailableActions.find(action => action.id === ref.id);
        return unavailable
          ? { code: "operationUnavailableReason", params: { operation: name, operationId: ref.id, reason: unavailable.reason } }
          : { code: "operationUnavailable", params: { operation: name, operationId: ref.id } };
      }
      const type = "className" in operation ? (operation.className ?? undefined) : operation.targetType;
      const { target } = binding;
      if (!projectionOperationTargetMatches(projection, binding, operation.declaration, type)) {
        const expectedType = formatOperationTargetTypes(type, operation.declaration.targetTypes);
        return expectedType
          ? { code: "operationTargetType", params: { operation: name, expectedType } }
          : { code: "operationNoTarget", params: { operation: name } };
      }
      const allowsCreateDraftSlot = platform?.handler.kind === "form.save"
        && platform.handler.create === true
        && (wiring ? Boolean(wiring.operationDrafts?.[name]?.slot) : Object.keys(projection.data).length === 0);
      if (!target && platform?.handler.kind === "form.save" && !allowsOperationDraft(projection, platform.handler) && !allowsCreateDraftSlot) {
        return { code: "operationNeedsTargetOrCreateForm", params: { operation: name } };
      }
      if (wiring && target && "input" in target && !Object.hasOwn(wiring.inputs ?? {}, target.input)) {
        return { code: "operationMissingInput", params: { operation: name, input: target.input } };
      }
      if (wiring) {
        for (const [param, source] of Object.entries(binding.params ?? {})) {
          if ("input" in source && !Object.hasOwn(wiring.inputs ?? {}, source.input)) {
            return { code: "operationParamMissingInput", params: { operation: name, param, input: source.input } };
          }
        }
      }
      if (wiring && platform?.handler.effect === "read" && platform.handler.target.source === "draft" &&
        !wiring.readOperationInputs?.[name]?.draft) {
        return { code: "operationMissingDraftSlot", params: { operation: name } };
      }
    }
  };
}

export function panelOperationTargetCheck(owner: ProductOwner, viewer: AssistantCredentials) {
  return operationTargetCheck(() => createActionReadAdapter(owner, viewer).objectActions());
}

export function builtinPanelOperationTargetCheck() {
  return operationTargetCheck();
}
