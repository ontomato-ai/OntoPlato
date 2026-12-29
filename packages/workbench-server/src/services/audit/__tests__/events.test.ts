import { afterEach, describe, expect, it, vi } from "vitest";
import { auditEventsToCsv, sanitizeDetails } from "../events";
import { complianceRetentionPolicy, retentionCutoff } from "../retention";

describe("audit compliance helpers", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("labels CSV cells and keeps file names and details for export", () => {
    const csv = auditEventsToCsv([
      {
        id: "id-1",
        occurredAt: "2026-12-26T08:00:00.000Z",
        category: "file",
        action: "upload",
        outcome: "success",
        source: "workbench",
        userId: "u-1",
        loginCode: "alice",
        userName: 'Alice "A"',
        domainId: "domain-a",
        method: "POST",
        path: "/api/episteme/files",
        statusCode: 201,
        ipAddress: "10.0.0.1",
        userAgent: null,
        resourceType: "episteme",
        resourceId: null,
        fileNames: ["a,b.txt"],
        details: { note: "line1\nline2" },
        durationMs: 12,
        archived: false,
      },
    ]);
    expect(csv.startsWith("\uFEFFoccurred_at,category,action")).toBe(true);
    expect(csv).toContain('"Alice ""A"""');
    expect(csv).toContain('"a,b.txt"');
    expect(csv).toContain('"{""note"":""line1\\nline2""}"');
  });

  it("drops sensitive keys at any depth before persistence", () => {
    expect(
      sanitizeDetails({
        password: "never",
        nested: { apiKey: "never", fileName: "report.xlsx", deeper: { authorization: "Bearer x", ok: 1 } },
      }),
    ).toEqual({ nested: { fileName: "report.xlsx", deeper: { ok: 1 } } });
  });

  it("never permits a retention period shorter than six months", () => {
    vi.stubEnv("ONTOMATO_AUDIT_RETENTION_DAYS", "30");
    vi.stubEnv("ONTOMATO_QA_RETENTION_DAYS", "not-a-number");
    expect(complianceRetentionPolicy()).toEqual({ auditRetentionDays: 180, qaRetentionDays: 180 });
    vi.stubEnv("ONTOMATO_AUDIT_RETENTION_DAYS", "365");
    vi.stubEnv("ONTOMATO_QA_RETENTION_DAYS", "540");
    expect(complianceRetentionPolicy()).toEqual({ auditRetentionDays: 365, qaRetentionDays: 540 });
  });

  it("computes the rolling cutoff in days", () => {
    expect(retentionCutoff(180, Date.UTC(2026, 11, 26)).toISOString()).toBe("2026-06-29T00:00:00.000Z");
  });
});
