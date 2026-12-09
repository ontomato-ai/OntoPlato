import { afterEach, expect, it, vi } from "vitest";
import { copyText } from "../clipboard";

/*
 * Plain-HTTP deployments have no clipboard API: the copy falls back to a selected temporary field, and the caller is
 * told whether anything truly copied so it never reports a copy that did not happen.
 */
afterEach(() => {
  vi.restoreAllMocks();
  Reflect.deleteProperty(document, "execCommand");
});

function stubExecCommand(execCommand: (command: string) => boolean) {
  Object.defineProperty(document, "execCommand", { value: vi.fn(execCommand), configurable: true });
  return document.execCommand as unknown as ReturnType<typeof vi.fn>;
}

it("copies through the clipboard API where the page may use it", async () => {
  const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  expect(await copyText("shared-text")).toBe(true);
  expect(writeText).toHaveBeenCalledWith("shared-text");
  expect(document.querySelector("textarea")).toBeNull();
});

it("copies through a selected temporary field when the clipboard API is absent or refused", async () => {
  vi.spyOn(navigator, "clipboard", "get").mockReturnValue(undefined as unknown as Clipboard);
  let copiedText = "";
  const execCommand = stubExecCommand(() => {
    copiedText = document.querySelector("textarea")!.value;
    return true;
  });
  expect(await copyText("fallback-text")).toBe(true);
  expect(execCommand).toHaveBeenCalledWith("copy");
  expect(copiedText).toBe("fallback-text");
  // The field is gone once it has served.
  expect(document.querySelector("textarea")).toBeNull();
});

it("reports failure when the clipboard API refuses and the field copy fails", async () => {
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
  stubExecCommand(() => false);
  expect(await copyText("uncopyable")).toBe(false);
  expect(document.querySelector("textarea")).toBeNull();
});
