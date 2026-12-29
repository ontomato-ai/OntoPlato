import assert from "node:assert/strict";
import test from "node:test";
import { auditEventInputSchema, auditEventQuerySchema, qaRecordQuerySchema } from "./audit-trail";

test("audit event input accepts a complete operation event and applies safe defaults", () => {
  const parsed = auditEventInputSchema.parse({
    category: "file",
    action: "upload",
    userId: "u-1",
    loginCode: "alice",
    userName: "Alice",
    domainId: "domain-a",
    fileNames: ["report.xlsx"],
    details: { fileCount: 1 },
  });
  assert.equal(parsed.outcome, "success");
  assert.equal(parsed.source, "workbench");
  assert.deepEqual(parsed.fileNames, ["report.xlsx"]);
});

test("audit event input rejects an unknown category and oversized file names", () => {
  assert.equal(auditEventInputSchema.safeParse({ category: "unknown", action: "x" }).success, false);
  assert.equal(
    auditEventInputSchema.safeParse({
      category: "file",
      action: "upload",
      fileNames: ["x".repeat(513)],
    }).success,
    false,
  );
});

test("audit query applies paging defaults and rejects malformed instants", () => {
  const parsed = auditEventQuerySchema.parse({ category: "auth", outcome: "failure" });
  assert.equal(parsed.limit, 50);
  assert.equal(parsed.offset, 0);
  assert.equal(auditEventQuerySchema.safeParse({ from: "not-a-date" }).success, false);
});

test("QA query has its own bounded page", () => {
  const parsed = qaRecordQuerySchema.parse({});
  assert.equal(parsed.limit, 30);
  assert.equal(parsed.offset, 0);
  assert.equal(qaRecordQuerySchema.safeParse({ limit: 101 }).success, false);
});
