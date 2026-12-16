import assert from "node:assert/strict";
import test from "node:test";
import {
  createPlatformErrorBody,
  defaultPlatformErrorCodeForStatus,
  parsePlatformErrorBody,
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
  assert.equal(defaultPlatformErrorCodeForStatus(504), "UPSTREAM_UNAVAILABLE");
});
