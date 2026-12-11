import assert from "node:assert/strict";
import test from "node:test";
import {
  createPlatformErrorBody,
  isLikelyTechnicalErrorText,
  parsePlatformErrorBody,
  platformErrorBodySchema,
} from "./error-body";

test("platformErrorBodySchema validates minimal tier-3 and full tier-2 error bodies", () => {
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
});

test("createPlatformErrorBody strips blank optional strings and empty params", () => {
  const body = createPlatformErrorBody({
    code: "INVALID_REQUEST",
    message: "   ",
    params: {},
    correlationId: "",
    detail: "  ",
  });
  assert.deepEqual(body, { code: "INVALID_REQUEST" });
});

test("isLikelyTechnicalErrorText flags JSON, stack traces, status prefixes, and low-level exceptions", () => {
  assert.equal(isLikelyTechnicalErrorText('{"error":"upstream failed"}'), true);
  assert.equal(isLikelyTechnicalErrorText("HTTP 502: Bad Gateway"), true);
  assert.equal(isLikelyTechnicalErrorText("500: internal error"), true);
  assert.equal(isLikelyTechnicalErrorText("Error: ECONNREFUSED 10.0.0.1:8080\n    at fetch (index.js:12:4)"), true);
  assert.equal(isLikelyTechnicalErrorText("java.lang.NullPointerException: missing tenant"), true);
  assert.equal(isLikelyTechnicalErrorText("当前账号无权操作该角色。"), false);
  assert.equal(isLikelyTechnicalErrorText("You do not have permission to delete this policy."), false);
});
