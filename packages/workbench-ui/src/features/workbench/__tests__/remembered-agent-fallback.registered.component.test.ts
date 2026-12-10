import { randomUUID } from "node:crypto";
import { expect, it, vi } from "vitest";
import { mountRegisteredConsumer, sales } from "./registered-consumer";

it("opens the default assistant and updates the remembered agent when the remembered one is unavailable", async () => {
  localStorage.setItem("ontomato.workbench.agent", randomUUID());
  const member = await mountRegisteredConsumer();
  await vi.waitFor(() => expect(member.selectedAgent()).toBe(sales.id));
  await vi.waitFor(() => expect(member.input().element.disabled).toBe(false));
  expect(member.publicState()?.status).toBe("ready");
  expect(localStorage.getItem("ontomato.workbench.agent")).toBe(sales.id);
});
