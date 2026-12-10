import { describe, expect, it } from "vitest";
import { ZodError } from "zod";
import { BackendResponseError } from "../../../utils/backend-client";
import { ownerCodeRead } from "../data-query-operations";

function read(response: Response) {
  return ownerCodeRead({ request: async () => response }, "/owner/read", {});
}

describe("ownerCodeRead", () => {
  it("preserves the forbidden status when the HTTP body is empty", async () => {
    const result = read(new Response(null, { status: 403 }));
    await expect(result).rejects.toBeInstanceOf(BackendResponseError);
    await expect(result).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
  });

  it("preserves the owner's code and message on a structured 403", async () => {
    const error = { code: "READ_DENIED", message: "The owner denied the read" };
    const result = read(Response.json({ error }, { status: 403 }));
    await expect(result).rejects.toBeInstanceOf(BackendResponseError);
    await expect(result).rejects.toMatchObject({ status: 403, ...error });
  });

  it.each([
    { status: 422, code: "INVALID_FIELD", message: "Choose another field" },
    { status: 502, code: "OWNER_UNAVAILABLE", message: "The owner failed to read the record" },
  ])("preserves the owner's code and message on a structured $status", async ({ status, ...error }) => {
    await expect(read(Response.json({ error }, { status }))).rejects.toMatchObject({ status, ...error });
  });

  it("rejects an invalid 422 error shape", async () => {
    const response = Response.json({ error: { code: "INVALID_FIELD" } }, { status: 422 });
    await expect(read(response)).rejects.toBeInstanceOf(ZodError);
  });

  it("rejects a non-JSON 5xx error body", async () => {
    await expect(read(new Response("Bad gateway", { status: 502 }))).rejects.toBeInstanceOf(SyntaxError);
  });

  it("returns data from a successful envelope and rejects a false envelope on HTTP success", async () => {
    await expect(read(Response.json({ success: true, data: null }))).resolves.toBeNull();
    await expect(read(Response.json({ success: false, data: null }))).rejects.toBeInstanceOf(ZodError);
  });
});
