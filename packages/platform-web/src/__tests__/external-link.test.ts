import { expect, it } from "vitest";
import { clearExternalLinkTab, externalLinkOf, externalLinkTab, rememberExternalLinkTab } from "../external-link";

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

it("remembers and clears external link tab state in sessionStorage", () => {
  sessionStorage.clear();
  expect(externalLinkTab()).toBe(false);
  rememberExternalLinkTab();
  expect(externalLinkTab()).toBe(true);
  clearExternalLinkTab();
  expect(externalLinkTab()).toBe(false);
});
