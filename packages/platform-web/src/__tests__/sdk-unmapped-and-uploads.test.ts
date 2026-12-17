import { computed, ref } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import { describe, expect, it, vi } from "vitest";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import { PANEL_UPLOAD_RECEIPTS } from "@ontomato/contracts/panel-upload";
import { FileUploadControl, ObjectForm } from "@ontomato/apps-sdk/base";
import { panelContextKey, projectionKey, type PanelContext } from "@ontomato/panel-runtime/core/context";
import { panelMemberKey, type PanelMemberContext } from "@ontomato/panel-runtime/core/member";
import { directMountKey } from "@ontomato/panel-runtime/core/direct-projection";

type TestProjection = PanelMemberContext["projection"];

function makeProjection(
  partial: {
    id: string;
    name: string;
    componentId: string;
    data?: TestProjection["data"];
    operations?: TestProjection["operations"];
    outputs?: TestProjection["outputs"];
  },
): TestProjection {
  return {
    id: partial.id,
    name: partial.name,
    description: partial.name,
    componentId: partial.componentId,
    data: partial.data ?? {},
    operations: partial.operations,
    config: {},
    inputs: {},
    outputs: partial.outputs ?? {},
    source: "builtin" as const,
    domainId: null,
    ownerId: null,
    visibility: "domain" as const,
    editable: false,
    deletable: false,
    revision: 1,
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
  } as unknown as TestProjection;
}

const i18n = createI18n({
  legacy: false,
  locale: "en",
  missingWarn: false,
  fallbackWarn: false,
  messages: {
    en: {
      platform: {
        uploadFile: "{name} ({size})",
        uploadInvalidType: "Invalid type: {accept}",
        uploadTooLarge: "Too large: {size}",
        uploadTooMany: "At most {count} files",
        uploadUploading: "Uploading...",
        operationDone: "Done",
        operationUnknown: "Failed: {message}",
        cancel: "Cancel",
        save: "Save",
        loading: "Loading",
        retry: "Retry",
        errorCodeLabel: "Error code",
      },
    },
  },
});

function createPanelStub(
  overrides?: Partial<PanelContext["instance"]>,
  members?: Parameters<typeof definePanel>[0]["members"],
): PanelContext {
  const manifest = definePanel({
    state: {},
    members: members ?? {
      slotA: { target: { projectionId: "proj-a" } },
    },
  });
  return {
    manifest,
    t: (key: string) => key,
    navigate: vi.fn(),
    notify: vi.fn(),
    instance: {
      manifest,
      operationIdOf: (member: string, name: string) => `${member}.${name}`,
      memberPathOf: (slot: string) => slot,
      state: { values: ref({}), set: vi.fn(), setState: vi.fn() },
      forms: {
        register: vi.fn(() => vi.fn()),
        handle: vi.fn(() => null),
        snapshot: vi.fn(() => null),
        takeStashedDraft: vi.fn(() => null),
        stashDraft: vi.fn(),
        submit: vi.fn(),
      },
      registerActionHandler: vi.fn(() => vi.fn()),
      onOperationCompleted: vi.fn(() => vi.fn()),
      setMemberOutput: vi.fn(),
      clearMemberOutput: vi.fn(),
      isDisposed: () => false,
      uploadFile: vi.fn(),
      readOperation: vi.fn(),
      writeOperation: vi.fn(),
      ...overrides,
    },
  } as unknown as PanelContext;
}

describe("FileUploadControl with unavailable unmapped inputs, multi-file uploads, and stage-only mode", () => {
  it("renders disabled with unavailable reason when descriptor is unavailable and omits uploads", async () => {
    const projection = makeProjection({
      id: "builtin-product-test-upload",
      name: "Upload",
      componentId: "@ontomato/sdk:FileUploadControl",
      operations: {
        upload: { unmappedInput: "optionalAttachment" },
      },
    });
    const unavailableDescriptor: PanelOwnerOperationDescriptor = {
      handlerRef: "market:unmapped:optionalAttachment",
      label: "Upload",
      kind: "action",
      effect: "write",
      batch: false,
      target: { source: "none" },
      inputSchema: { type: "object", properties: {} },
      resultSchema: { type: "object" },
      unavailable: { code: "MARKET_INPUT_UNMAPPED", reason: "Optional input 'optionalAttachment' is not mapped." },
    };
    const member: PanelMemberContext = {
      projection,
      inputs: ref({}),
      operations: computed(() => ({ status: "ready" as const, value: { upload: unavailableDescriptor } })),
      data: {
        use: () => computed(() => ({ status: "loading" as const })),
        refresh: vi.fn(),
      },
      output: vi.fn(),
    } as unknown as PanelMemberContext;

    const wrapper = mount(FileUploadControl, {
      props: { operation: "upload", label: "Upload file" },
      global: {
        plugins: [i18n],
        provide: {
          [panelContextKey as symbol]: createPanelStub(),
          [projectionKey as symbol]: { slot: "slotA", projection, inputs: {} },
          [panelMemberKey as symbol]: () => member,
        },
      },
    });
    await flushPromises();

    const button = wrapper.find("button");
    expect(button.attributes("disabled")).toBeDefined();
    expect(wrapper.html()).toContain("Upload file");
    wrapper.unmount();
  });

  it("enables multiple selection when maxFiles > 1 and dispatches read operations with staged files", async () => {
    const projection = makeProjection({
      id: "builtin-product-test-market-packages",
      name: "Market packages",
      componentId: "@ontomato/sdk:FileUploadControl",
      operations: {
        inspect: { operation: { kind: "PlatformOperation", id: "market.inspectPackages" } },
      },
    });
    const descriptor: PanelOwnerOperationDescriptor = {
      handlerRef: "market.inspectPackages",
      label: "Choose packages",
      kind: "action",
      effect: "read",
      batch: false,
      target: { source: "none" },
      inputSchema: { type: "object", properties: { packages: { type: "array" } } },
      resultSchema: { type: "object" },
      uploads: [{
        input: "/packages",
        accept: [{ mime: "application/zip", extension: ".zip" }],
        maxBytes: 1024 * 1024,
        maxFiles: 16,
        group: "market-packages",
      }],
    };
    const uploadFile = vi.fn(async () => ({
      files: [
        { uploadId: "u-1", name: "a.zip", size: 12, mime: "application/zip" },
        { uploadId: "u-2", name: "b.zip", size: 24, mime: "application/zip" },
      ],
    }));
    const readOperation = vi.fn(async () => ({
      kind: "json" as const,
      value: { success: true, data: { packages: [], root: null } },
    }));
    const member: PanelMemberContext = {
      projection,
      inputs: ref({}),
      operations: computed(() => ({ status: "ready" as const, value: { inspect: descriptor } })),
      data: {
        use: () => computed(() => ({ status: "loading" as const })),
        refresh: vi.fn(),
      },
      output: vi.fn(),
    } as unknown as PanelMemberContext;

    const wrapper = mount(FileUploadControl, {
      props: { operation: "inspect" },
      global: {
        plugins: [i18n],
        provide: {
          [panelContextKey as symbol]: createPanelStub({ uploadFile, readOperation }),
          [projectionKey as symbol]: { slot: "slotA", projection, inputs: {} },
          [panelMemberKey as symbol]: () => member,
        },
      },
    });
    await flushPromises();

    const inputEl = wrapper.find('input[type="file"]');
    expect(inputEl.attributes("multiple")).toBeDefined();

    const fileA = new File([new Uint8Array(12)], "a.zip", { type: "application/zip" });
    const fileB = new File([new Uint8Array(24)], "b.zip", { type: "application/zip" });
    Object.defineProperty(inputEl.element, "files", { value: [fileA, fileB], configurable: true });
    await inputEl.trigger("change");
    await flushPromises();

    expect(uploadFile).toHaveBeenCalledTimes(1);
    expect(readOperation).toHaveBeenCalledWith("slotA.inspect", {
      target: null,
      input: {
        packages: [
          { kind: "upload", uploadId: "u-1" },
          { kind: "upload", uploadId: "u-2" },
        ],
      },
    });
    const uploadedEvents = wrapper.emitted("uploaded");
    expect(uploadedEvents).toHaveLength(1);
    expect(uploadedEvents![0]![1]).toMatchObject({
      file: { uploadId: "u-1" },
      files: [{ uploadId: "u-1" }, { uploadId: "u-2" }],
    });
    wrapper.unmount();
  });

  it("stages files without dispatching in stage-only mode, publishes receipts output, and clears on unmount", async () => {
    const uploadProjection = makeProjection({
      id: "builtin-product-test-stage-only",
      name: "Market packages",
      componentId: "@ontomato/sdk:FileUploadControl",
      outputs: { [PANEL_UPLOAD_RECEIPTS]: { kind: "upload-receipts" } },
    });
    const applyProjection = makeProjection({
      id: "builtin-product-test-apply",
      name: "Apply",
      componentId: "@ontomato/sdk:OperationButton",
      operations: {
        apply: { operation: { kind: "PlatformOperation", id: "market.apply" } },
      },
    });
    const applyDescriptor: PanelOwnerOperationDescriptor = {
      handlerRef: "market.apply",
      label: "Apply packages",
      kind: "action",
      effect: "write",
      batch: false,
      target: { source: "none" },
      inputSchema: { type: "object", properties: { packages: { type: "array" } } },
      resultSchema: { type: "object" },
      uploads: [{
        input: "/packages",
        accept: [{ mime: "application/zip", extension: ".zip" }],
        maxBytes: 1024 * 1024,
        maxFiles: 16,
        group: "market-packages",
      }],
    };
    const uploadFile = vi.fn(async () => ({
      files: [
        { uploadId: "00000000-0000-4000-8000-000000000011", name: "a.zip", size: 16, mime: "application/zip" },
        { uploadId: "00000000-0000-4000-8000-000000000012", name: "b.zip", size: 32, mime: "application/zip" },
      ],
    }));
    const readOperation = vi.fn();
    const writeOperation = vi.fn();
    const setMemberOutput = vi.fn();
    const panel = createPanelStub(
      { uploadFile, readOperation, writeOperation, setMemberOutput },
      {
        marketPackages: {
          target: { projectionId: uploadProjection.id },
          upload: { member: "marketApply", operation: "apply", input: "/packages" },
        },
        marketApply: {
          target: { projectionId: applyProjection.id },
        },
      },
    );
    const uploadMember: PanelMemberContext = {
      projection: uploadProjection,
      inputs: ref({}),
      operations: computed(() => ({ status: "ready" as const, value: {} })),
      data: {
        use: () => computed(() => ({ status: "loading" as const })),
        refresh: vi.fn(),
      },
      output: vi.fn(),
    } as unknown as PanelMemberContext;
    const applyMember: PanelMemberContext = {
      projection: applyProjection,
      inputs: ref({}),
      operations: computed(() => ({ status: "ready" as const, value: { apply: applyDescriptor } })),
      data: {
        use: () => computed(() => ({ status: "loading" as const })),
        refresh: vi.fn(),
      },
      output: vi.fn(),
    } as unknown as PanelMemberContext;

    const wrapper = mount(FileUploadControl, {
      props: { label: "Choose ZIP archive(s)" },
      global: {
        plugins: [i18n],
        provide: {
          [panelContextKey as symbol]: panel,
          [projectionKey as symbol]: { slot: "marketPackages", projection: uploadProjection, inputs: {} },
          [panelMemberKey as symbol]: () => uploadMember,
          [directMountKey as symbol]: {
            instance: {
              projectionVersion: () => 1,
              memberContext: async (name: string) => (name === "marketApply" ? applyMember : uploadMember),
            },
          },
        },
      },
    });
    await flushPromises();

    const inputEl = wrapper.find('input[type="file"]');
    expect(inputEl.attributes("multiple")).toBeDefined();

    const fileA = new File([new Uint8Array(16)], "a.zip", { type: "application/zip" });
    const fileB = new File([new Uint8Array(32)], "b.zip", { type: "application/zip" });
    Object.defineProperty(inputEl.element, "files", { value: [fileA, fileB], configurable: true });
    await inputEl.trigger("change");
    await flushPromises();

    expect(uploadFile).toHaveBeenCalledWith("marketApply.apply", [fileA, fileB], { input: "/packages", target: null });
    expect(readOperation).not.toHaveBeenCalled();
    expect(writeOperation).not.toHaveBeenCalled();
    expect(setMemberOutput).toHaveBeenCalledWith("marketPackages", PANEL_UPLOAD_RECEIPTS, [
      { kind: "upload", uploadId: "00000000-0000-4000-8000-000000000011" },
      { kind: "upload", uploadId: "00000000-0000-4000-8000-000000000012" },
    ]);
    expect(wrapper.emitted("staged")).toHaveLength(1);

    wrapper.unmount();
    expect(setMemberOutput).toHaveBeenLastCalledWith("marketPackages", PANEL_UPLOAD_RECEIPTS, null);
  });
});

describe("ObjectForm with unmappedInput operation bindings", () => {
  it("does not throw when projection operations include unmappedInput bindings", async () => {
    const projection = makeProjection({
      id: "builtin-product-test-form",
      name: "Form",
      componentId: "@ontomato/sdk:ObjectForm",
      data: {
        record: {
          source: { type: { kind: "PlatformObjectType", id: "platform:Application" } },
          read: "get",
          params: {},
        },
      },
      operations: {
        save: { unmappedInput: "optionalSaveAction" },
      },
    });
    const saveDescriptor: PanelOwnerOperationDescriptor = {
      handlerRef: "market:unmapped:optionalSaveAction",
      label: "Save",
      kind: "form.save",
      effect: "write",
      batch: false,
      target: { source: "draft", slot: "slotA" },
      inputSchema: { type: "object", properties: {} },
      resultSchema: { type: "object" },
      unavailable: { code: "MARKET_INPUT_UNMAPPED", reason: "Optional action input is not mapped." },
    };
    const member: PanelMemberContext = {
      projection,
      inputs: ref({}),
      operations: computed(() => ({ status: "ready" as const, value: { save: saveDescriptor } })),
      data: {
        use: () => computed(() => ({ status: "ready" as const, value: { fields: {}, schema: { fields: [] } } })),
        refresh: vi.fn(),
        follow: vi.fn(),
      },
      output: vi.fn(),
    } as unknown as PanelMemberContext;
    const panel = createPanelStub();

    const wrapper = mount(ObjectForm, {
      props: { mode: "edit", fields: [] },
      global: {
        plugins: [i18n],
        provide: {
          [panelContextKey as symbol]: panel,
          [projectionKey as symbol]: { slot: "slotA", projection, inputs: {} },
          [panelMemberKey as symbol]: () => member,
          [directMountKey as symbol]: {
            instance: {
              projectionVersion: () => 1,
              memberContext: async () => member,
            },
          },
        },
      },
    });
    await flushPromises();

    expect(wrapper.exists()).toBe(true);
    wrapper.unmount();
  });
});
