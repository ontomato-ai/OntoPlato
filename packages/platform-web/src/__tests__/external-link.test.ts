import { expect, it, vi } from "vitest";
import { ElMessage, ElMessageBox } from "element-plus";
import { clearExternalLinkTab, copyExternalLink, externalLinkOf, externalLinkTab, rememberExternalLinkTab } from "../external-link";

/*
 * An entry's external link is its own address with the flag (big main's ruling, 2026-11-21): the state the reader is at
 * and anything else the address carries stay as they are, so the link opens the same page in the same state.
 */
it("keeps the entry's address and state, and adds the flag", () => {
  const at = { origin: "https://ontomato.example", pathname: "/app/" };
  const link = externalLinkOf("/applications/app-school/orders?frame.term=A&selected=c1", at);
  const url = new URL(link);
  expect(url.origin + url.pathname).toBe("https://ontomato.example/app/");
  const [path, search] = url.hash.slice(1).split("?");
  expect(path).toBe("/applications/app-school/orders");
  const query = new URLSearchParams(search);
  expect(query.get("standalone")).toBe("1");
  expect(query.get("selected")).toBe("c1");
  expect(query.get("frame.term")).toBe("A");
  expect(externalLinkOf("/applications/app-school/orders", at)).toBe("https://ontomato.example/app/#/applications/app-school/orders?standalone=1");
});

/*
 * A deployment served over plain HTTP has no clipboard API (128, 2026-11-22: copying did nothing and threw): the link is
 * copied through a selected field instead, and where nothing copies it is shown for the reader to copy by hand.
 */
it("copies without the clipboard API, and shows the link when nothing copies it", async () => {
  const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
  const copied: string[] = [];
  const execCommand = vi.fn((command: string) => {
    copied.push(`${command}:${document.querySelector("textarea")?.value ?? ""}`);
    return true;
  });
  Object.defineProperty(document, "execCommand", { value: execCommand, configurable: true });
  try {
    const success = vi.spyOn(ElMessage, "success").mockImplementation(() => undefined as never);
    await copyExternalLink("/a", { copied: "Copied", title: "Copy external link", failed: "Copy failed. Select and copy it manually." });
    expect(copied).toEqual([`copy:${window.location.origin}${window.location.pathname}#/a?standalone=1`]);
    expect(success).toHaveBeenCalledWith("Copied");
    // The field is gone once it has served.
    expect(document.querySelector("textarea")).toBeNull();

    execCommand.mockReturnValue(false);
    success.mockClear();
    const alert = vi.spyOn(ElMessageBox, "alert").mockResolvedValue("confirm" as never);
    await copyExternalLink("/applications/app-school/orders", { copied: "Copied", title: "Copy external link", failed: "Copy failed. Select and copy it manually." });
    expect(alert).toHaveBeenCalledWith(expect.stringMatching(/^Copy failed\. Select and copy it manually\.\n[\s\S]*#\/applications\/app-school\/orders\?standalone=1$/), "Copy external link");
    expect(success).not.toHaveBeenCalled();
  } finally {
    if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
    else delete (navigator as { clipboard?: unknown }).clipboard;
    delete (document as { execCommand?: unknown }).execCommand;
    vi.restoreAllMocks();
  }
});

it("remembers and clears external link tab state in sessionStorage", () => {
  sessionStorage.clear();
  expect(externalLinkTab()).toBe(false);
  rememberExternalLinkTab();
  expect(externalLinkTab()).toBe(true);
  clearExternalLinkTab();
  expect(externalLinkTab()).toBe(false);
});
