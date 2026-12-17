import { withServiceLogContext } from "@ontomato/service-logging";
import { DatabaseError as PgDatabaseError } from "pg";
import { describe, expect, it } from "vitest";
import { z } from "zod";
import { HttpError } from "../errors";
import {
  isPgDatabaseError,
  normalizeErrorBody,
  normalizeUpstreamErrorResponse,
} from "../error-normalizer";

describe("normalizeErrorBody", () => {
  it("converts Java DataEngine Result failures into the unified error body", () => {
    const body = normalizeErrorBody(
      { success: false, code: "MANAGEMENT_FORBIDDEN", message: "当前账号无权操作该角色。" },
      { status: 403, source: "java", correlationId: "corr-java-1" },
    );
    expect(body).toEqual({
      code: "MANAGEMENT_FORBIDDEN",
      message: "当前账号无权操作该角色。",
      correlationId: "corr-java-1",
    });
  });

  it("demotes 5xx Java stack traces and raw exceptions to detail and omits message for tier-3 fallback", () => {
    const body = normalizeErrorBody(
      { status: 500, error: "Internal Server Error", message: "java.lang.NullPointerException: missing domain" },
      { status: 500, source: "java", correlationId: "corr-500" },
    );
    expect(body).toEqual({
      code: "INTERNAL_ERROR",
      correlationId: "corr-500",
      detail: "java.lang.NullPointerException: missing domain",
    });
    expect(body.message).toBeUndefined();
  });

  it("normalizes Praxis upstream error payloads and preserves correlationId from log context", async () => {
    const response = new Response(
      JSON.stringify({ code: "RUN_NOT_FOUND", message: "Workflow run does not exist", detail: "run id r-404 missing" }),
      { status: 404, headers: { "content-type": "application/json" } },
    );
    const body = await withServiceLogContext({ correlationId: "ctx-praxis-1" }, () =>
      normalizeUpstreamErrorResponse(response, { source: "praxis" }),
    );
    expect(body).toEqual({
      code: "RUN_NOT_FOUND",
      message: "Workflow run does not exist",
      correlationId: "ctx-praxis-1",
      detail: "run id r-404 missing",
    });
  });

  it("maps Praxis 502 raw HTML/JSON responses to PRAXIS_UNAVAILABLE without leaking raw body as message", async () => {
    const response = new Response('{"error":"ECONNREFUSED 127.0.0.1:18600"}', {
      status: 502,
      headers: { "content-type": "application/json" },
    });
    const body = await normalizeUpstreamErrorResponse(response, {
      source: "praxis",
      correlationId: "corr-praxis-502",
    });
    expect(body).toEqual({
      code: "PRAXIS_UNAVAILABLE",
      correlationId: "corr-praxis-502",
      detail: "ECONNREFUSED 127.0.0.1:18600",
    });
    expect(body.message).toBeUndefined();
  });

  it("normalizes ZodError into typed fieldErrors and preserves HttpError params", () => {
    const parsed = z.object({ name: z.string().min(1) }).safeParse({ name: "" });
    expect(parsed.success).toBe(false);
    if (!parsed.success) {
      const zodBody = normalizeErrorBody(parsed.error, { correlationId: "corr-zod" });
      expect(zodBody.code).toBe("VALIDATION_ERROR");
      expect(zodBody.message).toBeUndefined();
      expect(zodBody.correlationId).toBe("corr-zod");
      expect(zodBody.fieldErrors).toEqual([
        { field: "name", code: "too_small", message: expect.any(String) },
      ]);
    }

    const httpBody = normalizeErrorBody(
      new HttpError(409, "A policy with this name already exists.", "POLICY_NAME_CONFLICT", undefined, {
        params: { scope: "DATA" },
      }),
      { correlationId: "corr-http" },
    );
    expect(httpBody).toEqual({
      code: "POLICY_NAME_CONFLICT",
      message: "A policy with this name already exists.",
      params: { scope: "DATA" },
      correlationId: "corr-http",
    });
  });

  it("preserves Java PlatformErrorBody management refusals and maps legacy numeric status codes", () => {
    const direct = normalizeErrorBody(
      { code: "MANAGEMENT_FORBIDDEN", message: "你没有执行此管理操作的权限。", correlationId: "corr-java-403" },
      { status: 403, source: "java" },
    );
    expect(direct).toEqual({
      code: "MANAGEMENT_FORBIDDEN",
      message: "你没有执行此管理操作的权限。",
      correlationId: "corr-java-403",
    });

    const numeric = normalizeErrorBody(
      { success: false, code: 403, message: "Operation permission is required" },
      { status: 403, source: "java", correlationId: "corr-legacy-403" },
    );
    expect(numeric).toEqual({
      code: "FORBIDDEN",
      message: "Operation permission is required",
      correlationId: "corr-legacy-403",
    });
  });

  it("redacts Workbench pg.DatabaseError (direct and wrapped in cause) by exception type with no message or detail", () => {
    const pgError = new PgDatabaseError(
      'duplicate key value violates unique constraint "uk_bk_title" on relation "business_knowledge"',
      128,
      "error",
    );
    pgError.code = "23505";
    pgError.severity = "ERROR";
    pgError.table = "business_knowledge";
    pgError.constraint = "uk_bk_title";

    expect(isPgDatabaseError(pgError)).toBe(true);
    const direct = normalizeErrorBody(pgError, { status: 500, source: "workbench", correlationId: "corr-pg-1" });
    expect(direct).toEqual({
      code: "DATABASE_ERROR",
      correlationId: "corr-pg-1",
    });
    expect(direct.message).toBeUndefined();
    expect(direct.detail).toBeUndefined();

    const wrapped = new Error("Save failed", { cause: pgError });
    expect(isPgDatabaseError(wrapped)).toBe(true);
    const fromWrapped = normalizeErrorBody(wrapped, { status: 500, source: "workbench", correlationId: "corr-pg-2" });
    expect(fromWrapped).toEqual({
      code: "DATABASE_ERROR",
      correlationId: "corr-pg-2",
    });
    expect(fromWrapped.message).toBeUndefined();
    expect(fromWrapped.detail).toBeUndefined();

    // Legitimate query/DSL diagnostic messages mentioning SQL keywords are NOT falsely wiped by text regexes.
    const dslRefusal = normalizeErrorBody(
      {
        code: "INVALID_DSL_QUERY",
        message: 'Unsupported clause in query: SELECT id FROM orders on relation "orders"',
        correlationId: "corr-dsl-1",
      },
      { status: 422, source: "workbench" },
    );
    expect(dslRefusal).toEqual({
      code: "INVALID_DSL_QUERY",
      message: 'Unsupported clause in query: SELECT id FROM orders on relation "orders"',
      correlationId: "corr-dsl-1",
    });
  });
  it("preserves an explicit owner message in canonical upstream 5xx bodies and uses response correlation headers", async () => {
    const response = new Response(JSON.stringify({
      code: "UPSTREAM_UNAVAILABLE",
      message: "The workflow service is temporarily unavailable.",
      detail: "502 Bad Gateway",
    }), {
      status: 502,
      headers: { "content-type": "application/json", "x-request-id": "upstream-502-json" },
    });
    const body = await normalizeUpstreamErrorResponse(response, { source: "praxis" });
    expect(body).toEqual({
      code: "UPSTREAM_UNAVAILABLE",
      message: "The workflow service is temporarily unavailable.",
      correlationId: "upstream-502-json",
      detail: "502 Bad Gateway",
    });
  });

  it("treats malformed upstream JSON as technical detail instead of reader copy", async () => {
    const response = new Response("{not json", {
      status: 400,
      headers: { "content-type": "application/json", "x-request-id": "upstream-bad-json" },
    });
    const body = await normalizeUpstreamErrorResponse(response, { source: "java" });
    expect(body).toEqual({
      code: "BAD_REQUEST",
      correlationId: "upstream-bad-json",
      detail: "{not json",
    });
    expect(body.message).toBeUndefined();
  });

});
