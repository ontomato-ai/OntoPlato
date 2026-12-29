import type { Request, Response } from "express";
import { describe, expect, it } from "vitest";
import { auditedRequestPath, classifyAuditRequest } from "../audit-trail";

function req(value: Partial<Request> & Record<string, unknown>): Request {
  return {
    method: "POST",
    originalUrl: "/api/example",
    url: "/api/example",
    headers: {},
    get: () => undefined,
    ...value,
  } as unknown as Request;
}

function res(headers: Record<string, string> = {}): Response {
  return {
    getHeader: (name: string) => headers[name.toLowerCase()],
  } as unknown as Response;
}

describe("audit trail request classification", () => {
  it("strips query strings and resource tokens from recorded paths", () => {
    expect(auditedRequestPath(req({ originalUrl: "/api/thing?token=secret#part" }))).toBe("/api/thing");
    expect(auditedRequestPath(req({ originalUrl: "/api/application-file-resources/secret-token/file" }))).toBe(
      "/api/application-file-resources/[redacted]/file",
    );
  });

  it("records a multipart upload with every file name", () => {
    const request = req({
      method: "POST",
      originalUrl: "/api/episteme/files",
      headers: { "content-type": "multipart/form-data; boundary=x" },
      files: [
        { originalname: "policy.pdf" } as unknown as Express.Multer.File,
        { originalname: "appendix.xlsx" } as unknown as Express.Multer.File,
      ],
    });
    expect(classifyAuditRequest(request, res())).toMatchObject({
      category: "file",
      action: "upload",
      fileNames: ["policy.pdf", "appendix.xlsx"],
    });
  });

  it("records an attachment response as an export", () => {
    const request = req({ method: "GET", originalUrl: "/api/feedback/export?secret=1" });
    const response = res({ "content-disposition": 'attachment; filename="feedback.csv"' });
    expect(classifyAuditRequest(request, response)).toMatchObject({
      category: "file",
      action: "export",
      fileNames: ["feedback.csv"],
    });
  });

  it("does not flood the trail with ordinary reads and excludes health and page-view beacons", () => {
    expect(classifyAuditRequest(req({ method: "GET", originalUrl: "/api/assistant/sessions" }), res())).toBeNull();
    expect(classifyAuditRequest(req({ method: "POST", originalUrl: "/api/audit-trail/page-views" }), res())).toBeNull();
    expect(classifyAuditRequest(req({ method: "POST", originalUrl: "/api/health" }), res())).toBeNull();
  });

  it("records ordinary mutations as operation create/update/delete", () => {
    expect(classifyAuditRequest(req({ method: "POST", originalUrl: "/api/mcp/services" }), res())).toMatchObject({
      category: "operation",
      action: "create",
    });
    expect(classifyAuditRequest(req({ method: "DELETE", originalUrl: "/api/mcp/services/a" }), res())).toMatchObject({
      category: "operation",
      action: "delete",
    });
  });
});
