import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { zodToJsonSchema } from "zod-to-json-schema";
import { AGENT_DEFINITION, isPlatformFormSaveOperation, platformFormSaveOperations, platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { en } from "../../../i18n/locales/en";

const rawRef = vi.hoisted(() => ({
  zodToJsonSchema: undefined as typeof zodToJsonSchema | undefined,
}));

vi.mock("zod-to-json-schema", async (importOriginal) => {
  const actual = await importOriginal<typeof import("zod-to-json-schema")>();
  rawRef.zodToJsonSchema = actual.zodToJsonSchema;
  return {
    ...actual,
    zodToJsonSchema: vi.fn(actual.zodToJsonSchema),
  };
});

vi.mock("../../assistant/skills", () => ({}));

import {
  describeServerOperation, operationDeclaration, registeredPanelOperation,
} from "../server-operations";
import { operationHost } from "../operation-host";
import { declaredServerOperation } from "../declared-operation-executor";
import type { DeclaredOperation } from "../owner-operation";


const zodToJsonSchemaSpy = vi.mocked(zodToJsonSchema);

describe("server-operations schema caching", () => {
  beforeEach(() => {
    zodToJsonSchemaSpy.mockClear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    zodToJsonSchemaSpy.mockClear();
  });

  it("caches operation declarations and descriptions without altering JSON Schema output", async () => {
    const operationId = `${AGENT_DEFINITION}.save`;
    const first = registeredPanelOperation(operationId);
    expect(first).toBeDefined();
    const expectedInputSchema = rawRef.zodToJsonSchema!(first!.handler.inputSchema, { effectStrategy: "input" });
    const expectedResultSchema = rawRef.zodToJsonSchema!(first!.handler.resultSchema, { effectStrategy: "input" });

    zodToJsonSchemaSpy.mockClear();

    const second = registeredPanelOperation(operationId);
    const third = operationDeclaration(first!.handler);
    expect(second?.declaration).toBe(first!.declaration);
    expect(third).toBe(first!.declaration);
    expect(first!.declaration.inputSchema).toEqual(expectedInputSchema);
    expect(zodToJsonSchemaSpy).not.toHaveBeenCalled();

    const host = operationHost({ owner: { domainId: "d", userId: "reader" }, credentials: { locale: "en" } });
    const firstDescription = await describeServerOperation(first!.handler, host.locale, "editor");
    const callsAfterFirstDescribe = zodToJsonSchemaSpy.mock.calls.length;
    const secondDescription = await describeServerOperation(first!.handler, host.locale, "editor");

    expect(callsAfterFirstDescribe).toBeLessThanOrEqual(1);
    expect(zodToJsonSchemaSpy).toHaveBeenCalledTimes(callsAfterFirstDescribe);
    expect(firstDescription.resultSchema).toEqual(expectedResultSchema);
    expect(secondDescription).toEqual(firstDescription);
  });

  it("matches platformFormSaveOperations 1-to-1 with registered form.save server operations", () => {
    const declaredOps = Object.values(platformObjectTypes).flatMap(entry => entry.operations ?? []);
    const registeredSaves = declaredOps.filter(id => registeredPanelOperation(id)?.handler.kind === "form.save");
    expect(registeredSaves.length).toBeGreaterThan(0);
    expect(new Set(registeredSaves)).toEqual(platformFormSaveOperations);
    for (const id of declaredOps) {
      const reg = registeredPanelOperation(id);
      if (reg) expect(reg.handler.kind === "form.save").toBe(isPlatformFormSaveOperation(id));
    }
  });
});

describe("declared operation target keys", () => {
  const declaration: DeclaredOperation = {
    id: "fixture.update", objectType: "platform:Fixture", labelKey: "label", requiredManagement: ["fixture.update"],
    kind: "action", effect: "write", batch: false, target: { source: "input", input: "item" },
    inputSchema: { type: "object" }, resultSchema: { type: "object" },
  };
  const compile = (operation: DeclaredOperation) =>
    declaredServerOperation(operation, { operations: [operation], text: (_locale, key) => key }, {});
  const target = (objectType: string, primaryKey: string) => ({ kind: "object", objectType, primaryKey });

  it("applies the same literal primary key to each supported target type", () => {
    const literal = { const: "legacy:fixed" };
    const single = compile({ ...declaration, targetKey: literal });
    const multiple = compile({
      ...declaration, targetKey: literal,
      targetTypes: { platformTypes: [declaration.objectType, "platform:OtherFixture"] },
    });
    expect(single.targetSchema.safeParse(target(declaration.objectType, literal.const)).success).toBe(true);
    expect(multiple.targetSchema.safeParse(target(declaration.objectType, literal.const)).success).toBe(true);
    expect(multiple.targetSchema.safeParse(target("platform:OtherFixture", literal.const)).success).toBe(true);
    expect(multiple.targetSchema.safeParse(target("platform:OtherFixture", "legacy:other")).success).toBe(false);
    expect(multiple.targetSchema.safeParse(target("platform:Unknown", literal.const)).success).toBe(false);
  });

  it("uses a fixed form's primary key ahead of a declared target key format", () => {
    const form = compile({
      ...declaration, kind: "form.save", target: { source: "draft" }, targetKey: { format: "uuid" },
      fixedForm: { read: "form", primaryKey: "legacy:singleton" },
    });
    expect(form.targetSchema.safeParse(target(declaration.objectType, "legacy:singleton")).success).toBe(true);
    expect(form.targetSchema.safeParse(target(declaration.objectType, "11111111-1111-4111-8111-111111111111")).success).toBe(false);
  });
});
