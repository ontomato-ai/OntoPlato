import {
  localReadRegistration,
  managedRegisteredOpsRead,
  readyPayload,
  type RegisteredDataReadRegistration,
} from "../product-panels/registered-data-read";
import type { JavaPanelReadResult } from "../product-panels/java-panel-reads";
import { panelOperationStore } from "../product-panels/operation-store";
import { workbenchManagement, type WorkbenchManagementOperation } from "@ontomato/contracts/workbench-management";
import { assertManagement } from "../../identity/management";
import { z } from "zod";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { CaseSet, TestCase } from "@ontomato/contracts/autotest";
import type { FormFieldError } from "@ontomato/contracts/form-fields";
import {
  panelFormSaveInputSchema,
  type PanelFormDescription,
  type PanelFormField,
  type PanelFormRequest,
  type PanelFormValues,
  type PanelRecord,
} from "@ontomato/contracts/panel-projection";
import {
  ADD_AUTOTEST_CASE,
  AUTOTEST_CASE_SET,
  CREATE_AUTOTEST_CASE_SET,
  DELETE_AUTOTEST_CASE_SET,
  IMPORT_AUTOTEST_CASE_SET,
} from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import type { PanelOwnerReceipt } from "../product-panels/owner-operation";
import {
  codeRefusal,
  defaultDraftInput,
  describeSchemaFields,
  doneMessage,
  inspectImpact,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
} from "../product-panels/local-operations";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import {
  addCase,
  CASE_SET_NAME_MAX_LENGTH,
  createEmptyCaseSet,
  deleteCaseSet,
  getCaseSet,
  importCaseSet,
  InvalidCaseSetImport,
  isValidCaseId,
  listCaseSets,
  parseCaseSetImportPayload,
  updateCaseSet,
} from "../../platform/diagnosis/autotest/cases/repository";
import { loadEvaluationProtocol } from "../../platform/diagnosis/autotest/evaluation/conclusion-parser";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type { ProductOwner } from "../product-governance/service-authentication";
import type {
  PanelImpactInspector,
  PanelOperationAvailability,
  PanelOperationFactsRead,
  PanelOperationHost,
  PanelOperationInputForm,
  PanelRecordTarget,
  PanelWriteServerOperation,
} from "../product-panels/server-operations";

import { applySubmittedFields } from "../product-panels/submitted-form-values";

export type AutotestCaseEditMode = "form" | "json";
type CaseSetFormInputs = Partial<Pick<PanelFormRequest, "values" | "changedField">> & {
  editMode?: AutotestCaseEditMode;
};

const SAVE_AUTOTEST_CASE_SET = `${AUTOTEST_CASE_SET}.save`;

const emptySchema = z.object({}).strict();

const createCaseSetInputSchema = z.object({
  name: z.string().trim().min(1).max(CASE_SET_NAME_MAX_LENGTH),
}).strict();

const createCaseSetRuntimeInputSchema = z.object({
  name: z.string(),
}).strict();

const createCaseSetResultSchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
}).strict();

const importCaseSetInputSchema = z.object({
  name: z.string().trim().min(1).max(CASE_SET_NAME_MAX_LENGTH),
  content: z.string().min(1),
  format: z.enum(["auto", "json", "csv"]).optional(),
}).strict();

const importCaseSetRuntimeInputSchema = z.object({
  name: z.string(),
  content: z.string().min(1),
  format: z.enum(["auto", "json", "csv"]).optional(),
}).strict();

const importCaseSetResultSchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  caseCount: z.number().int().nonnegative(),
  warnings: z.array(z.string()),
}).strict();

const saveCaseSetInputSchema = panelFormSaveInputSchema.omit({ revision: true }).strict();

const addCaseInputSchema = z.object({
  caseSetId: z.string().min(1).optional(),
  newCaseSetName: z.string().optional(),
  question: z.string(),
  judgment: z.string(),
  expectedAnswer: z.string().optional(),
  expectedLogic: z.string().optional(),
}).strict();
type AddCaseInput = z.infer<typeof addCaseInputSchema>;

const addCaseResultSchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  caseId: z.string().min(1),
  caseCount: z.number().int().positive(),
}).strict();

const saveCaseSetResultSchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  caseCount: z.number().int().nonnegative(),
}).strict();

const editableCaseSchema = z.object({
  caseId: z.string().trim().min(1),
  question: z.string().trim().min(1),
  expectedAnswer: z.string().optional(),
  expectedLogic: z.string().optional(),
  judgment: z.string().optional(),
}).strict();

const caseSetFormValuesSchema = z.object({
  name: z.string().trim().min(1).max(CASE_SET_NAME_MAX_LENGTH),
  cases: z.array(editableCaseSchema),
}).strict();

function validateCaseSetName(
  rawName: unknown,
  field: string,
  locale: string | undefined,
): { name: string; error?: FormFieldError } {
  const name = typeof rawName === "string" ? rawName.trim() : "";
  if (!name) {
    return {
      name,
      error: {
        field,
        code: "required",
        message: tForLocale(locale, "panels.ops.caseSets.errors.nameRequired"),
      },
    };
  }
  if (name.length > CASE_SET_NAME_MAX_LENGTH) {
    return {
      name,
      error: {
        field,
        code: "value_too_long",
        message: tForLocale(locale, "panels.ops.caseSets.errors.nameTooLong", { max: CASE_SET_NAME_MAX_LENGTH }),
      },
    };
  }
  return { name };
}

function defaultJudgmentText(locale?: string): string {
  try {
    return loadEvaluationProtocol().defaultJudgment;
  } catch {
    return tForLocale(locale, "panels.ops.caseSets.defaultJudgment");
  }
}

function toEditableCases(cases: readonly TestCase[], locale?: string): Record<string, RuntimeJsonValue>[] {
  const fallbackJudgment = defaultJudgmentText(locale);
  return cases.map((item) => ({
    caseId: item.caseId,
    question: item.question,
    expectedAnswer: item.expectedAnswer ?? "",
    expectedLogic: item.expectedLogic ?? "",
    judgment: item.judgment?.trim() || fallbackJudgment,
  }));
}

function toInitialFormValues(caseSet: CaseSet, locale?: string): PanelFormValues {
  return {
    name: caseSet.name,
    cases: toEditableCases(caseSet.cases, locale),
  };
}

function validateAndNormalizeCaseSetDraft(
  raw: Record<string, unknown>,
  locale: string | undefined,
  editMode: AutotestCaseEditMode,
): { name: string; cases: TestCase[]; errors: FormFieldError[] } {
  const errors: FormFieldError[] = [];
  const fallbackJudgment = defaultJudgmentText(locale);

  const { name, error: nameError } = validateCaseSetName(raw.name, "/name", locale);
  if (nameError) {
    errors.push(nameError);
  }

  const normalizedCases: TestCase[] = [];
  if (!Array.isArray(raw.cases)) {
    errors.push({
      field: "/cases",
      code: "invalid_array",
      message: tForLocale(locale, "panels.ops.caseSets.errors.casesMustBeArray"),
    });
    return { name, cases: normalizedCases, errors };
  }

  const firstCaseIdIndex = new Map<string, number>();
  const duplicateMarkedIndices = new Set<number>();
  const caseField = (index: number, key?: string) => {
    if (editMode === "json") return "/cases";
    return key ? `/cases/${index}/${key}` : `/cases/${index}`;
  };

  for (let i = 0; i < raw.cases.length; i++) {
    const entry = raw.cases[i];
    const index = i + 1;
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      errors.push({
        field: caseField(i),
        code: "invalid_object",
        message: tForLocale(locale, "panels.ops.caseSets.errors.caseMustBeObject", { index }),
      });
      continue;
    }

    const obj = entry as Record<string, unknown>;
    const caseId = obj.caseId == null ? "" : String(obj.caseId).trim();
    const question = obj.question == null ? "" : String(obj.question).trim();
    const expectedAnswer = obj.expectedAnswer == null ? "" : String(obj.expectedAnswer);
    const expectedLogic = obj.expectedLogic == null ? "" : String(obj.expectedLogic);
    const rawJudgment = obj.judgment == null ? "" : String(obj.judgment).trim();

    if (!caseId) {
      errors.push({
        field: caseField(i, "caseId"),
        code: "required",
        message: tForLocale(locale, "panels.ops.caseSets.errors.caseIdRequired", { index }),
      });
    } else if (!isValidCaseId(caseId)) {
      errors.push({
        field: caseField(i, "caseId"),
        code: "invalid_format",
        message: tForLocale(locale, "panels.ops.caseSets.errors.caseIdInvalid", { index }),
      });
    } else if (firstCaseIdIndex.has(caseId)) {
      const firstIndex = firstCaseIdIndex.get(caseId)!;
      if (editMode === "form" && !duplicateMarkedIndices.has(firstIndex)) {
        duplicateMarkedIndices.add(firstIndex);
        errors.push({
          field: caseField(firstIndex, "caseId"),
          code: "already_exists",
          message: tForLocale(locale, "panels.ops.caseSets.errors.caseIdDuplicate", { caseId, index: firstIndex + 1 }),
        });
      }
      duplicateMarkedIndices.add(i);
      errors.push({
        field: caseField(i, "caseId"),
        code: "already_exists",
        message: tForLocale(locale, "panels.ops.caseSets.errors.caseIdDuplicate", { caseId, index }),
      });
    } else {
      firstCaseIdIndex.set(caseId, i);
    }

    if (!question) {
      errors.push({
        field: caseField(i, "question"),
        code: "required",
        message: tForLocale(locale, "panels.ops.caseSets.errors.questionRequired", { index }),
      });
    }

    normalizedCases.push({
      caseId,
      question,
      ...(expectedAnswer.trim() ? { expectedAnswer } : {}),
      ...(expectedLogic.trim() ? { expectedLogic } : {}),
      judgment: rawJudgment || fallbackJudgment,
    });
  }

  return { name, cases: normalizedCases, errors };
}

function buildCaseSetFormDescription(
  caseSet: CaseSet,
  inputs: CaseSetFormInputs,
  locale?: string,
): PanelFormDescription {
  const editMode: AutotestCaseEditMode = inputs.editMode === "json" ? "json" : "form";
  const fallbackJudgment = defaultJudgmentText(locale);
  const base = toInitialFormValues(caseSet, locale);
  const draft: PanelFormValues = inputs.values
    ? { ...base, ...inputs.values }
    : base;
  const evaluated = inputs.values
    ? validateAndNormalizeCaseSetDraft(draft, locale, editMode)
    : null;

  // Single canonical `/cases` field: switches control kind between `object-array` (form mode)
  // and `{ kind: "code", language: "json" }` (JSON mode) without duplicating fields.
  const casesField: PanelFormField = {
    path: "/cases",
    label: tForLocale(locale, "panels.ops.caseSets.fields.cases"),
    help: tForLocale(
      locale,
      editMode === "json"
        ? "panels.ops.caseSets.fields.casesJsonHelp"
        : "panels.ops.caseSets.fields.casesFormHelp",
    ),
    required: false,
    readOnly: false,
    valueSchema: cachedZodToRuntimeJsonSchema(z.array(editableCaseSchema)),
    control: editMode === "json"
      ? { kind: "code", language: "json" }
      : {
          kind: "object-array",
          itemKeyPath: "/caseId",
          defaultItem: {
            caseId: "",
            question: "",
            expectedAnswer: "",
            expectedLogic: "",
            judgment: fallbackJudgment,
          },
          itemFields: [
            {
              path: "/caseId",
              label: tForLocale(locale, "panels.ops.fields.caseId"),
              required: true,
              readOnly: false,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1)),
              control: { kind: "text", placeholder: "case-1" },
            },
            {
              path: "/question",
              label: tForLocale(locale, "panels.ops.fields.question"),
              required: true,
              readOnly: false,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1)),
              control: { kind: "text", multiline: true, rows: 3 },
            },
            {
              path: "/expectedAnswer",
              label: tForLocale(locale, "panels.ops.caseSets.fields.expectedAnswer"),
              required: false,
              readOnly: false,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: {
                kind: "text",
                multiline: true,
                rows: 2,
                placeholder: tForLocale(locale, "panels.ops.caseSets.fields.expectedAnswerPlaceholder"),
              },
            },
            {
              path: "/judgment",
              label: tForLocale(locale, "panels.ops.caseSets.fields.judgment"),
              help: tForLocale(locale, "panels.ops.caseSets.fields.judgmentHelp", { defaultJudgment: fallbackJudgment }),
              required: false,
              readOnly: false,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: {
                kind: "text",
                multiline: true,
                rows: 2,
                placeholder: fallbackJudgment,
              },
            },
            {
              path: "/expectedLogic",
              label: tForLocale(locale, "panels.ops.caseSets.fields.expectedLogic"),
              required: false,
              readOnly: false,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: {
                kind: "text",
                multiline: true,
                rows: 4,
                placeholder: tForLocale(locale, "panels.ops.caseSets.fields.expectedLogicPlaceholder"),
              },
            },
          ],
        },
  };

  const fields: PanelFormField[] = [
    {
      path: "/name",
      label: tForLocale(locale, "panels.ops.caseSets.fields.name"),
      required: true,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1).max(CASE_SET_NAME_MAX_LENGTH)),
      control: {
        kind: "text",
        placeholder: tForLocale(locale, "panels.ops.caseSets.fields.namePlaceholder"),
      },
    },
    casesField,
  ];

  return {
    values: draft,
    fields,
    errors: evaluated ? evaluated.errors : [],
    save: {
      method: "PUT",
      path: `/api/observe/autotest/case-sets/${encodeURIComponent(caseSet.id)}`,
      bodySchema: cachedZodToRuntimeJsonSchema(caseSetFormValuesSchema),
    },
  };
}

async function requireOwnedCaseSet(
  operation: WorkbenchManagementOperation,
  owner: ProductOwner,
  viewer: AssistantCredentials,
  id: string,
): Promise<{ domainId: string; caseSet: CaseSet }> {
  await assertManagement(operation, owner, viewer);
  const { domainId } = owner;
  return {
    domainId,
    caseSet: ownedCaseSet(id, domainId, viewer.locale, tForLocale(viewer.locale, "panels.ops.caseSets.errors.invalidId")),
  };
}

function ownedCaseSet(id: string, domainId: string, locale?: string, invalidIdMessage = "Invalid case set id"): CaseSet {
  if (!isValidCaseId(id)) {
    throw new HttpError(400, invalidIdMessage);
  }
  const caseSet = getCaseSet(id, domainId);
  if (!caseSet) {
    throw new HttpError(404, tForLocale(locale, "panels.ops.caseSets.errors.notFound"), "NOT_FOUND");
  }
  return caseSet;
}

function caseSetRecord(
  item: { id: string; name: string; caseCount: number; createdAt: string; updatedAt: string },
  locale?: string,
): PanelRecord {
  const caseCountText = tForLocale(locale, "panels.ops.caseSets.caseCount", { count: item.caseCount });
  return {
    className: AUTOTEST_CASE_SET,
    primaryKey: item.id,
    label: item.name,
    subtitle: caseCountText,
    fields: {
      id: item.id,
      name: item.name,
      caseCount: item.caseCount,
      caseCountText,
      createdAt: item.createdAt,
      updatedAt: item.updatedAt,
    },
    fieldLabels: {
      name: tForLocale(locale, "panels.ops.caseSets.fields.name"),
      caseCountText: tForLocale(locale, "panels.ops.caseSets.fields.caseCount"),
      createdAt: tForLocale(locale, "panels.ops.fields.createdAt"),
      updatedAt: tForLocale(locale, "panels.ops.fields.updatedAt"),
    },
    outputs: {
      caseCount: item.caseCount,
    },
  };
}

function autotestCaseSetReads(owner: ProductOwner, locale: string | undefined, requireAccess: () => Promise<void> | void) {
  return {
    async list(params: { search?: string } = {}): Promise<PanelRecord[]> {
      await requireAccess();
      const { domainId } = owner;
      const query = params.search?.trim().toLowerCase() ?? "";
      return listCaseSets(domainId)
        .filter((item) => !query || item.name.toLowerCase().includes(query) || item.id.toLowerCase().includes(query))
        .map((item) => caseSetRecord(item, locale));
    },

    async record(id: string): Promise<PanelRecord> {
      await requireAccess();
      const caseSet = ownedCaseSet(id, owner.domainId, locale);
      return caseSetRecord(
        {
          id: caseSet.id,
          name: caseSet.name,
          caseCount: caseSet.cases.length,
          createdAt: caseSet.createdAt,
          updatedAt: caseSet.updatedAt,
        },
        locale,
      );
    },

    async form(id: string, inputs: CaseSetFormInputs = {}): Promise<PanelFormDescription> {
      await requireAccess();
      const caseSet = ownedCaseSet(id, owner.domainId, locale);
      return buildCaseSetFormDescription(caseSet, inputs, locale);
    },
  };
}

export function createRegisteredAutotestCaseSetReadAdapter(owner: ProductOwner, locale: string | undefined, javaFacts: unknown) {
  return autotestCaseSetReads(owner, locale, () => {
    z.literal(workbenchManagement.opsCaseSetsRead.id).parse(javaFacts);
  });
}

const caseSetWriteAccessSchema = z.object({ create: z.boolean(), change: z.boolean() }).strict();
type CaseSetWriteAccess = z.infer<typeof caseSetWriteAccessSchema>;

const writeAccessOf = (result: JavaPanelReadResult) => caseSetWriteAccessSchema.parse(readyPayload(result).payload);

/** The reader's rights to create and to edit case sets, as the authorization owner decides them. */
const caseSetWriteAccess: PanelOperationFactsRead<CaseSetWriteAccess> = {
  reads: [{ call: { type: AUTOTEST_CASE_SET, name: "writeAccess", parameters: {} } }],
  facts: ([result]) => writeAccessOf(result!),
};

/**
 * What the reader fills in to add one case: a set of the reader's own domain, or a new one by name where the reader may
 * create sets, then the question, the required judgment criteria and the optional expectations.
 */
const addCaseInputForm: PanelOperationInputForm = {
  reads: caseSetWriteAccess.reads,
  schema([result], { owner, locale }) {
    const sets = listCaseSets(owner.domainId);
    const text = (key: string, format?: "textarea") =>
      ({ type: "string", title: tForLocale(locale, key), ...(format && { format }) });
    return {
      type: "object",
      properties: {
        ...(sets.length > 0 && {
          caseSetId: { ...text("panels.ops.fields.caseSet"), oneOf: sets.map(set => ({ const: set.id, title: set.name })) },
        }),
        ...(writeAccessOf(result!).create && {
          newCaseSetName: {
            type: "string", title: tForLocale(locale, "panels.ops.caseSets.fields.newCaseSetName"),
            description: tForLocale(locale, "panels.ops.caseSets.fields.newCaseSetNameHint"),
            maxLength: CASE_SET_NAME_MAX_LENGTH,
          },
        }),
        question: { ...text("panels.ops.fields.question", "textarea"), minLength: 1 },
        judgment: { ...text("panels.ops.caseSets.fields.judgment", "textarea"), minLength: 1 },
        expectedAnswer: text("panels.ops.caseSets.fields.expectedAnswer", "textarea"),
        expectedLogic: text("panels.ops.caseSets.fields.expectedLogic", "textarea"),
      },
      required: ["question", "judgment"],
      additionalProperties: false,
    };
  },
};

function caseSetWriteAvailability(right: keyof CaseSetWriteAccess, reasonKey: string): PanelOperationAvailability<CaseSetWriteAccess> {
  return {
    shared: caseSetWriteAccess,
    refuse: ({ shared, locale }) => shared[right] ? undefined : { reason: tForLocale(locale, reasonKey) },
  };
}

/** Adding one case names exactly one set (an existing one, or a new one by name) and states its question and judgment. */
function addCaseErrors(input: AddCaseInput, locale?: string): FormFieldError[] {
  const errors: FormFieldError[] = [];
  const required = (field: string, key: string) =>
    errors.push({ field, code: "required", message: tForLocale(locale, `panels.ops.caseSets.errors.${key}`) });
  const trimmedNewName = input.newCaseSetName?.trim() ?? "";
  if (Boolean(trimmedNewName) === Boolean(input.caseSetId)) required("/caseSetId", "caseSetChoice");
  if (trimmedNewName.length > CASE_SET_NAME_MAX_LENGTH) {
    errors.push({
      field: "/newCaseSetName",
      code: "value_too_long",
      message: tForLocale(locale, "panels.ops.caseSets.errors.nameTooLong", { max: CASE_SET_NAME_MAX_LENGTH }),
    });
  }
  if (!input.question.trim()) required("/question", "newCaseQuestionRequired");
  if (!input.judgment.trim()) required("/judgment", "newCaseJudgmentRequired");
  return errors;
}

async function caseSetLabel(host: PanelOperationHost, { primaryKey }: PanelRecordTarget): Promise<string> {
  if (!isValidCaseId(primaryKey)) return primaryKey;
  return getCaseSet(primaryKey, host.initiator.owner.domainId)?.name ?? primaryKey;
}

const inspectCaseSetDeletion: PanelImpactInspector["inspect"] = async (host, calls) => {
  const target = calls[0]!.target as PanelRecordTarget;
  const { caseSet } = await requireOwnedCaseSet(
    workbenchManagement.opsCaseSetsDelete,
    host.initiator.owner,
    host.initiator.credentials,
    target.primaryKey,
  );
  return {
    summary: tForLocale(host.locale, "panels.ops.caseSets.confirmDelete", {
      name: caseSet.name, count: caseSet.cases.length,
    }),
    objects: [{ target: { objectType: AUTOTEST_CASE_SET, primaryKey: caseSet.id }, label: caseSet.name }],
    total: 1,
  };
};

async function createCaseSet({ executor: { owner, credentials }, locale }: PanelOperationHost,
  input: Record<string, unknown>): Promise<PanelOwnerReceipt> {
  await assertManagement(workbenchManagement.opsCaseSetsCreate, owner, credentials);
  const { name, error } = validateCaseSetName((input as z.infer<typeof createCaseSetRuntimeInputSchema>).name, "/name", locale);
  if (error) {
    return { kind: "refusal", code: "INVALID_AUTOTEST_CASE_SET", message: error.message, errors: [error] };
  }
  const created = createEmptyCaseSet(name, owner.domainId);
  return { kind: "success", data: { id: created.id, name: created.name } };
}

async function importCaseSetDraft({ executor: { owner, credentials }, locale }: PanelOperationHost,
  input: Record<string, unknown>): Promise<PanelOwnerReceipt> {
  await assertManagement(workbenchManagement.opsCaseSetsImport, owner, credentials);
  const { name: rawName, content, format } = input as z.infer<typeof importCaseSetRuntimeInputSchema>;
  const { name, error } = validateCaseSetName(rawName, "/name", locale);
  if (error) {
    return { kind: "refusal", code: "INVALID_AUTOTEST_CASE_SET", message: error.message, errors: [error] };
  }
  try {
    const payload = parseCaseSetImportPayload(content, format ?? "auto");
    const { caseSet, warnings } = importCaseSet(name, payload, owner.domainId);
    const caseCount = caseSet.cases.length;
    const message = tForLocale(locale, warnings.length
      ? "panels.ops.caseSets.done.importedWithWarnings" : "panels.ops.caseSets.done.imported",
    { name: caseSet.name, count: caseCount, warnings: warnings.length });
    return { kind: "success", data: { id: caseSet.id, name: caseSet.name, caseCount, warnings }, message };
  } catch (error) {
    if (!(error instanceof InvalidCaseSetImport)) throw error;
    return { kind: "refusal", code: "INVALID_CASE_SET_IMPORT", message: error.message };
  }
}

async function saveCaseSetDraft(host: PanelOperationHost, { primaryKey }: PanelRecordTarget,
  input: Record<string, unknown>): Promise<PanelOwnerReceipt> {
  const { values, submittedFields } = input as z.infer<typeof saveCaseSetInputSchema>;
  const { domainId, caseSet } = await requireOwnedCaseSet(
    workbenchManagement.opsCaseSetsChange, host.executor.owner, host.executor.credentials, primaryKey,
  );
  const currentValues = toInitialFormValues(caseSet, host.locale);
  const mergedValues = submittedFields !== undefined
    ? applySubmittedFields(currentValues, values, submittedFields)
    : { ...currentValues, ...values };
  const evaluated = validateAndNormalizeCaseSetDraft(mergedValues, host.locale, "form");
  if (evaluated.errors.length > 0) {
    return {
      kind: "refusal", code: "INVALID_AUTOTEST_CASE_SET",
      message: evaluated.errors[0]!.message, errors: evaluated.errors,
    };
  }
  const updated = updateCaseSet(caseSet.id, domainId, { name: evaluated.name, cases: evaluated.cases });
  if (!updated) throw new HttpError(404, tForLocale(host.locale, "panels.ops.caseSets.errors.notFound"), "NOT_FOUND");
  return { kind: "success", data: { id: updated.id, name: updated.name, caseCount: updated.cases.length } };
}

async function removeCaseSet(host: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  const { domainId, caseSet } = await requireOwnedCaseSet(
    workbenchManagement.opsCaseSetsDelete, host.executor.owner, host.executor.credentials, primaryKey,
  );
  if (!deleteCaseSet(caseSet.id, domainId)) {
    throw new HttpError(404, tForLocale(host.locale, "panels.ops.caseSets.errors.notFound"), "NOT_FOUND");
  }
}

async function appendCase(host: PanelOperationHost,
  input: Record<string, unknown>, intentId: string): Promise<PanelOwnerReceipt> {
  // Adding a question to a test case set is the reader's own step.
  const record = await panelOperationStore.get(host.initiator.owner, intentId);
  if (record.kind === "current" && record.intent.source.kind === "agent-page") {
    return { kind: "refusal", code: "FORBIDDEN", message: tForLocale(host.locale, "panels.ops.caseSets.errors.readerAddsCases") };
  }
  const draft = input as AddCaseInput;
  const errors = addCaseErrors(draft, host.locale);
  if (errors.length > 0) return { kind: "refusal", code: "INVALID_AUTOTEST_CASE", message: errors[0]!.message, errors };
  const { owner, credentials } = host.executor;
  await assertManagement(workbenchManagement.opsCaseSetsChange, owner, credentials);
  const name = draft.newCaseSetName?.trim();
  if (name) await assertManagement(workbenchManagement.opsCaseSetsCreate, owner, credentials);
  else if (!isValidCaseId(draft.caseSetId!)) {
    throw new HttpError(400, tForLocale(host.locale, "panels.ops.caseSets.errors.invalidId"));
  }
  const added = addCase(owner.domainId, name ? { name } : { id: draft.caseSetId! }, {
    question: draft.question.trim(),
    judgment: draft.judgment.trim(),
    ...(draft.expectedAnswer?.trim() ? { expectedAnswer: draft.expectedAnswer } : {}),
    ...(draft.expectedLogic?.trim() ? { expectedLogic: draft.expectedLogic } : {}),
  });
  if (!added) throw new HttpError(404, tForLocale(host.locale, "panels.ops.caseSets.errors.notFound"), "NOT_FOUND");
  const { caseSet, caseId } = added;
  return {
    kind: "success",
    data: {
      id: caseSet.id, name: caseSet.name, caseId, caseCount: caseSet.cases.length,
      ...(name ? { createdCaseSetId: caseSet.id } : {}),
    },
  };
}

const caseSetTargetSchema = selectedTargetSchema(AUTOTEST_CASE_SET);
const caseSetNameField = { titleKey: "panels.ops.caseSets.fields.name", descriptionKey: "panels.ops.caseSets.fields.nameHint" };
const importDescription = importCaseSetInputSchema.extend({ format: importCaseSetInputSchema.shape.format.default("auto") });
const createCaseSetAvailability = caseSetWriteAvailability("create", "panels.ops.caseSets.errors.createForbidden");
const changeCaseSetAvailability = caseSetWriteAvailability("change", "panels.ops.caseSets.errors.changeForbidden");

function hostLocale(host: PanelOperationHost) {
  return host.locale ?? host.executor.credentials.locale;
}

export const caseSetOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: CREATE_AUTOTEST_CASE_SET,
    binding: { kind: "PlatformOperation", id: CREATE_AUTOTEST_CASE_SET },
    labelKey: "panels.ops.caseSets.actions.create",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_CASE_SET,
    targetSchema: z.null(),
    managementPermissions: [workbenchManagement.opsCaseSetsCreate.id],
    availability: createCaseSetAvailability,
    describeLocalInputSchema: (locale?: string) => describeSchemaFields(createCaseSetInputSchema, { name: caseSetNameField }, locale),
    inputSchema: createCaseSetRuntimeInputSchema,
    resultSchema: createCaseSetResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const receipt = await createCaseSet(host, createCaseSetRuntimeInputSchema.parse(input));
        if (receipt.kind !== "success") return receipt;
        const data = createCaseSetResultSchema.parse(receipt.data);
        const created = { objectType: AUTOTEST_CASE_SET, primaryKey: data.id };
        return {
          kind: "success",
          data,
          created,
          message: receipt.message ?? tForLocale(hostLocale(host), "panels.ops.caseSets.done.created", { name: data.name }),
          affected: { objects: [created], objectTypes: [AUTOTEST_CASE_SET] },
        };
      }, codeRefusal("CREATE_CASE_SET_REFUSED"));
    },
  },
  {
    handlerRef: IMPORT_AUTOTEST_CASE_SET,
    binding: { kind: "PlatformOperation", id: IMPORT_AUTOTEST_CASE_SET },
    labelKey: "panels.ops.caseSets.actions.import",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_CASE_SET,
    targetSchema: z.null(),
    managementPermissions: [workbenchManagement.opsCaseSetsImport.id],
    describeLocalInputSchema: (locale?: string) => describeSchemaFields(importDescription, {
      name: caseSetNameField,
      format: { titleKey: "panels.ops.caseSets.fields.importFormat", descriptionKey: "panels.ops.caseSets.fields.importFormatHint" },
      content: {
        titleKey: "panels.ops.caseSets.fields.importContent", descriptionKey: "panels.ops.caseSets.fields.importContentHint", format: "textarea",
      },
    }, locale),
    inputSchema: importCaseSetRuntimeInputSchema,
    resultSchema: importCaseSetResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const receipt = await importCaseSetDraft(host, importCaseSetRuntimeInputSchema.parse(input));
        if (receipt.kind !== "success") return receipt;
        const data = importCaseSetResultSchema.parse(receipt.data);
        const created = { objectType: AUTOTEST_CASE_SET, primaryKey: data.id };
        return {
          kind: "success",
          data,
          created,
          ...(receipt.message !== undefined && { message: receipt.message }),
          affected: { objects: [created], objectTypes: [AUTOTEST_CASE_SET] },
        };
      }, codeRefusal("IMPORT_CASE_SET_REFUSED"));
    },
  },
  {
    handlerRef: SAVE_AUTOTEST_CASE_SET,
    binding: { kind: "PlatformObjectType", id: AUTOTEST_CASE_SET },
    labelKey: "panels.ops.caseSets.actions.save",
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_CASE_SET,
    targetSchema: caseSetTargetSchema,
    managementPermissions: [workbenchManagement.opsCaseSetsChange.id],
    availability: changeCaseSetAvailability,
    inputSchema: saveCaseSetInputSchema,
    resultSchema: saveCaseSetResultSchema,
    draftInput: defaultDraftInput,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const receipt = await saveCaseSetDraft(host, target as PanelRecordTarget, saveCaseSetInputSchema.parse(input));
        if (receipt.kind !== "success") return receipt;
        const data = saveCaseSetResultSchema.parse(receipt.data);
        return {
          kind: "success",
          data,
          message: receipt.message ?? tForLocale(hostLocale(host), "panels.ops.caseSets.done.saved", { name: data.name }),
          affected: { objects: [{ objectType: AUTOTEST_CASE_SET, primaryKey: data.id }], objectTypes: [AUTOTEST_CASE_SET] },
        };
      }, codeRefusal("SAVE_CASE_SET_REFUSED"));
    },
  },
  {
    handlerRef: ADD_AUTOTEST_CASE,
    binding: { kind: "PlatformOperation", id: ADD_AUTOTEST_CASE },
    labelKey: "panels.ops.caseSets.actions.addCase",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_CASE_SET,
    targetSchema: z.null(),
    managementPermissions: [workbenchManagement.opsCaseSetsChange.id, workbenchManagement.opsCaseSetsCreate.id],
    availability: changeCaseSetAvailability,
    inputForm: addCaseInputForm,
    inputSchema: addCaseInputSchema,
    resultSchema: addCaseResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>, intentId: string) {
      return runWithHttpRefusal(async () => {
        const receipt = await appendCase(host, addCaseInputSchema.parse(input), intentId);
        if (receipt.kind !== "success") return receipt;
        const { id, name, caseId, caseCount, createdCaseSetId } = receipt.data;
        const data = addCaseResultSchema.parse({ id, name, caseId, caseCount });
        return {
          kind: "success",
          data,
          ...(typeof createdCaseSetId === "string" && { created: { objectType: AUTOTEST_CASE_SET, primaryKey: createdCaseSetId } }),
          message: receipt.message ?? tForLocale(hostLocale(host), "panels.ops.caseSets.done.caseAdded", { name: data.name }),
          affected: { objects: [{ objectType: AUTOTEST_CASE_SET, primaryKey: data.id }], objectTypes: [AUTOTEST_CASE_SET] },
        };
      }, error => ({
        kind: "refusal",
        code: error.code ?? "ADD_CASE_REFUSED",
        message: error.message || tForLocale(host.locale, "panels.ops.caseSets.errors.saveFailed"),
      }));
    },
  },
  {
    handlerRef: DELETE_AUTOTEST_CASE_SET,
    binding: { kind: "PlatformOperation", id: DELETE_AUTOTEST_CASE_SET },
    labelKey: "panels.ops.caseSets.actions.delete",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: AUTOTEST_CASE_SET,
    targetInput: "caseSet",
    targetSchema: caseSetTargetSchema,
    targetLabel: caseSetLabel,
    done: doneMessage("panels.ops.caseSets.done.deleted"),
    managementPermissions: [workbenchManagement.opsCaseSetsDelete.id],
    inspectImpact: inspectImpact(DELETE_AUTOTEST_CASE_SET, inspectCaseSetDeletion),
    inputSchema: emptySchema,
    resultSchema: emptySchema,
    execute(host, target) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        await removeCaseSet(host, recordTarget);
        const removed = targetIdentity(recordTarget);
        return {
          kind: "success",
          data: {},
          affected: { objects: [removed], objectTypes: [AUTOTEST_CASE_SET], removed: [removed] },
        };
      }, codeRefusal("DELETE_CASE_SET_REFUSED"));
    },
  },
];

export const autotestCaseSetDataReadRegistrations: RegisteredDataReadRegistration[] = [
  localReadRegistration(AUTOTEST_CASE_SET, "list",
    managedRegisteredOpsRead(createRegisteredAutotestCaseSetReadAdapter, (reads, _key, params) =>
      reads.list({ search: params.search as string | undefined }))),
  localReadRegistration(AUTOTEST_CASE_SET, "record",
    managedRegisteredOpsRead(createRegisteredAutotestCaseSetReadAdapter, (reads, key) => reads.record(key))),
  localReadRegistration(AUTOTEST_CASE_SET, "form",
    managedRegisteredOpsRead(createRegisteredAutotestCaseSetReadAdapter, (reads, key, params) =>
      reads.form(key, params as NonNullable<Parameters<typeof reads.form>[1]>))),
];
