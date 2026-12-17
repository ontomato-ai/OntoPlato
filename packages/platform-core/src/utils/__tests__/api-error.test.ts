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

  it("turns a gateway HTML error page into a structured tier-3 error without exposing the HTML as the message", async () => {
    const html = "<html><head><title>502 Bad Gateway</title></head><body><center>nginx</center></body></html>";
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(html, {
      status: 502,
      headers: { "Content-Type": "text/html", "X-Request-ID": "req-502" },
    })));

    const error = await nodeApiPost("/panel-operations/intents", {}).catch((reason) => reason);
    expect(error).toBeInstanceOf(Error);
    expect(error.message).not.toContain("<html>");
    expect(error.message).not.toContain("nginx");
    expect(error.problem).toEqual({
      code: "UPSTREAM_UNAVAILABLE",
      correlationId: "req-502",
      detail: html,
    });
  });

  it("keeps readable non-JSON client-error text as the message while demoting gateway status text", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response("The title is required", { status: 400, headers: { "Content-Type": "text/plain" } }))
      .mockResolvedValueOnce(new Response("Bad Gateway", { status: 502, headers: { "Content-Type": "text/plain" } })));

    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      message: "The title is required",
      problem: { code: "BAD_REQUEST", message: "The title is required" },
    });
    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      problem: { code: "UPSTREAM_UNAVAILABLE", detail: "Bad Gateway" },
    });
  });

  it("preserves an explicit owner message in a canonical 502 body and fills correlation from response headers", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
      success: false,
      error: { code: "UPSTREAM_UNAVAILABLE", message: "The assistant service is temporarily unavailable.", detail: "502 Bad Gateway" },
    }), {
      status: 502,
      headers: { "Content-Type": "application/json", "X-Request-ID": "req-json-502" },
    })));

    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      message: "The assistant service is temporarily unavailable.",
      problem: {
        code: "UPSTREAM_UNAVAILABLE",
        message: "The assistant service is temporarily unavailable.",
        correlationId: "req-json-502",
        detail: "502 Bad Gateway",
      },
    });
  });

  it("demotes legacy JSON gateway text while keeping readable legacy client messages", async () => {
    const html = "<html><body>nginx</body></html>";
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(502, { success: false, error: html }))
      .mockResolvedValueOnce(jsonResponse(403, { success: false, code: 40301, message: "Missing scope" })));

    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      problem: { code: "UPSTREAM_UNAVAILABLE", detail: html },
    });
    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      problem: { code: "HTTP_40301", message: "Missing scope" },
    });
  });

  it("collapses a legacy error-object message into detail on a 500 response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(500, {
      error: { message: "Home preferences store is unavailable" },
    })));

    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      message: "Request failed. Please try again.",
      problem: { code: "INTERNAL_ERROR", detail: "Home preferences store is unavailable" },
    });
  });

  it("collapses upstream proxy diagnostics even inside a unified-shaped 503 body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(503, {
      error: { code: "UPSTREAM_UNAVAILABLE", message: "upstream connect error or disconnect/reset before headers" },
      correlationId: "corr-body-wins",
    })));

    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      problem: {
        code: "UPSTREAM_UNAVAILABLE",
        correlationId: "corr-body-wins",
        detail: "upstream connect error or disconnect/reset before headers",
      },
    });
  });

  it("keeps malformed JSON and empty gateway bodies out of the reader-facing message", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response("{not json", { status: 400, headers: { "Content-Type": "application/json" } }))
      .mockResolvedValueOnce(new Response("", { status: 502, headers: { "Content-Type": "text/html" } })));

    await expect(nodeApiPost("/x", {})).rejects.toMatchObject({
      problem: { code: "BAD_REQUEST", detail: "{not json" },
    });
    const empty = await nodeApiPost("/x", {}).catch((reason) => reason);
    expect(empty.problem).toEqual({ code: "UPSTREAM_UNAVAILABLE", detail: "HTTP 502" });
    expect(empty.message).not.toContain("HTTP 502");
  });

  it("classifies HTTP 504 HTML and JSON timeout responses as GATEWAY_TIMEOUT with diagnostic details", async () => {
    const html = "<html><head><title>504 Gateway Time-out</title></head><body>nginx</body></html>";
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(html, {
        status: 504,
        headers: { "Content-Type": "text/html", "X-Request-ID": "req-504-html" },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: "UPSTREAM_UNAVAILABLE", message: "504 Gateway Timeout" },
      }), {
        status: 504,
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-504-json" },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        success: false,
        error: { code: "UPSTREAM_UNAVAILABLE", message: "The message was not sent. Try sending it again." },
      }), {
        status: 504,
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-504-envelope" },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        success: false,
        error: {
          code: "ACTION_OUTCOME_UNKNOWN",
          message: "The message was not sent. Try sending it again.",
          detail: "upstream gateway timeout",
        },
      }), {
        status: 504,
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-504-unknown" },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        success: false,
        error: {
          code: "ACTION_OUTCOME_UNKNOWN",
          message: "504 Gateway Timeout",
          detail: "upstream timed out at proxy",
        },
      }), {
        status: 504,
        headers: { "Content-Type": "application/json", "X-Request-ID": "req-504-tech" },
      })));

    await expect(nodeApiPost("/assistant/sessions/s1/runs", {})).rejects.toMatchObject({
      status: 504,
      problem: { code: "GATEWAY_TIMEOUT", correlationId: "req-504-html", detail: html },
    });
    await expect(nodeApiPost("/assistant/sessions/s1/runs", {})).rejects.toMatchObject({
      status: 504,
      problem: { code: "GATEWAY_TIMEOUT", correlationId: "req-504-json", detail: "504 Gateway Timeout" },
    });
    const envelopeError = await nodeApiPost("/assistant/sessions/s1/runs", {}).catch((reason) => reason);
    expect(envelopeError.status).toBe(504);
    expect(envelopeError.problem).toEqual({
      code: "GATEWAY_TIMEOUT",
      correlationId: "req-504-envelope",
      detail: "The message was not sent. Try sending it again.",
    });
    const unknownCodeError = await nodeApiPost("/assistant/sessions/s1/runs", {}).catch((reason) => reason);
    expect(unknownCodeError.status).toBe(504);
    expect(unknownCodeError.problem).toEqual({
      code: "GATEWAY_TIMEOUT",
      correlationId: "req-504-unknown",
      detail: "The message was not sent. Try sending it again.\nupstream gateway timeout",
    });
    const techMessageError = await nodeApiPost("/assistant/sessions/s1/runs", {}).catch((reason) => reason);
    expect(techMessageError.status).toBe(504);
    expect(techMessageError.problem).toEqual({
      code: "GATEWAY_TIMEOUT",
      correlationId: "req-504-tech",
      detail: "504 Gateway Timeout\nupstream timed out at proxy",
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
