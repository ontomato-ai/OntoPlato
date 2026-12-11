import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as panelCheck from "@ontomato/contracts/panel-check";
import {
  ADD_AUTOTEST_CASE,
  AUTOTEST_CASE_SET,
  CREATE_AUTOTEST_CASE_SET,
  DELETE_AUTOTEST_CASE_SET,
  IMPORT_AUTOTEST_CASE_SET,
} from "@ontomato/contracts/platform-object-types";
import { getCaseSet } from "../../../platform/diagnosis/autotest/cases/repository";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { HttpError } from "../../../utils/errors";
import {
  panelServerOperation,
  type PanelOperationHost,
  type PanelWriteServerOperation,
} from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";
import { createRegisteredAutotestCaseSetReadAdapter } from "../case-sets-panel";
import { tForLocale as diagnosisOperationText } from "../../../i18n";


const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  autotestDataDir: "",
}));

vi.mock("../../../identity/management", () => ({ assertManagement: mocks.assertManagement }));
vi.mock("../../../content/layout", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../content/layout")>();
  return {
    ...actual,
    skillsRoot: () => os.tmpdir(),
    domainSkillsRoot: () => os.tmpdir(),
    runtimeRoot: () => os.tmpdir(),
  };
});

vi.mock("../../../platform/diagnosis/autotest/config", () => ({
  autotestConfig: {
    get dataDir() {
      return mocks.autotestDataDir;
    },
  },
}));

const objectWrite = (ref: string) =>
  panelServerOperation(ref) as Extract<PanelWriteServerOperation, { targetType: string }>;
const globalWrite = (ref: string) =>
  panelServerOperation(ref) as Extract<PanelWriteServerOperation, { kind: "action"; targetInput?: undefined }>;

function makeHost(domainId = "domain-a", locale = "en"): PanelOperationHost {
  const actor = { owner: { domainId, userId: "user-1" }, credentials: { token: "tok", locale } };
  return {
    initiator: actor,
    executor: actor,
    locale,
    requestWorkbench: vi.fn(),
    request: vi.fn(),
  };
}

let tempRoot = "";

beforeEach(() => {
  tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "ops-case-sets-panel-"));
  mocks.autotestDataDir = path.join(tempRoot, "autotest");
  mocks.assertManagement.mockReset().mockResolvedValue(undefined);
});

afterEach(() => {
  fs.rmSync(tempRoot, { recursive: true, force: true });
});

describe("AutotestCaseSet panel reads and operations", () => {
  it("enforces management access and isolates case sets by domain", async () => {
    const createOp = globalWrite(CREATE_AUTOTEST_CASE_SET);
    const createdA = await createOp.execute(makeHost("domain-a"), null, { name: "Domain A Suite" }, "intent-a");
    expect(createdA.kind).toBe("success");
    const idA = (createdA as Extract<typeof createdA, { kind: "success" }>).created!.primaryKey;

    const createdB = await createOp.execute(makeHost("domain-b"), null, { name: "Domain B Suite" }, "intent-b");
    expect(createdB.kind).toBe("success");
    const idB = (createdB as Extract<typeof createdB, { kind: "success" }>).created!.primaryKey;

    const adapterA = createRegisteredAutotestCaseSetReadAdapter(
      { domainId: "domain-a", userId: "user-1" }, "en", workbenchManagement.opsCaseSetsRead.id,
    );

    const listA = await adapterA.list();
    expect(listA.map((item) => item.primaryKey)).toEqual([idA]);
    expect(listA[0]!.className).toBe(AUTOTEST_CASE_SET);
    expect(listA[0]!.label).toBe("Domain A Suite");

    const filtered = await adapterA.list({ search: "missing" });
    expect(filtered).toEqual([]);
    const matched = await adapterA.list({ search: "domain a" });
    expect(matched.map((item) => item.primaryKey)).toEqual([idA]);

    const recordA = await adapterA.record(idA);
    expect(recordA.outputs).toEqual({ caseCount: 0 });

    await expect(adapterA.record(idB)).rejects.toMatchObject({ status: 404 });
    await expect(adapterA.form(idB)).rejects.toMatchObject({ status: 404 });

    const denied = createRegisteredAutotestCaseSetReadAdapter(
      { domainId: "domain-a", userId: "user-1" }, "en", "wrong-approval",
    );
    await expect(denied.list()).rejects.toThrow();
  });

  it("switches /cases between object-array (form) and code(json) (json) on the single /cases path without duplicating fields", async () => {
    const importOp = globalWrite(IMPORT_AUTOTEST_CASE_SET);
    const imported = await importOp.execute(
      makeHost("domain-a"),
      null,
      {
        name: "Core Regression",
        content: JSON.stringify([
          { caseId: "c1", question: "How many orders?", expectedAnswer: "42" },
        ]),
      },
      "intent-import",
    );
    expect(imported.kind).toBe("success");
    const id = (imported as Extract<typeof imported, { kind: "success" }>).created!.primaryKey;

    const adapter = createRegisteredAutotestCaseSetReadAdapter(
      { domainId: "domain-a", userId: "user-1" }, "en", workbenchManagement.opsCaseSetsRead.id,
    );

    const formDesc = await adapter.form(id, { editMode: "form" });
    expect(formDesc.fields.map((field) => field.path)).toEqual(["/name", "/cases"]);
    const formCasesField = formDesc.fields.find((field) => field.path === "/cases")!;
    expect(formCasesField.control.kind).toBe("object-array");
    if (formCasesField.control.kind !== "object-array") throw new Error("expected object-array");
    expect(formCasesField.control.itemKeyPath).toBe("/caseId");
    expect(formCasesField.control.itemFields.map((field) => field.path)).toEqual([
      "/caseId",
      "/question",
      "/expectedAnswer",
      "/judgment",
      "/expectedLogic",
    ]);
    expect(formDesc.values.cases).toEqual([
      {
        caseId: "c1",
        question: "How many orders?",
        expectedAnswer: "42",
        expectedLogic: "",
        judgment: "有结果就算对",
      },
    ]);

    // Switching to JSON mode reuses the exact same `/cases` path and preserves unsaved draft values.
    const draftValues = {
      name: "Core Regression Draft",
      cases: [
        { caseId: "c1", question: "Updated question", expectedAnswer: "43", expectedLogic: "", judgment: "" },
      ],
    };
    const jsonDesc = await adapter.form(id, { editMode: "json", values: draftValues, changedField: null });
    expect(jsonDesc.fields.map((field) => field.path)).toEqual(["/name", "/cases"]);
    const jsonCasesField = jsonDesc.fields.find((field) => field.path === "/cases")!;
    expect(jsonCasesField.control).toEqual({ kind: "code", language: "json" });
    expect(jsonCasesField.valueSchema.type).toBe("array");
    expect(jsonDesc.values).toEqual(draftValues);
    expect(jsonDesc.errors).toEqual([]);

    // Validation errors in JSON mode attach directly to `/cases`, whereas form mode attaches to item paths.
    const duplicateDraft = {
      name: "Dup Test",
      cases: [
        { caseId: "dup", question: "Q1" },
        { caseId: "dup", question: "Q2" },
      ],
    };
    const jsonInvalid = await adapter.form(id, { editMode: "json", values: duplicateDraft, changedField: null });
    expect(jsonInvalid.errors).toEqual([
      expect.objectContaining({ field: "/cases", code: "already_exists" }),
    ]);

    const formInvalid = await adapter.form(id, { editMode: "form", values: duplicateDraft, changedField: null });
    expect(formInvalid.errors).toEqual([
      expect.objectContaining({ field: "/cases/0/caseId", code: "already_exists" }),
      expect.objectContaining({ field: "/cases/1/caseId", code: "already_exists" }),
    ]);
  });

  it("imports JSON (including legacy fields) and CSV (including quotes, commas, and BOM) and refuses malformed input", async () => {
    const importOp = globalWrite(IMPORT_AUTOTEST_CASE_SET);
    const host = makeHost("domain-a");

    const jsonOutcome = await importOp.execute(
      host,
      null,
      {
        name: "Legacy JSON",
        format: "json",
        content: JSON.stringify({
          cases: [
            { case_id: "q1", question: "Revenue?", answer: "100", logic: "SUM(amount)" },
            { case_id: "q1", question: "Duplicate id normalized" },
          ],
        }),
      },
      "intent-json",
    );
    expect(jsonOutcome.kind).toBe("success");
    const jsonData = (jsonOutcome as Extract<typeof jsonOutcome, { kind: "success" }>).data as {
      id: string;
      caseCount: number;
      warnings: string[];
    };
    expect(jsonData.caseCount).toBe(2);
    expect(jsonData.warnings.length).toBeGreaterThan(0);
    expect(jsonOutcome).toMatchObject({
      message: diagnosisOperationText(host.locale, "panels.ops.caseSets.done.importedWithWarnings", {
        name: "Legacy JSON", count: 2, warnings: jsonData.warnings.length,
      }),
    });
    const storedJson = getCaseSet(jsonData.id, "domain-a")!;
    expect(storedJson.cases.map((item) => item.caseId)).toEqual(["q1", "q1-2"]);
    expect(storedJson.cases[0]!.expectedAnswer).toBe("100");
    expect(storedJson.cases[0]!.expectedLogic).toBe("SUM(amount)");

    const csvText = `\uFEFFcase_id,question,expected_answer,judgment,expected_logic\r\ncsv-1,"What is ""Q1"", total?","1,200","Exact match","SELECT sum(x)"\r\ncsv-2,Active users?,50,,\r\n`;
    const csvOutcome = await importOp.execute(
      host,
      null,
      {
        name: "CSV Cases",
        format: "auto",
        content: csvText,
      },
      "intent-csv",
    );
    expect(csvOutcome.kind).toBe("success");
    expect(csvOutcome).toMatchObject({
      message: diagnosisOperationText(host.locale, "panels.ops.caseSets.done.imported", { name: "CSV Cases", count: 2 }),
    });
    const csvId = (csvOutcome as Extract<typeof csvOutcome, { kind: "success" }>).created!.primaryKey;
    const storedCsv = getCaseSet(csvId, "domain-a")!;
    expect(storedCsv.cases).toEqual([
      {
        caseId: "csv-1",
        question: 'What is "Q1", total?',
        expectedAnswer: "1,200",
        judgment: "Exact match",
        expectedLogic: "SELECT sum(x)",
      },
      {
        caseId: "csv-2",
        question: "Active users?",
        expectedAnswer: "50",
        judgment: undefined,
        expectedLogic: undefined,
      },
    ]);

    const badJson = await importOp.execute(
      host,
      null,
      { name: "Bad JSON", format: "auto", content: "[{\"caseId\": \"1\"" },
      "intent-bad-json",
    );
    expect(badJson).toMatchObject({
      kind: "refusal",
      code: "CASE_SET_IMPORT_INVALID_JSON",
      message: "Import content is not valid JSON.",
      details: {
        problem: {
          code: "CASE_SET_IMPORT_INVALID_JSON",
          message: "Import content is not valid JSON.",
          detail: expect.any(String),
        },
      },
    });

    const badCsvZh = await importOp.execute(
      makeHost("domain-a", "zh-CN"),
      null,
      { name: "Bad CSV", format: "csv", content: "caseId,answer\n1,42" },
      "intent-bad-csv",
    );
    expect(badCsvZh).toMatchObject({
      kind: "refusal",
      code: "CASE_SET_IMPORT_CSV_MISSING_QUESTION_COLUMN",
      message: "CSV 表头必须包含 question 列。",
      details: {
        problem: {
          code: "CASE_SET_IMPORT_CSV_MISSING_QUESTION_COLUMN",
          message: "CSV 表头必须包含 question 列。",
        },
      },
    });

    // Cover remaining InvalidCaseSetImport reason codes in zh-CN and en (R20).
    const cases: ReadonlyArray<{ format: "auto" | "json" | "csv"; content: string; code: string; zh: string; en: string }> = [
      { format: "csv", content: 'question\n"unterminated', code: "CASE_SET_IMPORT_CSV_UNTERMINATED_QUOTE", zh: "未闭合的引号", en: "not closed" },
      { format: "csv", content: "question\n", code: "CASE_SET_IMPORT_CSV_MISSING_ROWS", zh: "至少一行", en: "at least one case row" },
      { format: "auto", content: "   ", code: "CASE_SET_IMPORT_EMPTY_CONTENT", zh: "不能为空", en: "empty" },
      { format: "json", content: '{"notCases": true}', code: "CASE_SET_IMPORT_INVALID_SHAPE", zh: "cases 数组", en: "cases array" },
      { format: "json", content: JSON.stringify([{ caseId: "c1", question: "   " }]), code: "CASE_SET_IMPORT_NO_VALID_CASES", zh: "未找到有效的测试用例", en: "No valid cases" },
    ];
    for (const item of cases) {
      const zhRefusal = await importOp.execute(makeHost("domain-a", "zh-CN"), null, { name: "Set", format: item.format, content: item.content }, "intent-zh");
      expect(zhRefusal).toMatchObject({
        kind: "refusal",
        code: item.code,
        message: expect.stringContaining(item.zh),
        details: { problem: { code: item.code, message: expect.stringContaining(item.zh) } },
      });
      const enRefusal = await importOp.execute(makeHost("domain-a", "en"), null, { name: "Set", format: item.format, content: item.content }, "intent-en");
      expect(enRefusal).toMatchObject({
        kind: "refusal",
        code: item.code,
        message: expect.stringContaining(item.en),
        details: { problem: { code: item.code, message: expect.stringContaining(item.en) } },
      });
    }

    const tooMany = JSON.stringify(Array.from({ length: 10_001 }, (_, i) => ({ caseId: `c${i}`, question: "Q" })));
    const tooManyZh = await importOp.execute(makeHost("domain-a", "zh-CN"), null, { name: "TooMany", format: "json", content: tooMany }, "intent-many");
    expect(tooManyZh).toMatchObject({
      kind: "refusal",
      code: "CASE_SET_IMPORT_TOO_MANY_CASES",
      message: expect.stringContaining("10001"),
      details: { problem: { code: "CASE_SET_IMPORT_TOO_MANY_CASES", params: { count: 10_001, max: 10_000 } } },
    });
  });

  it("validates save rules (non-empty name, unique valid caseId, non-empty question, default judgment) and supports partial save", async () => {
    const createOp = globalWrite(CREATE_AUTOTEST_CASE_SET);
    const saveOp = objectWrite(`${AUTOTEST_CASE_SET}.save`);
    const host = makeHost("domain-a");

    const created = await createOp.execute(host, null, { name: "Initial Name" }, "intent-create");
    const id = (created as Extract<typeof created, { kind: "success" }>).created!.primaryKey;
    const target = { kind: "object" as const, objectType: AUTOTEST_CASE_SET, primaryKey: id };

    // Blank name refused
    const emptyName = await saveOp.execute(host, target, { values: { name: "   ", cases: [] } }, "intent-1");
    expect(emptyName.kind).toBe("refusal");
    if (emptyName.kind === "refusal") {
      expect(emptyName.errors).toEqual([expect.objectContaining({ field: "/name", code: "required" })]);
    }

    // Missing caseId, duplicate caseId, invalid path caseId, missing question refused
    const invalidCases = await saveOp.execute(
      host,
      target,
      {
        values: {
          name: "Validated",
          cases: [
            { caseId: "", question: "Q1" },
            { caseId: "dup", question: "" },
            { caseId: "dup", question: "Q3" },
            { caseId: "../escape", question: "Q4" },
          ],
        },
      },
      "intent-2",
    );
    expect(invalidCases.kind).toBe("refusal");
    if (invalidCases.kind === "refusal") {
      expect(invalidCases.errors).toEqual([
        expect.objectContaining({ field: "/cases/0/caseId", code: "required" }),
        expect.objectContaining({ field: "/cases/1/question", code: "required" }),
        expect.objectContaining({ field: "/cases/1/caseId", code: "already_exists" }),
        expect.objectContaining({ field: "/cases/2/caseId", code: "already_exists" }),
        expect.objectContaining({ field: "/cases/3/caseId", code: "invalid_format" }),
      ]);
    }

    // Valid save fills blank judgment with default text and persists
    const saved = await saveOp.execute(
      host,
      target,
      {
        values: {
          name: "Validated Suite",
          cases: [
            { caseId: "c1", question: "How many users?", expectedAnswer: "10", expectedLogic: "", judgment: "   " },
            { caseId: "c2", question: "Total revenue?", judgment: "Within 1%" },
          ],
        },
      },
      "intent-3",
    );
    expect(saved.kind).toBe("success");
    const stored = getCaseSet(id, "domain-a")!;
    expect(stored.name).toBe("Validated Suite");
    expect(stored.cases).toEqual([
      {
        caseId: "c1",
        question: "How many users?",
        expectedAnswer: "10",
        judgment: "有结果就算对",
      },
      {
        caseId: "c2",
        question: "Total revenue?",
        judgment: "Within 1%",
      },
    ]);

    // Partial save via submittedFields updates only /name and preserves existing cases
    const renamed = await saveOp.execute(
      host,
      target,
      {
        values: { name: "Renamed Suite" },
        submittedFields: ["/name"],
      },
      "intent-4",
    );
    expect(renamed.kind).toBe("success");
    const afterRename = getCaseSet(id, "domain-a")!;
    expect(afterRename.name).toBe("Renamed Suite");
    expect(afterRename.cases).toHaveLength(2);

    // Cross-domain save refused
    const crossDomain = await saveOp.execute(
      makeHost("domain-b"),
      target,
      { values: { name: "Hijack" }, submittedFields: ["/name"] },
      "intent-5",
    );
    expect(crossDomain.kind).toBe("refusal");
  });

  it("appends after the cases the set holds when it writes, so a case added meanwhile stays", async () => {
    const host = makeHost("domain-a");
    const created = await globalWrite(CREATE_AUTOTEST_CASE_SET).execute(host, null, { name: "Regression" }, "intent-create");
    const id = (created as Extract<typeof created, { kind: "success" }>).created!.primaryKey;
    const target = { kind: "object" as const, objectType: AUTOTEST_CASE_SET, primaryKey: id };
    const existing = [
      { caseId: "case-1", question: "How many users?", judgment: "Exactly 10" },
      { caseId: "case-2", question: "Total revenue?", judgment: "Within 1%" },
    ];
    await objectWrite(`${AUTOTEST_CASE_SET}.save`).execute(host, target, { values: { name: "Regression", cases: existing } }, "intent-existing");
    const addCase = globalWrite(ADD_AUTOTEST_CASE);

    // Both readers opened their form while the set held two cases; the other one saves first.
    const other = await addCase.execute(makeHost("domain-a"), null,
      { caseSetId: id, question: "Top product?", judgment: "Names one product" }, "intent-other");
    const mine = await addCase.execute(host, null,
      { caseSetId: id, question: " Which region grew most? ", judgment: "Names the region", expectedAnswer: "", expectedLogic: "" }, "intent-mine");

    expect(other).toMatchObject({ kind: "success", data: { id, caseId: "case-3", caseCount: 3 } });
    expect(mine).toEqual({
      kind: "success", data: { id, name: "Regression", caseId: "case-4", caseCount: 4 },
      message: diagnosisOperationText(host.locale, "panels.ops.caseSets.done.caseAdded", { name: "Regression" }),
      affected: { objectTypes: [AUTOTEST_CASE_SET], objects: [{ objectType: AUTOTEST_CASE_SET, primaryKey: id }] },
    });
    expect(getCaseSet(id, "domain-a")!.cases).toEqual([
      ...existing,
      { caseId: "case-3", question: "Top product?", judgment: "Names one product" },
      { caseId: "case-4", question: "Which region grew most?", judgment: "Names the region" },
    ]);
  });

  it("creates a case set only with both grants and exposes only the original add-case result", async () => {
    const host = makeHost("domain-a");
    const input = { newCaseSetName: "New suite", question: "How many rows?", judgment: "Exactly one" };
    const operation = globalWrite(ADD_AUTOTEST_CASE);
    mocks.assertManagement.mockImplementation(async permission => {
      if (permission === workbenchManagement.opsCaseSetsCreate) throw new HttpError(403, "Create denied", "FORBIDDEN");
    });
    await expect(operation.execute(host, null, input, "intent-create-denied")).resolves.toMatchObject({
      kind: "refusal", code: "FORBIDDEN",
    });
    const adapter = createRegisteredAutotestCaseSetReadAdapter(host.executor.owner, host.locale, workbenchManagement.opsCaseSetsRead.id);
    expect(await adapter.list()).toEqual([]);

    mocks.assertManagement.mockReset().mockResolvedValue(undefined);
    const outcome = await operation.execute(host, null, input, "intent-create");
    if (outcome.kind !== "success") throw new Error("Expected a newly created case set");
    const id = outcome.created!.primaryKey;
    const ref = { objectType: AUTOTEST_CASE_SET, primaryKey: id };
    expect(outcome.data).toEqual({ id, name: "New suite", caseId: "case-1", caseCount: 1 });
    expect(outcome.created).toEqual(ref);
    expect(outcome.affected).toEqual({ objectTypes: [AUTOTEST_CASE_SET], objects: [ref] });
    expect(mocks.assertManagement).toHaveBeenCalledWith(workbenchManagement.opsCaseSetsChange, host.executor.owner, host.executor.credentials);
    expect(mocks.assertManagement).toHaveBeenCalledWith(workbenchManagement.opsCaseSetsCreate, host.executor.owner, host.executor.credentials);
  });

  it("refuses a case without judgment criteria and writes nothing", async () => {
    const host = makeHost("domain-a");
    const created = await globalWrite(CREATE_AUTOTEST_CASE_SET).execute(host, null, { name: "Regression" }, "intent-create");
    const id = (created as Extract<typeof created, { kind: "success" }>).created!.primaryKey;

    const refused = await globalWrite(ADD_AUTOTEST_CASE).execute(host, null,
      { caseSetId: id, question: "Which region grew most?", judgment: "   " }, "intent-add");

    expect(refused).toMatchObject({
      kind: "refusal",
      code: "INVALID_AUTOTEST_CASE",
      errors: [{ field: "/judgment", code: "required", message: "Judgment criteria are required." }],
    });
    expect(getCaseSet(id, "domain-a")!.cases).toEqual([]);
  });

  it.each([
    ["en", "Invalid case set id"],
    ["zh-CN", "测试用例集 ID 无效"],
  ])("refuses a blank case set ID in %s", async (locale, message) => {
    const host = makeHost("domain-a", locale);
    await expect(globalWrite(ADD_AUTOTEST_CASE).execute(host, null,
      { caseSetId: " ", question: "Count the fixture rows", judgment: "Exactly one" }, "intent-invalid-case-set"))
      .resolves.toMatchObject({ kind: "refusal", code: "ADD_CASE_REFUSED", message });
  });

  it("offers only the reader's own domain's case sets, and a new set only to a reader who may create one", async () => {
    const own = await globalWrite(CREATE_AUTOTEST_CASE_SET).execute(makeHost("domain-a"), null, { name: "Own suite" }, "intent-a");
    await globalWrite(CREATE_AUTOTEST_CASE_SET).execute(makeHost("domain-b"), null, { name: "Other domain suite" }, "intent-b");
    const ownId = (own as Extract<typeof own, { kind: "success" }>).created!.primaryKey;
    const form = globalWrite(ADD_AUTOTEST_CASE).inputForm!;
    const reader = { owner: { domainId: "domain-a", userId: "user-1" }, credentials: { token: "tok", locale: "en" }, locale: "en" };
    const schemaFor = (rights: { create: boolean; change: boolean }) =>
      form.schema(form.reads.map(() => ready(rights)), reader) as { properties: Record<string, { oneOf?: unknown }> };

    const creator = schemaFor({ create: true, change: true });
    expect(creator.properties.caseSetId!.oneOf).toEqual([{ const: ownId, title: "Own suite" }]);
    expect(creator.properties).toHaveProperty("newCaseSetName");
    expect(schemaFor({ create: false, change: true }).properties).not.toHaveProperty("newCaseSetName");
  });

  it("allows adding a case consistently without querying panelOperationStore for agent-page callers", async () => {
    const host = makeHost("domain-a");
    const created = await globalWrite(CREATE_AUTOTEST_CASE_SET).execute(host, null, { name: "Regression" }, "intent-create");
    const id = (created as Extract<typeof created, { kind: "success" }>).created!.primaryKey;

    const added = await globalWrite(ADD_AUTOTEST_CASE).execute(host, null,
      { caseSetId: id, question: "Which region grew most?", judgment: "Names the region" }, "intent-agent");

    expect(added).toMatchObject({ kind: "success", data: { id, caseId: "case-1", caseCount: 1 } });
    expect(getCaseSet(id, "domain-a")!.cases).toHaveLength(1);
  });

  it("admits creating and editing case sets by the reader's own create and change rights", async () => {
    const target = { kind: "object" as const, objectType: AUTOTEST_CASE_SET, primaryKey: "set-1" };
    const writeAccess = { call: { type: AUTOTEST_CASE_SET, name: "writeAccess", parameters: {} } };
    const refusal = async (operation: string, rights: { create: boolean; change: boolean }) => {
      const op = panelServerOperation(operation)!;
      const targetless = operation === CREATE_AUTOTEST_CASE_SET || operation === ADD_AUTOTEST_CASE;
      const { refusals: [refused], reads } = await refusalsOf(op, [targetless ? null : target], () => ready(rights));
      expect(reads).toEqual([writeAccess]);
      return refused;
    };
    expect(await refusal(CREATE_AUTOTEST_CASE_SET, { create: true, change: false })).toBeUndefined();
    expect(await refusal(CREATE_AUTOTEST_CASE_SET, { create: false, change: true }))
      .toEqual({ reason: "You do not have permission to create test case sets." });
    expect(await refusal(`${AUTOTEST_CASE_SET}.save`, { create: false, change: true })).toBeUndefined();
    expect(await refusal(`${AUTOTEST_CASE_SET}.save`, { create: true, change: false }))
      .toEqual({ reason: "You do not have permission to edit test case sets." });
    expect(await refusal(ADD_AUTOTEST_CASE, { create: false, change: true })).toBeUndefined();
    expect(await refusal(ADD_AUTOTEST_CASE, { create: true, change: false }))
      .toEqual({ reason: "You do not have permission to edit test case sets." });
  });

  it("inspects delete impact and deletes owned case sets while blocking cross-domain deletes", async () => {
    const importOp = globalWrite(IMPORT_AUTOTEST_CASE_SET);
    const deleteOp = objectWrite(DELETE_AUTOTEST_CASE_SET);
    const hostA = makeHost("domain-a");

    const imported = await importOp.execute(
      hostA,
      null,
      {
        name: "To Delete",
        content: JSON.stringify([
          { caseId: "c1", question: "Q1" },
          { caseId: "c2", question: "Q2" },
        ]),
      },
      "intent-imp",
    );
    const id = (imported as Extract<typeof imported, { kind: "success" }>).created!.primaryKey;
    const target = { kind: "object" as const, objectType: AUTOTEST_CASE_SET, primaryKey: id };

    const impact = await deleteOp.inspectImpact!.inspect(hostA, [{ target, input: {} }]);
    expect(impact).toMatchObject({
      summary: 'Delete test case set "To Delete" (2 cases)?',
      total: 1,
      objects: [{ target: { objectType: AUTOTEST_CASE_SET, primaryKey: id }, label: "To Delete" }],
    });

    const deniedDelete = await deleteOp.execute(makeHost("domain-b"), target, {}, "intent-del-b");
    expect(deniedDelete.kind).toBe("refusal");
    expect(getCaseSet(id, "domain-a")).not.toBeNull();

    const deleted = await deleteOp.execute(hostA, target, {}, "intent-del-a");
    expect(deleted.kind).toBe("success");
    if (deleted.kind === "success") {
      expect(deleted.affected?.removed).toEqual([{ objectType: AUTOTEST_CASE_SET, primaryKey: id }]);
    }
    expect(getCaseSet(id, "domain-a")).toBeNull();
  });

  it("propagates stored case set read errors before delete confirmation and execution", async () => {
    const id = "case-set-read-error";
    const dir = path.join(mocks.autotestDataDir, "case-sets");
    const filename = path.join(dir, id + ".json");
    const host = makeHost();
    const target = { kind: "object" as const, objectType: AUTOTEST_CASE_SET, primaryKey: id };
    const remove = objectWrite(DELETE_AUTOTEST_CASE_SET);
    if (remove.kind !== "action") throw new Error("Expected a case set delete action");
    const adapter = createRegisteredAutotestCaseSetReadAdapter(host.initiator.owner, host.locale, workbenchManagement.opsCaseSetsRead.id);

    await expect(adapter.record(id)).rejects.toMatchObject({ status: 404 });
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(filename, "{");
    await expect(adapter.record(id)).rejects.toBeInstanceOf(SyntaxError);
    await expect(remove.targetLabel(host, target)).rejects.toBeInstanceOf(SyntaxError);
    await expect(remove.inspectImpact!.inspect(host, [{ target, input: {} }])).rejects.toBeInstanceOf(SyntaxError);
    await expect(remove.execute(host, target, {}, "intent-corrupt-case-set")).rejects.toBeInstanceOf(SyntaxError);
    expect(fs.readFileSync(filename, "utf8")).toBe("{");

    fs.writeFileSync(filename, JSON.stringify({ id, name: "Malformed case set", domainId: host.initiator.owner.domainId, cases: "not an array" }));
    await expect(remove.inspectImpact!.inspect(host, [{ target, input: {} }])).rejects.toThrow("Invalid stored test case set");
    await expect(remove.execute(host, target, {}, "intent-invalid-case-set-format")).rejects.toThrow("Invalid stored test case set");

    fs.rmSync(filename);
    fs.mkdirSync(filename);
    await expect(adapter.record(id)).rejects.toMatchObject({ code: "EISDIR" });
  });

  it("validates ops-autotest-cases builtin panel source with TestcaseWorkbench, local draft persistence, and 8-locale parity", async () => {
    const repoRoot = path.resolve(__dirname, "../../../../../..");
    const { checkBuiltinPanelSource } = await import(
      path.resolve(repoRoot, "skills/en/ontoplato-app-builder/scripts/panel-check.mjs")
    );
    const dir = builtinPanelDir("ops-autotest-cases");
    await checkBuiltinPanelSource(dir, { ...panelCheck, draftReadOperationIds: [] });

    const mod = fs.readFileSync(path.resolve(dir, "panel.mjs"), "utf8");
    const html = fs.readFileSync(path.resolve(dir, "panel.html"), "utf8");
    const desc = JSON.parse(fs.readFileSync(path.resolve(dir, "panel.json"), "utf8"));

    expect(mod).not.toContain("localStorage");
    expect(html).not.toContain("<el-");
    expect(html).not.toContain("--el-");
    expect(html).not.toContain("segmented-control");
    expect(html).not.toContain("ops-cases-footer");

    expect(desc.manifest.state).not.toHaveProperty("editMode");
    expect(desc.manifest.members.caseSets.config).toMatchObject({
      showDraftIndicator: true,
      fallbackToFirst: true,
    });
    expect(desc.manifest.members.caseSetForm).toMatchObject({
      component: "TestcaseWorkbench",
      target: "selected",
      data: { form: "form" },
      operation: `${AUTOTEST_CASE_SET}.save`,
      config: {
        persistDraft: true,
        unsavedSwitchMode: "save-discard-cancel",
        showFooterBar: true,
      },
    });

    const locales = ["en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"];
    const messages = desc.content.messages as Record<string, Record<string, string>>;
    expect(Object.keys(messages).sort()).toEqual([...locales].sort());
    const enKeys = Object.keys(messages.en!).sort();
    for (const locale of locales) {
      expect(Object.keys(messages[locale]!).sort()).toEqual(enKeys);
    }
  });

  it("enforces server-owned max case set name length with localized field-level refusals (L15)", async () => {
    const overlong = "x".repeat(201);
    const zhHost = makeHost("domain-a", "zh-CN");
    const createOp = globalWrite(CREATE_AUTOTEST_CASE_SET);
    const created = await createOp.execute(zhHost, null, { name: overlong }, "intent-overlong-create");
    expect(created).toMatchObject({
      kind: "refusal",
      code: "FIELD_VALIDATION_FAILED",
      errors: [expect.objectContaining({ field: "/name", code: "value_too_long", message: expect.stringContaining("200") })],
    });

    const importOp = globalWrite(IMPORT_AUTOTEST_CASE_SET);
    const imported = await importOp.execute(
      zhHost,
      null,
      { name: overlong, format: "json", content: JSON.stringify([{ caseId: "c1", question: "Q1" }]) },
      "intent-overlong-import",
    );
    expect(imported).toMatchObject({
      kind: "refusal",
      code: "FIELD_VALIDATION_FAILED",
      errors: [expect.objectContaining({ field: "/name", code: "value_too_long", message: expect.stringContaining("200") })],
    });

    const validCreate = await createOp.execute(zhHost, null, { name: "Valid Set" }, "intent-valid-create");
    expect(validCreate.kind).toBe("success");
    const id = ((validCreate as Extract<typeof validCreate, { kind: "success" }>).data as { id: string }).id;
    const saveOp = objectWrite(`${AUTOTEST_CASE_SET}.save`);
    const saved = await saveOp.execute(
      zhHost,
      { kind: "object", objectType: AUTOTEST_CASE_SET, primaryKey: id },
      { values: { name: overlong, cases: [] } },
      "intent-overlong-save",
    );
    expect(saved).toMatchObject({
      kind: "refusal",
      code: "INVALID_AUTOTEST_CASE_SET",
      errors: [expect.objectContaining({ field: "/name", code: "value_too_long", message: expect.stringContaining("200") })],
    });

    const addOp = globalWrite(ADD_AUTOTEST_CASE);
    const added = await addOp.execute(
      zhHost,
      null,
      { newCaseSetName: overlong, question: "Q1", judgment: "Must answer" },
      "intent-overlong-add",
    );
    expect(added).toMatchObject({
      kind: "refusal",
      code: "INVALID_AUTOTEST_CASE",
      errors: [expect.objectContaining({ field: "/newCaseSetName", code: "value_too_long", message: expect.stringContaining("200") })],
    });
  });
});
