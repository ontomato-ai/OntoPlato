import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, defineComponent, nextTick, provide, ref } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import publicEn from "@ontomato/platform-core/locales/en";
import type { DirectPanelManifest } from "@ontomato/contracts/panel-manifest";
import type { DirectProjection } from "@ontomato/contracts/product-panels";
import type { ProductPanelReadResponse } from "@ontomato/contracts/panel-host";
import type { PanelFormDescription, PanelFormField, PanelFormValues } from "@ontomato/contracts/panel-projection";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-types";
import { randomId } from "@ontomato/contracts/random-id";
import { mountDirectPanel } from "@ontomato/panel-runtime/core/direct-mount";
import { panelContextKey } from "@ontomato/panel-runtime/core/context";
import { directPanelContext, type PanelMemberReadRequest } from "@ontomato/panel-runtime/core/direct";
import { directRun, noOperations } from "./panel-frame";

const baseRecord = {
  domainId: "d",
  ownerId: "o",
  revision: 1,
  createdAt: "",
  updatedAt: "",
  editable: false,
  visibility: "domain" as const,
  description: "",
};

const cleanups: (() => void)[] = [];

afterEach(() => {
  while (cleanups.length) cleanups.pop()!();
  document.body.innerHTML = "";
});

function setFieldValue(root: HTMLElement, path: string, value: string) {
  const input = root.querySelector<HTMLInputElement | HTMLTextAreaElement>(
    `[data-field="${path}"] input, [data-field="${path}"] textarea`,
  );
  expect(input, `expected input for field ${path}`).not.toBeNull();
  input!.value = value;
  input!.dispatchEvent(new Event("input"));
}

function mountForm(options: {
  mode: "create" | "edit";
  config?: DirectProjection["config"];
  fields: PanelFormField[];
  values: PanelFormValues;
  describe?: (request: PanelMemberReadRequest) => Promise<PanelFormDescription> | PanelFormDescription;
  onSave?: (input: Record<string, unknown>) => { ok: true } | { refuse: { message: string; fields: Record<string, string> } };
}) {
  const creating = options.mode === "create";
  const projection: DirectProjection = {
    ...baseRecord,
    id: "validation-form",
    name: "Validation form",
    componentId: "@ontomato/sdk:ObjectForm",
    inputs: {
      ...(creating ? {} : { item: { kind: "object", objectType: AGENT_DEFINITION } }),
      values: { kind: "json" },
      changedField: { kind: "scalar", type: "string" },
    },
    outputs: {},
    config: options.config ?? {},
    data: creating
      ? {
          createForm: {
            source: { type: { kind: "PlatformObjectType", id: AGENT_DEFINITION } },
            read: "createForm",
            params: { values: { input: "values" }, changedField: { input: "changedField" } },
          },
        }
      : {
          form: {
            source: { object: { input: "item" } },
            read: "form",
            params: { values: { input: "values" }, changedField: { input: "changedField" } },
          },
        },
    operations: {
      save: {
        operation: { kind: "PlatformOperation", id: `${AGENT_DEFINITION}.save` },
        target: creating ? { literal: { className: AGENT_DEFINITION, primaryKey: "new" } } : { input: "item" },
      },
    },
  };

  const manifest: DirectPanelManifest = {
    state: creating
      ? {}
      : { item: { type: { kind: "object", objectType: AGENT_DEFINITION }, personal: false, deepLink: false, external: false } },
    members: {
      form: {
        target: { projectionId: projection.id },
        ...(creating ? {} : { inputs: { item: { state: "item" } } }),
      },
    },
  };

  let lastIntentInput: Record<string, unknown> = {};
  const requests = {
    request: async (path: string, init?: { body?: unknown }) => {
      if (path === "/panel-operations/intents") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { call?: { input?: Record<string, unknown> } };
        lastIntentInput = body.call?.input ?? {};
        return Response.json({
          intentId: randomId(),
          operationId: "form.save",
          label: creating ? "Create" : "Save",
          confirmation: { kind: "none" },
        });
      }
      return Response.json({ projection });
    },
  };

  const defaultDescription = (): PanelFormDescription => ({
    fields: options.fields,
    values: options.values,
    errors: [],
    save: { method: creating ? "POST" : "PUT", path: "/functions", bodySchema: {} },
    ...(creating ? {} : { revision: 1 }),
  });

  const mount = mountDirectPanel({
    manifest,
    run: directRun({
      pageKey: "validation-test",
      url: () => "/functions",
      label: () => "Validation test",
      initial: creating ? {} : { item: { className: AGENT_DEFINITION, primaryKey: "fn-1" } },
    }),
    messages: { en: { Basics: "Basics", Advanced: "Advanced" } },
    locale: ref("en"),
    defaultLocale: "en",
    requests,
    use: { applicationId: "app", useId: "validation-test" },
    expandPageComposer: noOperations.expandPageComposer,
    navigate: noOperations.navigate,
    nested: noOperations.nested,
    confirmOperation: async (preparation) => {
      const result = options.onSave?.(lastIntentInput) ?? { ok: true as const };
      if ("refuse" in result) {
        return {
          decision: "confirm",
          response: {
            kind: "dispatched",
            intentId: preparation.intentId,
            outcome: {
              kind: "refusal",
              code: "VALIDATION_FAILED",
              message: result.refuse.message,
              errors: Object.entries(result.refuse.fields).map(([field, message]) => ({
                field,
                code: "required" as const,
                message,
              })),
            },
          },
        };
      }
      return {
        decision: "confirm",
        response: {
          kind: "dispatched",
          intentId: preparation.intentId,
          outcome: { kind: "success", data: { id: "fn-1" }, affected: { objects: [], objectTypes: [] } },
        },
      };
    },
    read: async (request): Promise<ProductPanelReadResponse> => {
      if (request.operations) {
        return {
          status: "ready",
          value: {
            save: {
              kind: "form.save",
              handlerRef: `${AGENT_DEFINITION}.save`,
              label: creating ? "Create" : "Save",
              effect: "write",
              target: { source: "input", input: "item" },
              inputSchema: {},
              resultSchema: {},
              batch: false,
            },
          } as never,
        };
      }
      const value = options.describe ? await options.describe(request) : defaultDescription();
      return { status: "ready", value: value as never };
    },
  });

  const element = document.createElement("div");
  document.body.append(element);
  const panelContext = directPanelContext(mount.instance);
  const i18n = createI18n({ legacy: false, locale: "en", messages: { en: publicEn } });
  const app = createApp(defineComponent({
    setup() {
      provide(panelContextKey, panelContext);
      return () => mount.member("form");
    },
  }));
  app.use(i18n);
  app.use(ElementPlus);
  app.mount(element);
  cleanups.push(() => {
    app.unmount();
    mount.dispose();
  });

  return { element, mount };
}

describe("ObjectForm validation presentation rules", () => {
  it("hides required errors on untouched fields before submit, clears errors immediately on edit, and omits footer count when all errors are visible", async () => {
    const fields: PanelFormField[] = [
      { path: "/name", label: "Name", required: true, readOnly: false, valueSchema: { type: "string", maxLength: 50 }, control: { kind: "text" } },
      { path: "/mode", label: "Mode", required: true, readOnly: false, refreshOnChange: true, valueSchema: { type: "string" }, control: { kind: "text" } },
    ];
    const { element, mount } = mountForm({
      mode: "create",
      fields,
      values: { name: "", mode: "a" },
      describe: (req) => ({
        fields,
        values: (req.inputs.values as PanelFormValues | undefined) ?? { name: "", mode: "a" },
        // Owner returns a required error on untouched /name during refreshOnChange on /mode.
        errors: req.inputs.changedField === "/mode"
          ? [{ field: "/name", code: "required", message: "This field is required." }]
          : [],
        save: { method: "POST", path: "/functions", bodySchema: {} },
      }),
      onSave: () => ({
        refuse: {
          message: "This field is required.",
          fields: { "/name": "This field is required." },
        },
      }),
    });

    await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).not.toBeNull());

    // Editing /mode triggers refreshOnChange, but untouched /name must NOT show a required error before save.
    setFieldValue(element, "/mode", "b");
    await vi.waitFor(() => expect(mount.instance.forms.handle("form")?.values.value.mode).toBe("b"));
    await nextTick();
    expect(element.querySelector('[data-field="/name"] .el-form-item__error')).toBeNull();
    // Create form must NOT show "N changes" counter.
    expect(element.querySelector(".sdk-owner-form-unsaved")).toBeNull();

    // Clicking Create submits and surfaces /name required error, without redundant footer "1 field needs changing".
    const createBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-owner-form-actions button")]
      .find((btn) => btn.textContent?.trim() === "Create")!;
    await vi.waitFor(() => expect(createBtn.disabled).toBe(false));
    createBtn.click();
    await vi.waitFor(() => {
      expect(element.querySelector('[data-field="/name"] .el-form-item__error')?.textContent).toContain("This field is required.");
    });
    expect(element.querySelector(".sdk-owner-form-refusal-count")).toBeNull();
    expect(element.querySelector(".sdk-owner-form-refusal")).toBeNull();

    // Editing /name immediately clears its old error and never flashes a fallback footer refusal.
    setFieldValue(element, "/name", "Orders");
    await vi.waitFor(() => {
      expect(element.querySelector('[data-field="/name"] .el-form-item__error')).toBeNull();
    });
    expect(element.querySelector(".sdk-owner-form-refusal")).toBeNull();
  });

  it("does not trigger validation errors when refreshing a create-form draft via refreshObjects or refreshDraft", async () => {
    const fields: PanelFormField[] = [
      { path: "/name", label: "Name", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
    ];
    let describeCalls = 0;
    const { element, mount } = mountForm({
      mode: "create",
      fields,
      values: { name: "" },
      describe: (req) => {
        describeCalls += 1;
        return {
          fields,
          values: (req.inputs.values as PanelFormValues | undefined) ?? { name: "" },
          // Even if an owner returns validation errors on draft refresh, ObjectForm suppresses them on create draft refresh.
          errors: req.inputs.values ? [{ field: "/name", code: "invalid_format", message: "Should not appear on refresh" }] : [],
          save: { method: "POST", path: "/functions", bodySchema: {} },
        };
      },
    });

    await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).not.toBeNull());
    expect(describeCalls).toBe(1);

    await mount.instance.refreshObjects();
    await vi.waitFor(() => expect(describeCalls).toBeGreaterThanOrEqual(2));
    await nextTick();
    expect(element.querySelector('[data-field="/name"] .el-form-item__error')).toBeNull();

    await mount.instance.forms.handle("form")!.refreshDraft();
    await nextTick();
    expect(element.querySelector('[data-field="/name"] .el-form-item__error')).toBeNull();
  });

  it("drops stale askOwner errors for fields edited while the refreshOnChange request was in flight", async () => {
    const fields: PanelFormField[] = [
      { path: "/model", label: "Model", required: true, readOnly: false, refreshOnChange: true, valueSchema: { type: "string" }, control: { kind: "text" } },
      { path: "/name", label: "Name", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
    ];
    let resolveAsk!: (desc: PanelFormDescription) => void;
    const { element, mount } = mountForm({
      mode: "edit",
      fields,
      values: { model: "", name: "" },
      describe: (req) => {
        if (req.inputs.changedField === "/model") {
          return new Promise<PanelFormDescription>((resolve) => { resolveAsk = resolve; });
        }
        return {
          fields,
          values: { model: "", name: "" },
          errors: [],
          save: { method: "PUT", path: "/functions", bodySchema: {} },
          revision: 1,
        };
      },
    });

    await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).not.toBeNull());
    const handle = mount.instance.forms.handle("form")!;

    // Prefill sequence: setting /model starts refreshOnChange while /name is still blank, then /name is set immediately.
    handle.set("/model", "gpt-4o");
    handle.set("/name", "gpt-4o");
    await nextTick();

    resolveAsk({
      fields,
      values: { model: "gpt-4o", name: "" },
      errors: [{ field: "/name", code: "invalid_format", message: "Stale error from before /name was filled" }],
      save: { method: "PUT", path: "/functions", bodySchema: {} },
      revision: 1,
    });
    await vi.waitFor(() => expect(handle.values.value.name).toBe("gpt-4o"));
    await nextTick();
    expect(element.querySelector('[data-field="/name"] .el-form-item__error')).toBeNull();
  });

  it("applies owner valueSchema maxLength and word-limit counters on text and localized-text inputs (excluding secrets)", async () => {
    const fields: PanelFormField[] = [
      { path: "/name", label: "Name", required: true, readOnly: false, valueSchema: { type: "string", maxLength: 200 }, control: { kind: "text" } },
      { path: "/secret", label: "Secret", required: false, readOnly: false, valueSchema: { type: "string", maxLength: 100 }, control: { kind: "text", secret: true } },
      {
        path: "/titles",
        label: "Titles",
        required: true,
        readOnly: false,
        valueSchema: { type: "object", additionalProperties: { type: "string", maxLength: 80 } },
        control: {
          kind: "localized-text",
          primaryLocale: "en",
          locales: [{ code: "en", label: "English" }, { code: "zh-CN", label: "简体中文" }],
        },
      },
    ];
    const { element } = mountForm({
      mode: "create",
      fields,
      values: { name: "Hello", secret: "sk-1", titles: { en: "Hi" } },
    });

    await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).not.toBeNull());

    const nameInput = element.querySelector<HTMLInputElement>('[data-field="/name"] input')!;
    expect(nameInput.getAttribute("maxlength")).toBe("200");
    expect(element.querySelector('[data-field="/name"] .el-input__count')?.textContent).toContain("5 / 200");

    const secretInput = element.querySelector<HTMLInputElement>('[data-field="/secret"] input')!;
    expect(secretInput.getAttribute("maxlength")).toBe("100");
    expect(element.querySelector('[data-field="/secret"] .el-input__count')).toBeNull();

    const localizedInput = element.querySelector<HTMLInputElement>('[data-field="/titles"] input')!;
    expect(localizedInput.getAttribute("maxlength")).toBe("80");
    expect(element.querySelector('[data-field="/titles"] .el-input__count')?.textContent).toContain("2 / 80");
  });

  it("shows footer refusal count when an errored field is hidden on another tab, and hides it once the user switches to that tab", async () => {
    const fields: PanelFormField[] = [
      { path: "/name", label: "Name", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
      { path: "/code", label: "Code", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
    ];
    const { element } = mountForm({
      mode: "edit",
      config: {
        presentation: "tabs",
        groups: [
          { key: "basics", titleKey: "Basics", fields: ["/name"] },
          { key: "advanced", titleKey: "Advanced", fields: ["/code"] },
        ],
      },
      fields,
      values: { name: "ok", code: "" },
      onSave: () => ({
        refuse: { message: "Fix fields", fields: { "/code": "Code is required" } },
      }),
    });

    await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).not.toBeNull());
    setFieldValue(element, "/name", "updated");
    await nextTick();

    const saveBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-owner-form-actions button")]
      .find((btn) => btn.textContent?.trim() === "Save")!;
    saveBtn.click();

    await vi.waitFor(() => {
      expect(element.querySelector(".sdk-owner-form-refusal-count")).not.toBeNull();
    });

    HTMLElement.prototype.scrollIntoView = vi.fn();
    element.querySelector<HTMLButtonElement>(".sdk-owner-form-refusal-count")!.click();
    await vi.waitFor(() => {
      expect(element.querySelector('[data-field="/code"] .el-form-item__error')?.textContent).toContain("Code is required");
    });
    // Now /code is visible on screen -> footer count disappears.
    expect(element.querySelector(".sdk-owner-form-refusal-count")).toBeNull();
  });

  it("hides all initial owner validation errors on untouched fields of a create form until touched or submitted", async () => {
    const fields: PanelFormField[] = [
      { path: "/name", label: "Name", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
      { path: "/parentId", label: "Parent", required: false, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
    ];
    const { element } = mountForm({
      mode: "create",
      fields,
      values: { name: "", parentId: "" },
      describe: () => ({
        fields,
        values: { name: "", parentId: "" },
        errors: [
          { field: "/name", code: "required", message: "Name is required." },
          { field: "/parentId", code: "invalid_option", message: "Select a valid parent." },
        ],
        save: { method: "POST", path: "/functions", bodySchema: {} },
      }),
      onSave: () => ({
        refuse: {
          message: "Please fix errors.",
          fields: { "/name": "Name is required." },
        },
      }),
    });

    await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).not.toBeNull());
    await nextTick();

    // Neither required nor non-required errors appear on an untouched create form before submit.
    expect(element.querySelector('[data-field="/name"] .el-form-item__error')).toBeNull();
    expect(element.querySelector('[data-field="/parentId"] .el-form-item__error')).toBeNull();

    // Submitting reveals the errors immediately.
    const createBtn = [...element.querySelectorAll<HTMLButtonElement>(".sdk-owner-form-actions button")]
      .find((btn) => btn.textContent?.trim() === "Create")!;
    createBtn.click();
    await vi.waitFor(() => {
      expect(element.querySelector('[data-field="/name"] .el-form-item__error')?.textContent).toContain("Name is required.");
    });
  });
});
