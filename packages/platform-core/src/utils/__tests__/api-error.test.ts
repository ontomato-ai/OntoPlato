import { afterEach, describe, expect, it, vi } from "vitest";
import { nodeApiPost, nodeApiPostFormData } from "../api";

describe("web API errors", () => {
  it("reads structured assistant errors without coercing the error object", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(400, {
      error: { code: "INVALID_ACTION_PARAMETERS", message: "Invalid parameter: person_id" }, correlationId: "test",
    })));
    await expect(nodeApiPost("/assistant/action", {})).rejects.toMatchObject({
      message: "Invalid parameter: person_id", code: "INVALID_ACTION_PARAMETERS",
    });
  });

  it("uses readable fallback text when an error contains only structured data", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(400, { error: { details: {} } })));
    await expect(nodeApiPost("/assistant/action", {})).rejects.not.toThrow("[object Object]");
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("preserves the backend code and params on unified error body", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(409, {
          success: false,
          error: {
            code: "SKILL_EXISTS",
            message: "Skill growth-rate-calc already exists. Overwrite it?",
            params: { skillId: "growth-rate-calc" },
          },
        })
      )
    );

    const request = nodeApiPostFormData("/skills/import", new FormData());
    await expect(request).rejects.toMatchObject({
      code: "SKILL_EXISTS",
      problem: { code: "SKILL_EXISTS", params: { skillId: "growth-rate-calc" } },
    });
  });

  it("includes field-level validation details in the frontend error message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(400, {
          success: false,
          error: {
            code: "VALIDATION_ERROR",
            message: "Request validation failed",
            fieldErrors: [
              { field: "type", code: "invalid_option", message: "Visualization skills must use the executable type" },
            ],
          },
        })
      )
    );

    // The field-level detail is the only way to tell which field the server rejected.
    await expect(nodeApiPost("/skills", {})).rejects.toThrow(
      "type: Visualization skills must use the executable type"
    );
  });
});

function jsonResponse(status: number, body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
