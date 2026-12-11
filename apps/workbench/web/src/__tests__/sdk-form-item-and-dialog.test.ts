import { afterEach, describe, expect, it } from "vitest";
import { createApp, defineComponent, h, nextTick, provide, ref } from "vue";
import { ElForm } from "element-plus/es/components/form/index";
import { ElInput } from "element-plus/es/components/input/index";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { SdkFormItem, sdkFormStateKey } from "../../../../../packages/apps-sdk/src/ui/SdkFormItem";
import { SdkDialog } from "../../../../../packages/apps-sdk/src/ui/SdkDialog";

const mountedApps: Array<() => void> = [];

function mountWithI18n(component: ReturnType<typeof defineComponent>, locale = "en") {
  const i18n = workbenchI18n();
  i18n.global.locale.value = locale as typeof i18n.global.locale.value;
  const host = document.createElement("div");
  document.body.appendChild(host);
  const app = createApp(component);
  app.use(i18n);
  const vm = app.mount(host);
  mountedApps.push(() => {
    app.unmount();
    host.remove();
  });
  return { host, vm, i18n };
}

async function flushErrorDebounce() {
  await nextTick();
  await new Promise((resolve) => setTimeout(resolve, 130));
  await nextTick();
}

async function flushDialogClose() {
  await nextTick();
  await new Promise((resolve) => setTimeout(resolve, 20));
  await nextTick();
}

afterEach(() => {
  while (mountedApps.length > 0) {
    mountedApps.pop()?.();
  }
  workbenchI18n().global.locale.value = "en";
  document.body.innerHTML = "";
});

describe("SdkFormItem thin wrapper rules", () => {
  it("hides validation errors while untouched and unsubmitted, then reveals on blur/input or form submit", async () => {
    const model = ref("");
    const submitted = ref(false);
    const { host } = mountWithI18n(
      defineComponent({
        setup() {
          provide(sdkFormStateKey, { submitted });
          return () =>
            h(ElForm, { labelPosition: "top" }, () =>
              h(
                SdkFormItem,
                {
                  label: "Application name",
                  error: "This field is required.",
                },
                () =>
                  h(ElInput, {
                    modelValue: model.value,
                    "onUpdate:modelValue": (v: string) => {
                      model.value = v;
                    },
                  }),
              ),
            );
        },
      }),
    );
    await nextTick();

    // Untouched and unsubmitted: error must not render even after Element Plus's debounce window.
    await flushErrorDebounce();
    expect(host.querySelector(".el-form-item__error")).toBeNull();
    expect(host.querySelector(".sdk-form-item")).not.toBeNull();

    // Blurring the input marks the field touched and reveals the error below the field.
    const input = host.querySelector("input")!;
    input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    await flushErrorDebounce();
    expect(host.querySelector(".el-form-item__error")?.textContent?.trim()).toBe("This field is required.");
  });

  it("reveals validation error when parent form state becomes submitted even without touching the field", async () => {
    const submitted = ref(false);
    const { host } = mountWithI18n(
      defineComponent({
        setup() {
          provide(sdkFormStateKey, { submitted });
          return () =>
            h(ElForm, { labelPosition: "top" }, () =>
              h(
                SdkFormItem,
                {
                  label: "Endpoint",
                  errorCode: "required",
                },
                () => h(ElInput, { modelValue: "" }),
              ),
            );
        },
      }),
      "zh-CN",
    );
    await flushErrorDebounce();
    expect(host.querySelector(".el-form-item__error")).toBeNull();

    submitted.value = true;
    await flushErrorDebounce();
    expect(host.querySelector(".el-form-item__error")?.textContent?.trim()).toBe("此项为必填项。");
  });

  it("translates standard validation error codes across all 8 platform locales and interpolates contract maxLength", async () => {
    const expectedByLocale: Record<string, { required: string; tooLong: string; duplicate: string }> = {
      en: { required: "This field is required.", tooLong: "Must be at most 32 characters.", duplicate: "Already exists." },
      "zh-CN": { required: "此项为必填项。", tooLong: "最多输入 32 个字符。", duplicate: "该值已存在。" },
      "zh-TW": { required: "此項為必填項。", tooLong: "最多輸入 32 個字元。", duplicate: "此值已存在。" },
      ar: { required: "هذا الحقل مطلوب.", tooLong: "يجب ألا يتجاوز 32 حرفًا.", duplicate: "موجود بالفعل." },
      de: { required: "Dieses Feld ist erforderlich.", tooLong: "Darf höchstens 32 Zeichen lang sein.", duplicate: "Ist bereits vorhanden." },
      fr: { required: "Ce champ est obligatoire.", tooLong: "Ne doit pas dépasser 32 caractères.", duplicate: "Existe déjà." },
      it: { required: "Questo campo è obbligatorio.", tooLong: "Deve contenere al massimo 32 caratteri.", duplicate: "Esiste già." },
      ja: { required: "この項目は必須です。", tooLong: "32 文字以内で入力してください。", duplicate: "すでに存在します。" },
    };

    for (const [locale, expected] of Object.entries(expectedByLocale)) {
      const { host } = mountWithI18n(
        defineComponent({
          setup() {
            return () =>
              h(ElForm, { labelPosition: "top" }, () => [
                h(SdkFormItem, { label: "A", errorCode: "required", submitted: true }, () => h(ElInput, { modelValue: "" })),
                h(SdkFormItem, { label: "B", errorCode: "value_too_long", maxLength: 32, submitted: true }, () => h(ElInput, { modelValue: "x".repeat(40) })),
                h(SdkFormItem, { label: "C", error: "already_exists", submitted: true }, () => h(ElInput, { modelValue: "dup" })),
              ]);
          },
        }),
        locale,
      );
      await flushErrorDebounce();
      const errors = [...host.querySelectorAll(".el-form-item__error")].map((el) => el.textContent?.trim());
      expect(errors, `locale=${locale}`).toEqual([expected.required, expected.tooLong, expected.duplicate]);
    }
  });

  it("propagates contract maxLength to nested inputs without clobbering an explicit caller maxlength", async () => {
    const { host } = mountWithI18n(
      defineComponent({
        setup() {
          return () =>
            h(ElForm, { labelPosition: "top" }, () => [
              h(SdkFormItem, { label: "From contract", maxLength: 64 }, () =>
                h("input", { type: "text", "data-test": "auto" }),
              ),
              h(SdkFormItem, { label: "Caller override", maxLength: 64 }, () =>
                h("input", { type: "text", maxlength: "12", "data-test": "override" }),
              ),
            ]);
        },
      }),
    );
    await nextTick();
    expect(host.querySelector('input[data-test="auto"]')?.getAttribute("maxlength")).toBe("64");
    expect(host.querySelector('input[data-test="override"]')?.getAttribute("maxlength")).toBe("12");
  });
});

describe("SdkDialog self-owned close behavior", () => {
  it("renders a built-in close button by default, forwards props/slots, and closes via header close or footer close helper", async () => {
    const open = ref(true);
    let footerClose: (() => void) | undefined;

    mountWithI18n(
      defineComponent({
        setup() {
          return () =>
            h(
              SdkDialog as never,
              {
                modelValue: open.value,
                "onUpdate:modelValue": (next: boolean) => {
                  open.value = next;
                },
                title: "Details",
              },
              {
                default: () => h("p", { "data-test": "body" }, "Dialog content"),
                footer: (slotProps?: { close?: () => void }) => {
                  footerClose = slotProps?.close;
                  return h("span", { "data-test": "footer" }, "Actions only");
                },
              },
            );
        },
      }),
    );
    await nextTick();
    await nextTick();

    const headerCloseBtn = document.body.querySelector<HTMLButtonElement>(".el-dialog__headerbtn");
    expect(headerCloseBtn).not.toBeNull();
    expect(document.body.querySelector('[data-test="body"]')?.textContent).toBe("Dialog content");
    expect(typeof footerClose).toBe("function");

    // Clicking the dialog's own header close button closes the dialog.
    headerCloseBtn!.click();
    await flushDialogClose();
    expect(open.value).toBe(false);

    // Reopen and verify closing via the scoped footer close helper.
    open.value = true;
    await flushDialogClose();
    footerClose?.();
    await flushDialogClose();
    expect(open.value).toBe(false);
  });
});
