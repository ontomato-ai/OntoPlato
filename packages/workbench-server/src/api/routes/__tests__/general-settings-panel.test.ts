import type { Request, Response as ExpressResponse } from "express";
import { describe, expect, it, vi } from "vitest";
import { panelHumanOperationDispatchResponseSchema } from "@ontomato/contracts/panel-agent";
import { GENERAL_SETTINGS, SAVE_GENERAL_SETTINGS } from "@ontomato/contracts/platform-object-types";
import { systemConfigRouter } from "../system-config";
import { describeServerOperation, panelServerOperation } from "../../../services/product-panels/server-operations";
import { platformTypeEntries } from "../../../services/product-panels/type-table";
import { readerContext } from "../../../services/product-panels/__tests__/availability-fixture";

const operation = panelServerOperation(SAVE_GENERAL_SETTINGS);
if (operation.kind !== "form.save") throw new Error("Expected a form save");
const target = { kind: "object", objectType: GENERAL_SETTINGS, primaryKey: "general" } as const;
const actor = { owner: { userId: "reader", domainId: "settings-domain" }, credentials: { token: "test-token", locale: "en" } };
const message = "Enter a valid setting value.";

async function postDirect(values: unknown, receipt: Record<string, unknown>, httpStatus = 200) {
  const fetch = vi.fn().mockResolvedValue(Response.json(receipt, { status: httpStatus }));
  vi.stubGlobal("fetch", fetch);
  try {
    const req = {
      method: "POST", url: "/system-config/general", body: values, header: () => undefined,
      ...actor.owner, ...actor.credentials,
    } as unknown as Request;
    const { status, body } = await new Promise<{ status: number; body: unknown }>((resolve, reject) => {
      const res = {
        status(code: number) {
          return { json: (body: unknown) => resolve({ status: code, body }) };
        },
      } as ExpressResponse;
      systemConfigRouter(req, res, reject);
    });
    expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/businessConfig\/saveGeneral$/), expect.objectContaining({
      method: "POST", body: JSON.stringify({ values }),
    }));
    return { status, body };
  } finally {
    vi.unstubAllGlobals();
  }
}

describe("GeneralSettings.save", () => {
  it.each([
    [{ unknown: 1 }, "/unknown", "invalid_format"],
    [{ knowledgeMaxResult: "10" }, "/knowledgeMaxResult", "invalid_number"],
    [{ knowledgeMaxResult: 0 }, "/knowledgeMaxResult", "invalid_number"],
    [{ lang: "" }, "/lang", "invalid_option"],
  ] as const)("forwards %j and keeps the owner's field refusal", async (values, field, code) => {
    const errors = [{ field, code, message }];
    const receipt = { kind: "refusal", code: "INVALID_GENERAL_SETTING", message, errors };
    const request = vi.fn().mockImplementation(async () => Response.json(receipt, { status: 400 }));
    const host = { initiator: actor, executor: actor, request, requestWorkbench: vi.fn() };
    const input = { values, submittedFields: [field] };
    expect(operation.inputSchema.parse(input)).toEqual(input);

    const outcome = await operation.execute(host, target, input, "00000000-0000-4000-8000-000000000001");
    expect(request).toHaveBeenCalledWith("/api/data-query/businessConfig/saveGeneral", expect.objectContaining({
      method: "POST", body: JSON.stringify(input),
    }));
    expect(panelHumanOperationDispatchResponseSchema.parse({
      kind: "dispatched", intentId: "00000000-0000-4000-8000-000000000001", outcome,
    })).toMatchObject({
      outcome: { kind: "refusal", code: "INVALID_GENERAL_SETTING", message, errors },
    });
    expect(await postDirect(values, receipt, 400)).toMatchObject({
      status: 400, body: { error: { code: "INVALID_REQUEST" }, details: errors },
    });
  });

  it("passes through the owner's localized failure receipt", async () => {
    const receipt = { kind: "failure", code: "GENERAL_SETTINGS_SAVE_FAILED", message: "无法保存通用设置。" };
    const host = { initiator: actor, executor: actor, locale: "zh-CN",
      request: vi.fn().mockResolvedValue(Response.json(receipt, { status: 422 })), requestWorkbench: vi.fn() };
    expect(await operation.execute(host, target, { values: {} }, "00000000-0000-4000-8000-000000000001"))
      .toEqual(receipt);
  });

  it("saves the fixed target and returns the owner values and refresh identities", async () => {
    expect(operation.targetSchema.safeParse({ ...target, primaryKey: "other" }).success).toBe(false);
    expect(operation.targetSchema.safeParse({ kind: "draft", objectType: GENERAL_SETTINGS }).success).toBe(false);
    const values = { knowledgeMaxResult: 10, dslCookerTimeoutSeconds: 90, lang: "en" };
    const receipt = { kind: "success", data: values };
    const host = { initiator: actor, executor: actor, request: vi.fn().mockResolvedValue(Response.json(receipt)), requestWorkbench: vi.fn() };
    const expected = {
      kind: "success", data: values,
      affected: { objects: [{ objectType: GENERAL_SETTINGS, primaryKey: "general" }], objectTypes: [GENERAL_SETTINGS] },
    };
    expect(await operation.execute(host, target, { values }, "00000000-0000-4000-8000-000000000001")).toEqual(expected);
    expect(await postDirect(values, receipt)).toEqual({ status: 200, body: expected });
  });

  it("uses the owner form's body schema in the localized Workbench operation description", async () => {
    const bodySchema = { type: "object", properties: { ownerField: { type: "integer", minimum: 2 } } };
    const form = operation.inputForm!;
    expect(form.reads).toEqual([{ call: { type: GENERAL_SETTINGS, name: "form", parameters: { primaryKey: "general" } } }]);
    const inputSchema = form.schema([{
      status: "ready",
      payload: { values: {}, errors: [], fields: [], save: { method: "POST", path: "/api/system-config/general", bodySchema } },
    }], readerContext);
    const author = platformTypeEntries().get(GENERAL_SETTINGS)?.operations?.find(item => item.id === SAVE_GENERAL_SETTINGS);
    expect(author).toMatchObject({ kind: "form.save", effect: "write", batch: false });
    for (const locale of ["en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar"]) {
      const descriptor = await describeServerOperation(operation, locale, "settings", undefined, inputSchema);
      expect(descriptor).toMatchObject({
        handlerRef: author!.id, kind: author!.kind, effect: author!.effect, batch: author!.batch,
        label: expect.any(String),
        inputSchema: { properties: { values: bodySchema, submittedFields: { type: "array" } } },
      });
    }
  });
});
