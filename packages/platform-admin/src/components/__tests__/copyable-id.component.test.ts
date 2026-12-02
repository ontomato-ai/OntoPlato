import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import CopyableId from "../CopyableId.vue";
import { platformAdminGlobal, platformAdminI18n } from "../../__tests__/harness";

// http://IP:端口 访问的现场没有 navigator.clipboard，复制退回到选中临时 textarea + execCommand。
vi.mock("element-plus", async (original) => ({
  ...(await original<object>()),
  ElMessage: { success: vi.fn(), warning: vi.fn() },
}));

const i18n = platformAdminI18n();
const t = i18n.global.t;

const wrappers: ReturnType<typeof mount>[] = [];
afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  vi.restoreAllMocks();
  vi.clearAllMocks();
  Reflect.deleteProperty(document, "execCommand");
});

function stubExecCommand(execCommand: () => boolean) {
  Object.defineProperty(document, "execCommand", { value: execCommand, configurable: true });
  return vi.mocked(execCommand);
}

async function clickCopy() {
  const wrapper = mount(CopyableId, { props: { value: "role-1001" }, global: platformAdminGlobal({}, { i18n }) });
  wrappers.push(wrapper);
  await wrapper.find(`button[aria-label="${t("common.copy")}"]`).trigger("click");
  await flushPromises();
}

describe("CopyableId 复制后备", () => {
  it("没有 clipboard 时用 execCommand 复制并提示已复制", async () => {
    vi.spyOn(navigator, "clipboard", "get").mockReturnValue(undefined as unknown as Clipboard);
    let copiedText = "";
    const execCommand = stubExecCommand(
      vi.fn(() => {
        copiedText = document.querySelector("textarea")!.value;
        return true;
      })
    );

    await clickCopy();
    expect(execCommand).toHaveBeenCalledWith("copy");
    expect(copiedText).toBe("role-1001");
    expect(document.querySelector("textarea")).toBeNull();
    expect(ElMessage.success).toHaveBeenCalled();
  });

  it("clipboard 与 execCommand 都失败时提示手动复制", async () => {
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    stubExecCommand(vi.fn(() => false));

    await clickCopy();
    expect(ElMessage.warning).toHaveBeenCalled();
    expect(ElMessage.success).not.toHaveBeenCalled();
  });
});
