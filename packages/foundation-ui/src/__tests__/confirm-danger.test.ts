import { afterEach, expect, it, vi } from "vitest";
import { ElMessageBox } from "element-plus";
import { confirmDanger } from "../overlay/confirm-danger";

afterEach(() => {
  ElMessageBox.close();
  document.body.innerHTML = "";
});

it("renders a danger confirmation without the primary class that overrides its hover color", async () => {
  const result = confirmDanger("Delete this space?", "Delete knowledge space", {
    confirmButtonText: "Delete space",
    cancelButtonText: "Cancel",
    confirmButtonClass: "space-confirm",
  });
  const confirm = await vi.waitFor(() => {
    const button = document.querySelector<HTMLButtonElement>(".el-message-box__btns .space-confirm");
    expect(button).not.toBeNull();
    return button!;
  });
  expect(confirm.classList.contains("el-button--danger")).toBe(true);
  expect(confirm.classList.contains("el-button--primary")).toBe(false);
  await vi.waitFor(() => expect(document.activeElement?.textContent).toBe("Cancel"));
  confirm.click();
  expect(await result).toBe(true);
});
