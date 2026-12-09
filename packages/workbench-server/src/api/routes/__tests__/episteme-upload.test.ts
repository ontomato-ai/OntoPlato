import express from "express";
import type { Server } from "node:http";
import { afterAll, beforeAll, expect, it } from "vitest";
import { errorHandler } from "../../middleware/error-handler";
import { epistemeRouter } from "../episteme";

let server: Server;
let base: string;

beforeAll(async () => {
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req, { userId: "alice", domainId: "domain-a", token: "tok-1", locale: "en" });
    next();
  });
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

it("answers a multipart upload refusal in the same { error: { code, message } } envelope as other knowledge routes", async () => {
  const form = new FormData();
  for (let index = 0; index < 11; index++) form.append("files", new Blob(["text"]), `file-${index}.txt`);
  form.append("metadata", JSON.stringify({ space_id: "space-a", title: "t", document_type: "manual" }));
  const response = await fetch(`${base}/episteme/upload`, { method: "POST", headers: { "Idempotency-Key": "k" }, body: form });
  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.code).toBe("KNOWLEDGE_UPLOAD_INVALID");
  expect(body.error.message).toMatch(/[A-Za-z]/);
});
