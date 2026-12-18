import assert from "node:assert/strict";
import test from "node:test";
import { createPlatformErrorBody as createCoreErrorBody } from "./error-body-core";
import {
  createPlatformErrorBody,
  defaultPlatformErrorCodeForStatus,
  parsePlatformErrorBody,
  platformErrorBodyFromCaught,
  platformErrorBodyFromPayload,
  platformErrorBodyFromText,
  platformErrorBodySchema,
  platformFieldErrorSchema,
} from "./error-body";

test("platformErrorBodySchema validates minimal tier-3, tier-2, and typed fieldErrors bodies", () => {
  const tier3 = createPlatformErrorBody({
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "req-42",
    detail: "502 Bad Gateway: ECONNREFUSED 127.0.0.1:8080",
  });
  assert.deepEqual(tier3, {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "req-42",
    detail: "502 Bad Gateway: ECONNREFUSED 127.0.0.1:8080",
  });
  assert.equal("message" in tier3, false);

  const tier2 = createPlatformErrorBody({
    code: "MANAGEMENT_FORBIDDEN",
    message: "You do not have permission to manage users.",
    params: { scope: "user-management", retries: 0 },
    correlationId: "req-43",
  });
  assert.deepEqual(parsePlatformErrorBody(tier2), tier2);
  assert.equal(platformErrorBodySchema.safeParse({ code: "ERR", extra: true }).success, false);

  const fieldError = platformFieldErrorSchema.parse({
    field: "/values/title",
    code: "value_too_long",
    params: { max: 200 },
  });
  const validation = createPlatformErrorBody({
    code: "FIELD_VALIDATION_FAILED",
    fieldErrors: [fieldError],
  });
  assert.deepEqual(validation, {
    code: "FIELD_VALIDATION_FAILED",
    fieldErrors: [{ field: "/values/title", code: "value_too_long", params: { max: 200 } }],
  });
  assert.equal(platformErrorBodySchema.safeParse({ code: "FIELD_VALIDATION_FAILED", fieldErrors: [] }).success, false);
});

test("the dependency-free parser accepts and copies the same error payloads as the Zod schema", () => {
  const field = { field: "/name", code: "required", message: undefined };
  const valid = { code: "VALIDATION_ERROR", detail: undefined, params: { limit: 0, enabled: false, missing: null }, fieldErrors: [field] };
  const inputs = [
    undefined, null, "ERROR", [], {}, new Date(0), new Map(), new Set(),
    { code: undefined },
    { code: "" },
    { code: 403 },
    { code: "CONFLICT", message: undefined, correlationId: undefined, detail: undefined, params: undefined, fieldErrors: undefined },
    valid,
    { code: " " },
    { code: "CONFLICT", params: {} },
    { code: "CONFLICT", params: JSON.parse('{"__proto__":"ignored","count":2}') },
    { code: "CONFLICT", params: { limit: Infinity } },
    { code: "CONFLICT", params: { limit: NaN } },
    { code: "CONFLICT", params: { "": 1 } },
    { code: "CONFLICT", params: { scope: { id: 1 } } },
    { code: "CONFLICT", params: new Map() },
    { code: "CONFLICT", params: [] },
    { code: "CONFLICT", params: { limit: undefined } },
    { code: "CONFLICT", message: "" },
    { code: "CONFLICT", correlationId: null },
    { code: "CONFLICT", detail: 42 },
    { code: "CONFLICT", fieldErrors: [] },
    { code: "CONFLICT", fieldErrors: Array(1) },
    { code: "CONFLICT", fieldErrors: [null] },
    { code: "CONFLICT", fieldErrors: [{ ...field, field: "" }] },
    { code: "CONFLICT", fieldErrors: [{ ...field, code: "" }] },
    { code: "CONFLICT", fieldErrors: [{ ...field, params: { value: [] } }] },
    { code: "CONFLICT", fieldErrors: [{ ...field, extra: true }] },
    { code: "CONFLICT", extra: true },
  ];
  for (const input of inputs) {
    const schema = platformErrorBodySchema.safeParse(input);
    assert.deepEqual(parsePlatformErrorBody(input), schema.success ? schema.data : null);
  }
  const parsed = parsePlatformErrorBody(valid);
  assert.notStrictEqual(parsed?.params, valid.params);
  assert.notStrictEqual(parsed?.fieldErrors?.[0], field);

  assert.equal(createPlatformErrorBody, createCoreErrorBody);
  assert.throws(() => createPlatformErrorBody({ code: "CONFLICT", params: { "": 1 } }), TypeError);
});

test("createPlatformErrorBody strips blank optional strings, empty params, and empty fieldErrors", () => {
  const body = createPlatformErrorBody({
    code: "INVALID_REQUEST",
    message: "   ",
    params: {},
    correlationId: "",
    detail: "  ",
    fieldErrors: [],
  });
  assert.deepEqual(body, { code: "INVALID_REQUEST" });
});

test("platformErrorBodyFromText keeps gateway HTML and 5xx text out of the reader-facing message", () => {
  const html = "<html><head><title>502 Bad Gateway</title></head><body>nginx</body></html>";
  const gateway = platformErrorBodyFromText(html, {
    status: 502,
    correlationId: "req-502",
    treatAsTechnical: html.startsWith("<"),
  });
  assert.deepEqual(gateway, {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "req-502",
    detail: html,
  });
  assert.equal("message" in gateway, false);

  assert.deepEqual(platformErrorBodyFromText("Bad Gateway", { status: 503 }), {
    code: "UPSTREAM_UNAVAILABLE",
    detail: "Bad Gateway",
  });
  assert.deepEqual(platformErrorBodyFromText("The title is required", { status: 400 }), {
    code: "BAD_REQUEST",
    message: "The title is required",
  });
  assert.equal(defaultPlatformErrorCodeForStatus(504), "GATEWAY_TIMEOUT");
  assert.deepEqual(
    platformErrorBodyFromCaught(
      { status: 504, problem: { code: "UPSTREAM_UNAVAILABLE", correlationId: "req-504", detail: "<html>504</html>" } },
      "SEND_FAILED",
    ),
    { code: "GATEWAY_TIMEOUT", correlationId: "req-504", detail: "<html>504</html>" },
  );
  assert.deepEqual(
    platformErrorBodyFromCaught(Object.assign(new Error("504 Gateway Timeout"), { status: 504 }), "SEND_FAILED"),
    { code: "GATEWAY_TIMEOUT", detail: "504 Gateway Timeout" },
  );
});

test("platformErrorBodyFromPayload applies one rule to canonical and legacy HTTP objects", () => {
  const canonical = platformErrorBodyFromPayload({
    success: false,
    error: {
      code: "UPSTREAM_UNAVAILABLE",
      message: "The assistant service is temporarily unavailable.",
      detail: "502 Bad Gateway",
    },
  }, { status: 502, correlationId: "req-502" });
  assert.deepEqual(canonical, {
    code: "UPSTREAM_UNAVAILABLE",
    message: "The assistant service is temporarily unavailable.",
    correlationId: "req-502",
    detail: "502 Bad Gateway",
  });

  const html = "<html><body>nginx</body></html>";
  const legacyGateway = platformErrorBodyFromPayload({ success: false, error: html }, {
    status: 502,
    correlationId: "req-legacy",
  });
  assert.deepEqual(legacyGateway, {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "req-legacy",
    detail: html,
  });

  assert.deepEqual(platformErrorBodyFromPayload({ success: false, code: 403, message: "Forbidden" }, { status: 403 }), {
    code: "FORBIDDEN",
    detail: "Forbidden",
  });
  assert.deepEqual(platformErrorBodyFromPayload({ success: false, code: 40301, message: "Missing scope" }, { status: 403 }), {
    code: "HTTP_40301",
    message: "Missing scope",
  });
});

test("platformErrorBodyFromCaught classifies browser network failures as technical detail", () => {
  assert.deepEqual(platformErrorBodyFromCaught(new TypeError("Failed to fetch"), "SEND_FAILED"), {
    code: "NETWORK_UNREACHABLE",
    detail: "Failed to fetch",
  });
  const abort = new Error("The operation was aborted");
  abort.name = "AbortError";
  assert.deepEqual(platformErrorBodyFromCaught(abort, "SEND_FAILED"), {
    code: "NETWORK_UNREACHABLE",
    detail: "The operation was aborted",
  });
  assert.deepEqual(platformErrorBodyFromCaught({ name: "AbortError", message: "The operation was aborted" }, "SEND_FAILED"), {
    code: "NETWORK_UNREACHABLE",
    detail: "The operation was aborted",
  });
});

test("browser network wording is technical detail even when it crosses a boundary as text", () => {
  assert.deepEqual(platformErrorBodyFromPayload({ success: false, error: "Failed to fetch" }, { status: 502 }), {
    code: "UPSTREAM_UNAVAILABLE",
    detail: "Failed to fetch",
  });
  assert.deepEqual(platformErrorBodyFromPayload({ success: false, error: "NetworkError when attempting to fetch resource." }, { status: 502 }), {
    code: "UPSTREAM_UNAVAILABLE",
    detail: "NetworkError when attempting to fetch resource.",
  });
  assert.deepEqual(platformErrorBodyFromPayload({ success: false, error: "AbortError: The operation was aborted" }, { status: 502 }), {
    code: "UPSTREAM_UNAVAILABLE",
    detail: "AbortError: The operation was aborted",
  });
  assert.deepEqual(platformErrorBodyFromPayload({ error: { message: "Home preferences store is unavailable" } }, { status: 500 }), {
    code: "INTERNAL_ERROR",
    detail: "Home preferences store is unavailable",
  });
  assert.deepEqual(platformErrorBodyFromPayload({ status: "error", error: { code: "PANEL_READ_FAILED", message: "Form load failed" } }, { status: 500 }), {
    code: "PANEL_READ_FAILED",
    detail: "Form load failed",
  });
  assert.deepEqual(platformErrorBodyFromPayload({ error: { message: "<html><body>nginx</body></html>" } }, { status: 500 }), {
    code: "INTERNAL_ERROR",
    detail: "<html><body>nginx</body></html>",
  });
  assert.deepEqual(platformErrorBodyFromPayload({
    error: {
      code: "VALIDATION_ERROR",
      message: "Request validation failed",
      correlationId: "nested-req",
      fieldErrors: [{ field: "name", code: "required" }],
      ownerSpecific: true,
    },
  }, { status: 400 }), {
    code: "VALIDATION_ERROR",
    message: "Request validation failed",
    correlationId: "nested-req",
    fieldErrors: [{ field: "name", code: "required" }],
  });
});

test("legacy 503 envelope diagnostics collapse into detail while explicit unified copy survives", () => {
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { message: "upstream connect error or disconnect/reset before headers" },
  }, { status: 503 }), {
    code: "UPSTREAM_UNAVAILABLE",
    detail: "upstream connect error or disconnect/reset before headers",
  });

  // Even through the explicit unified shape, known upstream proxy diagnostics never become reader copy.
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "UPSTREAM_UNAVAILABLE", message: "upstream connect error or disconnect/reset before headers" },
    correlationId: "corr-envoy",
  }, { status: 503 }), {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "corr-envoy",
    detail: "upstream connect error or disconnect/reset before headers",
  });

  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "UPSTREAM_UNAVAILABLE", message: "The assistant service is temporarily unavailable." },
    correlationId: "corr-nested",
  }, { status: 503 }), {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "corr-nested",
    detail: "The assistant service is temporarily unavailable.",
  });

  // The nested legacy envelope shape-matches the unified contract with nothing but code+message: the real
  // send path's 503 must never become the headline. A proxy status line is technical even inside a unified body.
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "DEPENDENCY_UNAVAILABLE", message: "Agent runtime is unavailable" },
    correlationId: "corr-runtime",
  }, { status: 503 }), {
    code: "DEPENDENCY_UNAVAILABLE",
    correlationId: "corr-runtime",
    detail: "Agent runtime is unavailable",
  });
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "UPSTREAM_UNAVAILABLE", message: "502 Bad Gateway", correlationId: "nested-corr" },
  }, { status: 502 }), {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "nested-corr",
    detail: "502 Bad Gateway",
  });

  // Readable copy in a 4xx envelope still survives, even when it mentions the words a proxy diagnostic uses.
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "CONFLICT", message: "Contact support if the message says no healthy upstream." },
  }, { status: 409 }), {
    code: "CONFLICT",
    message: "Contact support if the message says no healthy upstream.",
  });
});

test("the formal envelope's unified body keeps owner copy even without optional fields, while diagnostics in prose stay readable", () => {
  // The formal Workbench envelope declares what it carries: a missing detail or correlation id never turns
  // legitimate owner copy back into legacy payload text.
  assert.deepEqual(platformErrorBodyFromPayload({
    success: false,
    error: { code: "UPSTREAM_UNAVAILABLE", message: "The assistant service is busy. Try again later." },
  }, { status: 502, correlationId: "req-env" }), {
    code: "UPSTREAM_UNAVAILABLE",
    message: "The assistant service is busy. Try again later.",
    correlationId: "req-env",
  });

  // Exception names and connection codes only read as diagnostics when they lead the text or pair with a syscall.
  assert.deepEqual(platformErrorBodyFromPayload({
    success: false,
    error: { code: "CONFLICT", message: "Save failed. If you see ECONNRESET in the logs, contact support." },
  }, { status: 409 }), {
    code: "CONFLICT",
    message: "Save failed. If you see ECONNRESET in the logs, contact support.",
  });
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "DEPENDENCY_UNAVAILABLE", message: "read ECONNRESET" }, correlationId: "corr-reset",
  }, { status: 503 }), {
    code: "DEPENDENCY_UNAVAILABLE",
    correlationId: "corr-reset",
    detail: "read ECONNRESET",
  });
  assert.deepEqual(platformErrorBodyFromPayload({
    success: false,
    error: { code: "CONFLICT", message: "Edits conflict. A TypeError in the log means the import broke." },
  }, { status: 409 }), {
    code: "CONFLICT",
    message: "Edits conflict. A TypeError in the log means the import broke.",
  });
});

test("a correlation id inside the error body wins over the transport header fallback", () => {
  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "UPSTREAM_UNAVAILABLE", message: "Service unavailable" },
    correlationId: "body-corr",
  }, { status: 503, correlationId: "header-corr" }), {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "body-corr",
    detail: "Service unavailable",
  });

  assert.deepEqual(platformErrorBodyFromPayload({
    error: { code: "UPSTREAM_UNAVAILABLE", message: "Service unavailable" },
  }, { status: 503, correlationId: "header-corr" }), {
    code: "UPSTREAM_UNAVAILABLE",
    correlationId: "header-corr",
    detail: "Service unavailable",
  });
});

test("platformErrorBodyFromCaught always demotes HTTP 504 messages to GATEWAY_TIMEOUT detail while preserving fallbackCode for other 5xx", () => {
  assert.deepEqual(platformErrorBodyFromCaught({
    status: 504,
    problem: {
      code: "UPSTREAM_UNAVAILABLE",
      message: "The message was not sent. Try sending it again.",
      correlationId: "req-504-msg",
    },
  }, "SEND_FAILED"), {
    code: "GATEWAY_TIMEOUT",
    detail: "The message was not sent. Try sending it again.",
    correlationId: "req-504-msg",
  });

  assert.deepEqual(platformErrorBodyFromCaught({
    status: 504,
    problem: {
      code: "ACTION_OUTCOME_UNKNOWN",
      message: "The message was not sent. Try sending it again.",
      detail: "upstream timed out at proxy",
      correlationId: "req-504-unknown",
    },
  }, "SEND_FAILED"), {
    code: "GATEWAY_TIMEOUT",
    detail: "The message was not sent. Try sending it again.\nupstream timed out at proxy",
    correlationId: "req-504-unknown",
  });

  assert.deepEqual(platformErrorBodyFromCaught(Object.assign(new Error("upstream reset"), { status: 503 }), "ENTRY_RESOLUTION_FAILED"), {
    code: "ENTRY_RESOLUTION_FAILED",
    detail: "upstream reset",
  });
});
