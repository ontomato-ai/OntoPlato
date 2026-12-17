import { afterEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";
import { confirmDanger } from "../confirm-danger";

afterEach(() => {
  document.body.innerHTML = "";
  document.body.className = "";
  document.body.style.width = "";
});

describe("confirmDanger cancellation", () => {
  it("cancel settles as cancellation through a detached inert host", async () => {
    const host = document.createElement("section");
    document.body.append(host);
    const confirmation = confirmDanger("Discard the draft?", "Replace draft", { appendTo: host });
    await nextTick();
    await nextTick();

    const cancelButton = host.querySelector<HTMLButtonElement>(".ontomato-danger-confirm-cancel");
    expect(cancelButton).toBeTruthy();
    host.inert = true;
    host.remove();

    confirmation.cancel();

    await expect(confirmation).resolves.toBe(false);
    expect(host.inert).toBe(true);
  });

  it("cancel works before the next render tick", async () => {
    const confirmation = confirmDanger("Discard the draft?", "Replace draft");

    confirmation.cancel();

    await expect(confirmation).resolves.toBe(false);
  });
});
