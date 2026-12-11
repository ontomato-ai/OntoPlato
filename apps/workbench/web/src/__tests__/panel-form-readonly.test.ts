/* eslint-disable vue/one-component-per-file -- test harnesses define inline Vue wrapper shells */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, ref } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import publicEn from "@ontomato/platform-core/locales/en";
import type { DirectPanelManifest } from "@ontomato/contracts/panel-manifest";
import type { DirectProjection } from "@ontomato/contracts/product-panels";
import type { ProductPanelReadResponse } from "@ontomato/contracts/panel-host";
import type { PanelFormField, PanelFormValues } from "@ontomato/contracts/panel-projection";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import { FUNCTION } from "@ontomato/contracts/platform-object-types";
import { createDirectPanelInstance } from "@ontomato/panel-runtime/core/direct";
import PanelMember from "@ontomato/panel-runtime/core/PanelMember.vue";
import { createPanelText } from "@ontomato/panel-runtime/core/text";
import { noOperations } from "./panel-frame";

/*
 * A form its owner keeps read-only (a function an action uses, 2026-11-21 acceptance F-01): the reason the owner gives
 * is said once for the form, not under every field it applies to, and a field with a reason of its own still says it.
 */

const record = { domainId: "d", ownerId: "o", revision: 1, createdAt: "", updatedAt: "", editable: false, visibility: "domain" as const, description: "" };
const fn = { className: FUNCTION, primaryKey: "fn-1" };
const projection: DirectProjection = {
  ...record, id: "function-form", name: "Function", componentId: "@ontomato/sdk:ObjectForm",
  inputs: { fn: { kind: "object", objectType: FUNCTION }, values: { kind: "json" }, changedField: { kind: "scalar", type: "string" } },
  outputs: {}, config: {},
  data: { form: { source: { object: { input: "fn" } }, read: "form", params: { values: { input: "values" }, changedField: { input: "changedField" } } } },
  operations: { save: { operation: { kind: "PlatformOperation", id: `${FUNCTION}.save` }, target: { input: "fn" } } },
};
const manifest: DirectPanelManifest = {
  state: { fn: { type: { kind: "object", objectType: FUNCTION }, personal: false, deepLink: true, external: false } },
  members: { form: { target: { projectionId: projection.id }, inputs: { fn: { state: "fn" } } } },
};
const USED = "A function an action uses cannot be changed or deleted";
const field = (path: string, label: string, control: Record<string, unknown>, more: Record<string, unknown> = {}) =>
  ({ path, label, control, valueSchema: {}, required: false, readOnly: true, readOnlyReason: USED, ...more });
const description = {
  fields: [
    field("/name", "Name", { kind: "text" }),
    field("/description", "Description", { kind: "text", multiline: true }),
    field("/parameters", "Parameters", { kind: "object-array", itemFields: [field("/name", "Parameter", { kind: "text" })] }),
    field("/code", "Code", { kind: "text" }, { readOnlyReason: "Only the owner's editor changes code" }),
  ],
  values: { name: "Adjust age", description: "Sets an age", parameters: [{ name: "personId" }], code: "pass" },
  errors: [], revision: 1,
  save: { method: "PUT", path: "/functions/:id", bodySchema: {} },
};
const saveDescriptor: PanelOwnerOperationDescriptor = {
  kind: "form.save",
  handlerRef: `${FUNCTION}.save`,
  label: "Save",
  effect: "write",
  target: { source: "input", input: "fn" },
  inputSchema: {},
  resultSchema: {},
  batch: false,
};
const ready = (value: unknown): ProductPanelReadResponse => ({ status: "ready", value: value as never });

function mountReadOnlyForm(fields: PanelFormField[], values: PanelFormValues) {
  const instance = createDirectPanelInstance(manifest, {
    pageKey: "functions", url: () => "/functions", label: () => "Functions", initial: { fn },
    text: createPanelText({}, ref("en"), "en"), ...noOperations,
    readProjection: async () => projection,
    read: async (request) => (request.operations
      ? ready({ save: saveDescriptor })
      : ready({
          fields,
          values,
          errors: [],
          revision: 1,
          save: { method: "PUT", path: "/functions/:id", bodySchema: {} },
        })),
  });
  const element = document.createElement("div");
  document.body.append(element);
  const app = createApp({ render: () => h(PanelMember, { instance, member: "form" }) });
  app.use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } })).use(ElementPlus).mount(element);
  return { element, instance, unmount: () => app.unmount() };
}

afterEach(() => {
  document.body.innerHTML = "";
});

it("says a reason the owner gives several fields once for the form, and a field's own reason beside it", async () => {
  const instance = createDirectPanelInstance(manifest, {
    pageKey: "functions", url: () => "/functions", label: () => "Functions", initial: { fn },
    text: createPanelText({}, ref("en"), "en"), ...noOperations,
    readProjection: async () => projection,
    read: async (request) => (request.operations ? ready({}) : ready(description)),
  });
  const element = document.createElement("div");
  document.body.append(element);
  createApp({ render: () => h(PanelMember, { instance, member: "form" }) })
    .use(createI18n({ legacy: false, locale: "en", messages: { en: publicEn } })).use(ElementPlus).mount(element);
  await vi.waitFor(() => expect(element.querySelector('[data-field="/name"] input')).toBeTruthy());

  const text = element.textContent ?? "";
  expect(text.split(USED).length - 1).toBe(1);
  expect(element.querySelector('[data-field="/name"]')?.textContent).not.toContain(USED);
  expect(element.querySelector('[data-field="/code"]')?.textContent).toContain("Only the owner's editor changes code");
  // A read-only field is marked so, and its value stays the owner's text to read.
  expect(element.querySelector('[data-field="/name"]')?.classList.contains("is-readonly")).toBe(true);
  expect(element.querySelector<HTMLInputElement>('[data-field="/name"] input')?.value).toBe("Adjust age");
});

describe("ObjectForm readOnly radio, checkbox, and choice-matrix controls", () => {
  it("disables every radio and checkbox input even when option.disabled is explicitly false and blocks dirty state", async () => {
    const fields: PanelFormField[] = [
      {
        path: "/operationType",
        label: "Operation type",
        required: true,
        readOnly: true,
        readOnlyReason: "Operation type cannot be changed after saving.",
        valueSchema: { type: "string" },
        control: {
          kind: "select",
          presentation: "radio",
          multiple: false,
          options: [
            { value: "OPERATION_READ", label: "Read", description: null, disabled: false, disabledReason: null },
            { value: "OPERATION_WRITE", label: "Write", description: null, disabled: false, disabledReason: null },
          ],
        },
      },
      {
        path: "/capabilities",
        label: "Capabilities",
        required: false,
        readOnly: true,
        valueSchema: { type: "array" },
        control: {
          kind: "select",
          presentation: "checkbox",
          multiple: true,
          options: [
            { value: "batch", label: "Batch", description: null, disabled: false, disabledReason: null },
            { value: "stream", label: "Stream", description: null, disabled: false, disabledReason: null },
          ],
        },
      },
      {
        path: "/description",
        label: "Description",
        required: false,
        readOnly: false,
        valueSchema: { type: "string" },
        control: { kind: "text", multiline: false },
      },
    ];
    const initialValues: PanelFormValues = {
      operationType: "OPERATION_READ",
      capabilities: ["batch"],
      description: "Saved function",
    };

    const harness = mountReadOnlyForm(fields, initialValues);
    try {
      await vi.waitFor(() => {
        expect(harness.element.querySelectorAll('[data-field="/operationType"] input[type="radio"]').length).toBe(2);
        expect(harness.element.querySelectorAll('[data-field="/capabilities"] input[type="checkbox"]').length).toBe(2);
      });

      const radios = [...harness.element.querySelectorAll<HTMLInputElement>('[data-field="/operationType"] input[type="radio"]')];
      const checkboxes = [...harness.element.querySelectorAll<HTMLInputElement>('[data-field="/capabilities"] input[type="checkbox"]')];

      expect(radios.every((input) => input.disabled)).toBe(true);
      expect(checkboxes.every((input) => input.disabled)).toBe(true);

      // Attempt clicking the second radio label and dispatching change on the input directly.
      const radioLabels = [...harness.element.querySelectorAll<HTMLElement>('[data-field="/operationType"] label.el-radio')];
      radioLabels[1]!.click();
      radios[1]!.dispatchEvent(new Event("change", { bubbles: true }));

      // Attempt toggling the second checkbox label and dispatching change on the input directly.
      const checkboxLabels = [...harness.element.querySelectorAll<HTMLElement>('[data-field="/capabilities"] label.el-checkbox')];
      checkboxLabels[1]!.click();
      checkboxes[1]!.dispatchEvent(new Event("change", { bubbles: true }));

      // Verify ObjectForm's control write boundary rejects direct control writes to readOnly paths.
      const handle = harness.instance.forms.handle("form")!;
      handle.setFromControl!("/operationType", "OPERATION_WRITE");
      handle.setFromControl!("/capabilities", ["batch", "stream"]);
      await nextTick();

      expect(handle.values.value).toEqual(initialValues);
      expect(handle.dirty.value).toBe(false);
      expect(harness.instance.forms.dirty()).toBe(false);
      expect(harness.element.querySelector(".sdk-owner-form-unsaved")).toBeNull();
      expect(harness.element.querySelector(".sdk-owner-form-actions")).toBeNull();
    } finally {
      harness.unmount();
    }
  });

  it("disables choice-matrix radios and radio-buttons on allReadOnly forms even when option.disabled is false", async () => {
    const fields: PanelFormField[] = [
      {
        path: "/matrixCards",
        label: "Access levels",
        required: false,
        readOnly: true,
        readOnlyReason: USED,
        valueSchema: { type: "object" },
        control: {
          kind: "choice-matrix",
          rows: [{ key: "orders", label: "Orders", disabled: false, disabledReason: null }],
          options: [
            { value: "none", label: "None", description: null, disabled: false, disabledReason: null },
            { value: "read", label: "Read", description: null, disabled: false, disabledReason: null },
          ],
        },
      },
      {
        path: "/matrixTable",
        label: "Field levels",
        required: false,
        readOnly: true,
        readOnlyReason: USED,
        valueSchema: { type: "object" },
        control: {
          kind: "choice-matrix",
          presentation: "table",
          rows: [{ key: "amount", label: "Amount", disabled: false, disabledReason: null }],
          options: [
            { value: "hidden", label: "Hidden", description: null, disabled: false, disabledReason: null },
            { value: "visible", label: "Visible", description: null, disabled: false, disabledReason: null },
          ],
        },
      },
    ];
    const initialValues: PanelFormValues = {
      matrixCards: { orders: "read" },
      matrixTable: { amount: "visible" },
    };

    const harness = mountReadOnlyForm(fields, initialValues);
    try {
      await vi.waitFor(() => {
        expect(harness.element.querySelectorAll('[data-field="/matrixCards"] input[type="radio"]').length).toBe(2);
        expect(harness.element.querySelectorAll('[data-field="/matrixTable"] input[type="radio"]').length).toBe(2);
      });

      const cardRadios = [...harness.element.querySelectorAll<HTMLInputElement>('[data-field="/matrixCards"] input[type="radio"]')];
      const tableRadios = [...harness.element.querySelectorAll<HTMLInputElement>('[data-field="/matrixTable"] input[type="radio"]')];

      expect(cardRadios.every((input) => input.disabled)).toBe(true);
      expect(tableRadios.every((input) => input.disabled)).toBe(true);

      const handle = harness.instance.forms.handle("form")!;
      handle.setFromControl!("/matrixCards", { orders: "none" });
      handle.setFromControl!("/matrixTable", { amount: "hidden" });
      await nextTick();

      expect(handle.values.value).toEqual(initialValues);
      expect(handle.dirty.value).toBe(false);
      expect(harness.element.querySelector(".sdk-owner-form-unsaved")).toBeNull();
      expect(harness.element.querySelector(".sdk-owner-form-actions")).toBeNull();
    } finally {
      harness.unmount();
    }
  });
});
