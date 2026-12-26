import express from "express";
import type { Server } from "node:http";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import { errorHandler } from "../../middleware/error-handler";
import { epistemeRouter } from "../episteme";
import * as attributeDocuments from "../../../services/episteme/attribute-documents";

let server: Server;
let base: string;

beforeAll(async () => {
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req, { userId: "alice", domainId: "domain-a", token: "tok-1", locale: "en" });
    next();
  });
  app.use(express.json());
  app.use("/episteme", epistemeRouter);
  app.use(errorHandler);
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
});

afterEach(() => { vi.restoreAllMocks(); });

it("binds an existing document to any object-instance attribute", async () => {
  const link = vi.spyOn(attributeDocuments, "linkAttributeDocument").mockResolvedValue({
    linked: true, document_id: "doc-1", space_id: "space-1",
  });
  const response = await fetch(`${base}/episteme/attribute-documents/bind`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({
      class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
      document_id: "doc-1", space_id: "space-1",
    }),
  });
  expect(response.status).toBe(200);
  expect(link).toHaveBeenCalledWith(expect.objectContaining({ domainId: "domain-a", userId: "alice" }), {
    class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
    document_id: "doc-1", space_id: "space-1",
  });
});

it("carries the idempotency key and wait mode into the shared append writer", async () => {
  const append = vi.spyOn(attributeDocuments, "appendAttributeDocument").mockResolvedValue({
    document_id: "doc-1", version_id: "v2", state: "completed",
  });
  const response = await fetch(`${base}/episteme/attribute-documents/append?wait=true`, {
    method: "POST",
    headers: { "content-type": "application/json", "Idempotency-Key": "field-history-1" },
    body: JSON.stringify({
      class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
      section_title: "Field history", content: "- why_do: Before → After",
    }),
  });
  expect(response.status).toBe(200);
  expect(append).toHaveBeenCalledWith(expect.objectContaining({ domainId: "domain-a" }), {
    class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
    section_title: "Field history", content: "- why_do: Before → After",
  }, "field-history-1", { background: false });
});

it("rejects an append without an idempotency key before touching the document", async () => {
  const append = vi.spyOn(attributeDocuments, "appendAttributeDocument");
  const response = await fetch(`${base}/episteme/attribute-documents/append`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({
      class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
      section_title: "Field history", content: "Changed",
    }),
  });
  expect(response.status).toBe(400);
  expect(append).not.toHaveBeenCalled();
});
