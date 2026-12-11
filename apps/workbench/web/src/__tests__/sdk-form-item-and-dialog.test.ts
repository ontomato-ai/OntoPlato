import { afterEach, describe, expect, it } from "vitest";
import { createApp, defineComponent, h, nextTick, ref } from "vue";
import { ElForm } from "element-plus/es/components/form/index";
import { ElInput } from "element-plus/es/components/input/index";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { SdkFormItem } from "../../../../../packages/apps-sdk/src/ui/SdkFormItem";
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
  it("hides validation errors while untouched and unsubmitted, then reveals on blur/input", async () => {
    const model = ref("");
    const { host } = mountWithI18n(
      defineComponent({
        setup() {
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

    await flushErrorDebounce();
    expect(host.querySelector(".el-form-item__error")).toBeNull();
    expect(host.querySelector(".sdk-form-item")).not.toBeNull();

    const input = host.querySelector("input")!;
    input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    await flushErrorDebounce();
    expect(host.querySelector(".el-form-item__error")?.textContent?.trim()).toBe("This field is required.");
  });

  it("reveals validation error when submitted becomes true even without touching the field", async () => {
    const submitted = ref(false);
    const { host } = mountWithI18n(
      defineComponent({
        setup() {
          return () =>
            h(ElForm, { labelPosition: "top" }, () =>
              h(
                SdkFormItem,
                {
                  label: "Endpoint",
                  error: "此项为必填项。",
                  submitted: submitted.value,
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
});

describe("SdkDialog close behavior", () => {
  it("renders Element Plus header close button by default and closes on click", async () => {
    const open = ref(true);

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

    headerCloseBtn!.click();
    await flushDialogClose();
    expect(open.value).toBe(false);
  });
});
