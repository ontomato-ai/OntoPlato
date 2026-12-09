import { epistemePost, queryKnowledge } from "../episteme/service";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelReadParameterSchemas } from "@ontomato/contracts/panel-projection";
import { OBJECT_TYPE } from "@ontomato/contracts/platform-object-types";
import { HttpError } from "../../utils/errors";
import {
  customerClassPageRequest, customerObjectRecordCall, customerQueryParams,
  prepareCustomerNeighborsRead,
  presentCustomerCreateForm, presentCustomerEditForm,
} from "../ontology-model/customer-reads";
import { defaultRegisteredJavaCall, ownerReadPlan, readyPayload, RegisteredDataReadFailure, type RegisteredDataReadContext, type RegisteredDataReadRegistration } from "./registered-data-read";
import { panelMemberReadRefusal } from "./data-reads";
import type { JavaPanelReadResult } from "./java-panel-reads";
import { formParams, type PanelReadSelection } from "./registered-data-read";

const passThrough = (payload: unknown) => payload;
const customerReadErrors = { messageOnlyCodes: ["OBJECT_TYPE_NOT_FOUND", "OBJECT_NOT_FOUND", "CUSTOMER_OBJECT_READ_FAILED"] };

function prepareRead(method: string, type: string, parameters: object, present: (payload: unknown) => unknown) {
  return { call: { type, name: method, parameters: runtimeJsonObjectSchema.parse(parameters) }, present };
}

function prepareCustomerObjectRead(selection: PanelReadSelection, params: Record<string, unknown>, locale?: string) {
  const { kind, typeId, method } = selection;
  const read = (type: string, parameters: object, present: (payload: unknown) => unknown) =>
    prepareRead(method, type, parameters, present);

  if (kind === "customer") {
    const type = "customer:ObjectType";
    if (method === "query")
      return read(type, customerClassPageRequest(typeId, customerQueryParams(params)), passThrough);
    if (method === "createForm") {
      const form = formParams(params);
      return read(type, { className: typeId }, raw => presentCustomerCreateForm(typeId, raw, form, locale));
    }
    if (method === "record" || method === "form") {
      const primaryKey = selection.primaryKey!;
      if (method === "record") return {
        call: customerObjectRecordCall(typeId, primaryKey),
        present: passThrough,
      };
      const form = formParams(params);
      return read(type, { className: typeId, primaryKey }, raw => presentCustomerEditForm(typeId, primaryKey, raw, form, locale));
    }
    return;
  }

  if (typeId !== OBJECT_TYPE) return;
  if (method === "instances") {
    const className = panelReadParameterSchemas.className.parse(params.className);
    return read(typeId, customerClassPageRequest(className, customerQueryParams(params)), passThrough);
  }
  if (method === "instanceRecord") {
    const { className, primaryKey } = panelReadParameterSchemas.graphNode.parse(params.object);
    return read(typeId, { className, primaryKey }, passThrough);
  }
}

export function prepareCustomerDataRead(selection: PanelReadSelection, params: Record<string, unknown>, locale?: string) {
  const { kind, typeId, method } = selection;
  if (kind === "customer" && method === "neighbors") return prepareCustomerNeighborsRead(typeId, params, locale);
  return prepareCustomerObjectRead(selection, params, locale);
}


async function customerRegisteredPlan(context: RegisteredDataReadContext) {
  if (context.selection.typeId === OBJECT_TYPE && context.selection.method === "instanceKnowledge") {
    const object = panelReadParameterSchemas.graphNode.parse(context.params.object);
    return { reads: [], async present() {
      const caller = { ...context.owner, credentials: context.credentials };
      const capabilities = await epistemePost(caller, "read-capabilities", {});
      if (!capabilities.passage) return [];
      await epistemePost(caller, "check-object", { class_name: object.className, object_id: object.primaryKey });
      const spaces = await queryKnowledge(caller, "space");
      const rows = [];
      for (const space of spaces) {
        const knowledge = await epistemePost(caller, "object-knowledge", { space_id: space.id, class_name: object.className, object_id: object.primaryKey });
        if (!knowledge.passages.length) continue;
        const documentIds = [...new Set(knowledge.passages.map((passage: { document_id: string }) => passage.document_id))];
        const documents = await queryKnowledge(caller, "document", { field: "id", operator: "in", value: documentIds });
        const titles = new Map(documents.map(document => [document.id, document.title]));
        for (const passage of knowledge.passages) rows.push({ primaryKey: passage.id, className: "episteme_passage", label: String(titles.get(passage.document_id) ?? space.title),
          fields: { text: passage.text, document: passage.document_id, version: passage.version_id },
          fieldLabels: { text: context.credentials.locale?.startsWith("zh") ? "知识段落" : "Passage" },
          outputs: { sourcePath: `/episteme?documentId=${encodeURIComponent(passage.document_id)}&passageId=${encodeURIComponent(passage.id)}` } });
      }
      return rows;
    } };
  }
  const ownerRead = prepareCustomerDataRead(context.selection, context.params, context.credentials.locale);
  const base = ownerRead
    ? ownerReadPlan(ownerRead, customerReadErrors)
    : {
      reads: [{ call: defaultRegisteredJavaCall(context) }],
      present: (results: readonly JavaPanelReadResult[]) =>
        readyPayload(results[0], customerReadErrors).payload,
    };
  return {
    ...base,
    async present(results: Parameters<typeof base.present>[0], presentContext: RegisteredDataReadContext) {
      try {
        return await base.present(results, presentContext);
      } catch (error) {
        if (error instanceof HttpError) {
          const response = panelMemberReadRefusal(error);
          if (response) throw new RegisteredDataReadFailure(response);
        }
        throw error;
      }
    },
  };
}

const objectTypeInstanceReadMethods = [
  "instances",
  "instanceRecord",
  "instanceKnowledge",
] as const;

export const customerDataReadRegistrations: RegisteredDataReadRegistration[] = [
  { kind: "customer", plan: customerRegisteredPlan },
  ...objectTypeInstanceReadMethods.map(method => ({
    typeId: OBJECT_TYPE, method, plan: customerRegisteredPlan,
  })),
];
