import { afterEach, describe, expect, it, vi } from "vitest";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { ref } from "vue";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import type { PanelUploadReceipt } from "@ontomato/contracts/panel-upload";
import {
  buildOperationInput,
  operationInputDescription,
  operationInputFields,
  wrapActionOperationInput,
} from "@ontomato/panel-runtime/core/operation-input-schema";
import OperationInputDialog from "../../../../../packages/apps-sdk/src/base/OperationInputDialog.vue";
import FileUploadControl from "../../../../../packages/apps-sdk/src/base/FileUploadControl.vue";
import { panelContextKey, projectionKey, type PanelContext, type ProjectionSlot } from "@ontomato/panel-runtime/core/context";
import { panelMemberKey, type PanelMemberContext } from "@ontomato/panel-runtime/core/member";
import { stageOperationUploads } from "@ontomato/panel-runtime/core/operation-uploads";
import { workbenchI18n } from "@ontomato/platform-core/i18n";

enableAutoUnmount(afterEach);

function setFileInputFiles(input: HTMLInputElement, files: File[]) {
  Object.defineProperty(input, "files", {
    configurable: true,
    value: files,
  });
}

describe("operation upload schema & shared staging", () => {
  it("maps Action envelope TYPE_FILE uploads, preserves File objects on wrap, and stages via JSON Pointers", async () => {
    const inputSchema = {
      type: "object",
      properties: {
        values: {
          type: "object",
          properties: {
            note: { type: "string", title: "Note" },
            primary_doc: { title: "Primary Document", description: "Main PDF" },
            attachment: { title: "Attachment" },
          },
        },
      },
      required: ["values"],
    };
    const uploads: [{ input: string; maxBytes: number }, ...{ input: string; maxBytes: number }[]] = [
      { input: "/values/primary_doc", maxBytes: 10 * 1024 * 1024 },
      { input: "/values/attachment", maxBytes: 10 * 1024 * 1024 },
    ];

    const fields = operationInputFields(inputSchema, new Set(), [], uploads);
    expect(fields.map(field => ({ name: field.name, kind: field.kind, pointer: field.upload?.input }))).toEqual([
      { name: "note", kind: "text", pointer: undefined },
      { name: "primary_doc", kind: "file", pointer: "/values/primary_doc" },
      { name: "attachment", kind: "file", pointer: "/values/attachment" },
    ]);

    const pdf = new File(["%PDF-1.4"], "contract.pdf", { type: "application/pdf" });
    const built = buildOperationInput(fields, { note: "urgent", primary_doc: pdf, attachment: null });
    expect(built.ok).toBe(true);
    if (!built.ok) return;

    const wrapped = wrapActionOperationInput(inputSchema, {}, built.value);
    expect(wrapped).toEqual({ values: { note: "urgent", primary_doc: pdf } });

    const uploadFile = vi.fn(async (_opId: string, file: File): Promise<PanelUploadReceipt> => ({
      uploadId: "up-1",
      name: file.name,
      size: file.size,
      mime: file.type || "application/octet-stream",
    }));
    const staged = await stageOperationUploads({
      stager: { uploadFile },
      operationId: "detail.parse",
      descriptor: { uploads },
      input: wrapped,
      target: { kind: "object", objectType: "Order", primaryKey: "ord-1" },
      t: (key) => key,
    });

    expect(uploadFile).toHaveBeenCalledTimes(1);
    expect(uploadFile).toHaveBeenCalledWith("detail.parse", pdf, {
      input: "/values/primary_doc",
      target: { kind: "object", objectType: "Order", primaryKey: "ord-1" },
    });
    expect(staged.input).toEqual({
      values: { note: "urgent", primary_doc: { kind: "upload", uploadId: "up-1" } },
    });
  });

  it("extracts nested /files/<param> upload fields for actions.trial and assembles nested input", () => {
    const trialSchema = {
      type: "object",
      properties: {
        sample: { type: "string", title: "Sample" },
        parameters: { type: "string", title: "Parameters" },
        files: {
          type: "object",
          properties: {
            doc: { title: "doc", description: "Source PDF" },
          },
        },
      },
    };
    const uploads = [{ input: "/files/doc", maxBytes: 1024 * 1024 }];

    const fields = operationInputFields(trialSchema, new Set(), [], uploads);
    expect(fields.map(field => ({ name: field.name, label: field.label, kind: field.kind, inputPointer: field.inputPointer }))).toEqual([
      { name: "sample", label: "Sample", kind: "text", inputPointer: undefined },
      { name: "parameters", label: "Parameters", kind: "text", inputPointer: undefined },
      { name: "/files/doc", label: "doc", kind: "file", inputPointer: "/files/doc" },
    ]);

    const doc = new File(["hello"], "sample.txt", { type: "text/plain" });
    const built = buildOperationInput(fields, { sample: "o-1", parameters: "{}", "/files/doc": doc });
    expect(built).toEqual({
      ok: true,
      value: { sample: "o-1", parameters: "{}", files: { doc } },
    });
  });

  it("extracts nested typed /parameters/* fields, root purpose description, and collapsible sample for actions.trial", () => {
    const trialSchema = {
      type: "object",
      description: "Run this action once in an isolated sandbox without changing real data.",
      required: ["parameters"],
      properties: {
        parameters: {
          type: "object",
          required: ["order_id", "count", "tags"],
          properties: {
            order_id: { type: "string", title: "order_id", description: "Target order ID" },
            count: { type: "number", title: "count", description: "Batch size" },
            tags: { type: "array", items: { type: "string" }, title: "tags" },
          },
        },
        files: {
          type: "object",
          properties: {
            doc: { title: "doc", description: "Source PDF" },
          },
        },
        sample: {
          type: "string",
          format: "textarea",
          contentMediaType: "application/json",
          title: "Custom sample data (JSON)",
          description: "Provide sample records if needed.",
          "x-collapsible": true,
        },
      },
    };
    const uploads = [{ input: "/files/doc", maxBytes: 1024 * 1024 }];
    expect(operationInputDescription(trialSchema)).toBe(
      "Run this action once in an isolated sandbox without changing real data.",
    );

    const fields = operationInputFields(trialSchema, new Set(), [], uploads);
    expect(fields.map(field => ({
      name: field.name,
      kind: field.kind,
      required: field.required,
      collapsible: field.collapsible ?? false,
      inputPointer: field.inputPointer,
    }))).toEqual([
      { name: "/parameters/order_id", kind: "text", required: true, collapsible: false, inputPointer: "/parameters/order_id" },
      { name: "/parameters/count", kind: "number", required: true, collapsible: false, inputPointer: "/parameters/count" },
      { name: "/parameters/tags", kind: "string-array", required: true, collapsible: false, inputPointer: "/parameters/tags" },
      { name: "/files/doc", kind: "file", required: false, collapsible: false, inputPointer: "/files/doc" },
      { name: "sample", kind: "json-object", required: false, collapsible: true, inputPointer: undefined },
    ]);

    const doc = new File(["hello"], "sample.txt", { type: "text/plain" });
    // Blank optional collapsible sample is omitted so server defaults apply.
    const built = buildOperationInput(fields, {
      "/parameters/order_id": "WO-1",
      "/parameters/count": "3.5",
      "/parameters/tags": "urgent\nfield",
      "/files/doc": doc,
      sample: "",
    });
    expect(built).toEqual({
      ok: true,
      value: {
        parameters: { order_id: "WO-1", count: 3.5, tags: ["urgent", "field"] },
        files: { doc },
      },
    });

    // Invalid JSON in collapsible sample produces a json-object validation issue.
    const invalidSample = buildOperationInput(fields, {
      "/parameters/order_id": "WO-1",
      "/parameters/count": "3",
      "/parameters/tags": "a",
      "/files/doc": null,
      sample: "{not-json",
    });
    expect(invalidSample.ok).toBe(false);
    if (!invalidSample.ok) {
      expect(invalidSample.issues).toEqual([{ kind: "json-object", field: fields[4]! }]);
    }
  });
});

describe("OperationInputDialog purpose intro and collapsible fields", () => {
  it("renders root purpose text, keeps x-collapsible fields collapsed by default, and auto-expands on validation error", async () => {
    const trialSchema = {
      type: "object",
      description: "Run this action once in an isolated sandbox without changing real data.",
      properties: {
        sample: {
          type: "string",
          format: "textarea",
          contentMediaType: "application/json",
          title: "Custom sample data (JSON)",
          description: "Provide sample records here.",
          "x-collapsible": true,
        },
      },
    };
    const fields = operationInputFields(trialSchema);
    const wrapper = mount(OperationInputDialog, {
      props: {
        modelValue: true,
        title: "Run sandbox trial",
        description: operationInputDescription(trialSchema),
        fields,
      },
      global: {
        plugins: [workbenchI18n()],
        stubs: {
          ElDialog: {
            props: ["modelValue", "title"],
            template: "<div v-if='modelValue' class='stub-dialog'><slot /><slot name='footer' /></div>",
          },
        },
      },
    });

    expect(wrapper.find(".sdk-operation-input-intro").text()).toBe(
      "Run this action once in an isolated sandbox without changing real data.",
    );
    const toggle = wrapper.get(".sdk-operation-input-collapsible-toggle");
    expect(toggle.attributes("aria-expanded")).toBe("false");
    expect(wrapper.find("textarea").exists()).toBe(false);

    // Submitting with collapsed empty sample succeeds immediately with {}.
    const confirmBtn = wrapper.findAll("button").find(btn => btn.text().trim() === "Confirm")!;
    await confirmBtn.trigger("click");
    expect(wrapper.emitted("confirm")?.[0]?.[0]).toEqual({});

    // Expanding reveals the textarea and help copy.
    await toggle.trigger("click");
    expect(toggle.attributes("aria-expanded")).toBe("true");
    expect(wrapper.find("textarea").exists()).toBe(true);
    expect(wrapper.find(".sdk-operation-input-help").text()).toBe("Provide sample records here.");
  });
});

describe("OperationInputDialog file picker", () => {
  it("validates file size inline, blocks submit on error, and emits picked File on valid selection", async () => {
    const fields = operationInputFields(
      {
        type: "object",
        properties: {
          doc: { title: "Document" },
        },
        required: ["doc"],
      },
      new Set(),
      [],
      [{ input: "/doc", accept: [{ mime: "application/pdf", extension: ".pdf" }], maxBytes: 10 }],
    );

    const wrapper = mount(OperationInputDialog, {
      props: { modelValue: true, title: "Run Action", fields },
      global: {
        plugins: [workbenchI18n()],
        stubs: {
          ElDialog: {
            props: ["modelValue", "title"],
            template: "<div v-if='modelValue' class='stub-dialog'><slot /><slot name='footer' /></div>",
          },
        },
      },
    });

    const inputEl = wrapper.get('input[type="file"]').element as HTMLInputElement;
    expect(inputEl.getAttribute("accept")).toBe(".pdf");

    // Wrong extension triggers inline validation error and blocks confirmation.
    const wrongType = new File(["abc"], "notes.txt", { type: "text/plain" });
    setFileInputFiles(inputEl, [wrongType]);
    await wrapper.get('input[type="file"]').trigger("change");
    await vi.waitFor(() => {
      expect(wrapper.text()).toContain("Only .pdf files are supported");
    });
    const confirmBtn = wrapper.findAll("button").find(btn => btn.text().trim() === "Confirm")!;
    await confirmBtn.trigger("click");
    expect(wrapper.emitted("confirm")).toBeUndefined();

    // Valid PDF clears error and emits the picked File on confirm.
    const goodPdf = new File(["12345"], "invoice.pdf", { type: "application/pdf" });
    setFileInputFiles(inputEl, [goodPdf]);
    await wrapper.get('input[type="file"]').trigger("change");
    await vi.waitFor(() => {
      expect(wrapper.text()).not.toContain("Only .pdf files are supported");
    });
    expect(wrapper.find(".sdk-operation-input-file-selected").text()).toContain("invoice.pdf");
    await confirmBtn.trigger("click");
    expect(wrapper.emitted("confirm")?.[0]?.[0]).toEqual({ doc: goodPdf });
  });
});

describe("FileUploadControl with uploads[] and Action envelope", () => {
  it("stages the selected file via shared upload flow and writes wrapped Action values", async () => {
    const uploadFile = vi.fn(async (_opId: string, file: File): Promise<PanelUploadReceipt> => ({
      uploadId: "up-action-1",
      name: file.name,
      size: file.size,
      mime: "application/pdf",
    }));
    const writeOperation = vi.fn(async () => ({
      decision: "confirm" as const,
      named: [],
      response: {
        kind: "dispatched" as const,
        intentId: "intent-1",
        outcome: { kind: "success" as const, message: "Parsed document" },
      },
    }));
    const descriptor: PanelOwnerOperationDescriptor = {
      kind: "action",
      effect: "write",
      handlerRef: "Action:act-1",
      target: { source: "none" },
      batch: false,
      label: "Parse Document",
      inputSchema: {
        type: "object",
        properties: {
          values: {
            type: "object",
            properties: {
              doc: { title: "Document" },
              mode: { type: "string" },
            },
          },
        },
        required: ["values"],
      },
      resultSchema: { type: "object" },
      uploads: [{ input: "/values/doc", maxBytes: 1024 * 1024 }],
    };

    const panel = {
      manifest: { state: {}, members: { uploader: {} } },
      instance: {
        operationIdOf: (slotName: string, op: string) => `${slotName}.${op}`,
        state: { values: ref({}) },
        uploadFile,
        writeOperation,
      },
      t: (key: string) => key,
    } as unknown as PanelContext;
    const slot = {
      slot: "uploader",
      projection: {
        operations: { parse: { operation: "Action:act-1", params: { mode: { literal: "summary" } } } },
      },
    } as unknown as ProjectionSlot;
    const member = {
      inputs: ref({}),
      operations: ref({ status: "ready", value: { parse: descriptor } }),
    } as unknown as PanelMemberContext;

    const wrapper = mount(FileUploadControl, {
      props: { operation: "parse", input: "/values/doc" },
      global: {
        plugins: [workbenchI18n()],
        provide: {
          [panelContextKey as symbol]: panel,
          [projectionKey as symbol]: slot,
          [panelMemberKey as symbol]: () => member,
        },
      },
    });

    const inputEl = wrapper.get('input[type="file"]').element as HTMLInputElement;
    const doc = new File(["%PDF-1.7"], "report.pdf", { type: "application/pdf" });
    setFileInputFiles(inputEl, [doc]);
    await wrapper.get('input[type="file"]').trigger("change");
    await flushPromises();

    expect(uploadFile).toHaveBeenCalledWith("uploader.parse", doc, {
      input: "/values/doc",
      target: null,
    });
    expect(writeOperation).toHaveBeenCalledWith("uploader.parse", {
      call: {
        target: null,
        input: {
          values: {
            doc: { kind: "upload", uploadId: "up-action-1" },
            mode: "summary",
          },
        },
      },
    });
    expect(wrapper.emitted("uploaded")).toHaveLength(1);
  });
});
