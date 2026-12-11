import { withServiceLogContext } from "@ontomato/service-logging";
import { describe, expect, it } from "vitest";
import { z } from "zod";
import { HttpError } from "../errors";
import {
  containsDatabaseDiagnosticText,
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

  it("normalizes ZodError and HttpError cleanly", () => {
    const parsed = z.object({ name: z.string().min(1) }).safeParse({ name: "" });
    expect(parsed.success).toBe(false);
    if (!parsed.success) {
      const zodBody = normalizeErrorBody(parsed.error, { correlationId: "corr-zod" });
      expect(zodBody.code).toBe("INVALID_REQUEST");
      expect(zodBody.message).toBeUndefined();
      expect(zodBody.detail).toContain("/name");
      expect(zodBody.correlationId).toBe("corr-zod");
    }

    const httpBody = normalizeErrorBody(
      new HttpError(409, "A policy with this name already exists.", "POLICY_NAME_CONFLICT", {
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

  it("normalizes SQL, DataAccessException, and character varying diagnostics to DATABASE_ERROR with no message or detail", async () => {
    const sqlPayload = {
      success: false,
      code: 500,
      msg: 'PreparedStatementCallback; SQL [INSERT INTO business_knowledge (id, title) VALUES (?, ?)]; ERROR: value too long for type character varying(500)',
    };
    const fromJson = normalizeErrorBody(sqlPayload, {
      status: 500,
      source: "java",
      correlationId: "corr-sql-1",
    });
    expect(fromJson).toEqual({
      code: "DATABASE_ERROR",
      correlationId: "corr-sql-1",
    });
    expect(fromJson.message).toBeUndefined();
    expect(fromJson.detail).toBeUndefined();

    const upstream = new Response(
      JSON.stringify({
        status: 500,
        error: "Internal Server Error",
        message:
          'org.springframework.dao.DataAccessException: ERROR: duplicate key value violates unique constraint "uk_bk_title" on relation "business_knowledge"',
      }),
      {
        status: 500,
        headers: {
          "content-type": "application/json",
          "x-correlation-id": "corr-sql-2",
        },
      },
    );
    const fromUpstream = await normalizeUpstreamErrorResponse(upstream, { source: "java" });
    expect(fromUpstream).toEqual({
      code: "DATABASE_ERROR",
      correlationId: "corr-sql-2",
    });
    expect(fromUpstream.message).toBeUndefined();
    expect(fromUpstream.detail).toBeUndefined();

    const rawSqlUpstream = new Response(
      "org.springframework.jdbc.BadSqlGrammarException: SELECT id, secret FROM business_knowledge WHERE domain_id = ?",
      { status: 500, headers: { "x-correlation-id": "corr-sql-3" } },
    );
    const fromRaw = await normalizeUpstreamErrorResponse(rawSqlUpstream, { source: "java" });
    expect(fromRaw).toEqual({
      code: "DATABASE_ERROR",
      correlationId: "corr-sql-3",
    });
    expect(fromRaw.message).toBeUndefined();
    expect(fromRaw.detail).toBeUndefined();

    // Preserves a more specific business code while still stripping SQL from message and detail.
    const withBusinessCode = normalizeErrorBody(
      {
        code: "KNOWLEDGE_SAVE_FAILED",
        message: "UPDATE business_knowledge SET title = ? failed (SQLState 22001)",
        detail: "org.postgresql.util.PSQLException: ERROR: value too long for type character varying(500)",
        correlationId: "corr-sql-4",
      },
      { status: 500, source: "java" },
    );
    expect(withBusinessCode).toEqual({
      code: "KNOWLEDGE_SAVE_FAILED",
      correlationId: "corr-sql-4",
    });
    expect(withBusinessCode.message).toBeUndefined();
    expect(withBusinessCode.detail).toBeUndefined();

    // Ordinary reader-facing copy must not be misclassified as SQL diagnostics.
    expect(containsDatabaseDiagnosticText("Please select a model from the list.")).toBe(false);
    expect(containsDatabaseDiagnosticText("DELETE FROM business_knowledge WHERE id = ?")).toBe(true);
  });
});
