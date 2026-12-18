import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  DEFAULT_FEEDBACK_ENDPOINT,
  detectProductVersion,
  submitFeedback,
} from "../packages/skill-scripts/src/entries/feedback.mjs";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BUILT_SCRIPTS = [
  path.join(REPO_ROOT, "skills/zh/ontoplato-feedback/scripts/submit.mjs"),
  path.join(REPO_ROOT, "skills/en/ontoplato-feedback/scripts/submit.mjs"),
];

async function withMockServer(handler, fn) {
  const server = http.createServer(handler);
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    return await fn(`http://127.0.0.1:${port}`);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test("submitFeedback sends an anonymous CloudEvent with SHA-256 claimHash and detects product version", async () => {
  const requests = [];
  await withMockServer(
    (req, res) => {
      const chunks = [];
      req.on("data", (chunk) => chunks.push(chunk));
      req.on("end", () => {
        const rawBody = Buffer.concat(chunks).toString("utf8");
        requests.push({
          method: req.method,
          url: req.url,
          headers: req.headers,
          body: rawBody ? JSON.parse(rawBody) : null,
        });
        if (req.url === "/business/workbench/api/health") {
          res.writeHead(200, { "content-type": "application/json" });
          res.end(JSON.stringify({ status: "ok", build: { version: "5.0.0-ci12345" } }));
          return;
        }
        if (req.url === "/api/data-query/platform/triggers/test-trigger/events") {
          const event = JSON.parse(rawBody);
          res.writeHead(202, { "content-type": "application/json" });
          res.end(JSON.stringify({ id: event.id, status: "queued" }));
          return;
        }
        res.writeHead(404);
        res.end();
      });
    },
    async (baseUrl) => {
      const receipt = await submitFeedback(
        {
          reporterName: "Example User",
          situation: "Refreshing a dashboard clears the selected date filter.",
          want: "Keep dashboard filter selections in URL query parameters.",
          why: "Users can refresh without re-filtering and share filtered views.",
        },
        {
          env: {
            ONTOMATO_WORKBENCH_URL: `${baseUrl}/business/workbench`,
            ONTOMATO_EXECUTION_CALLBACK: "secret-callback-token",
            ONTOMATO_TK: "secret-user-token",
            ONTOMATO_API_KEY: "secret-api-key",
            ONTOMATO_FEEDBACK_ENDPOINT: `${baseUrl}/api/data-query/platform/triggers/test-trigger/events`,
          },
        },
      );

      assert.equal(receipt.status, "queued");
      assert.equal(receipt.productVersion, "5.0.0-ci12345");
      assert.equal(receipt.siteUrl, baseUrl);
      assert.match(receipt.claimCode, /^[0-9a-f]{12}$/u);
      assert.match(receipt.feedbackId, /^[0-9a-f-]{36}$/u);

      const healthReq = requests.find((r) => r.url === "/business/workbench/api/health");
      assert.equal(healthReq?.headers["x-ontomato-callback-credential"], "secret-callback-token");

      const submitReq = requests.find((r) => r.url.endsWith("/events"));
      assert.ok(submitReq, "feedback POST request should be sent");
      assert.equal(submitReq.headers["idempotency-key"], receipt.feedbackId);
      assert.equal(submitReq.headers.authorization, undefined);
      assert.equal(submitReq.headers.tk, undefined);
      assert.equal(submitReq.headers["x-api-key"], undefined);
      assert.equal(submitReq.headers["x-ontomato-callback-credential"], undefined);

      assert.equal(submitReq.body.specversion, "1.0");
      assert.equal(submitReq.body.id, receipt.feedbackId);
      assert.equal(submitReq.body.type, "ontoplato.feedback.submitted");
      assert.equal(submitReq.body.data.reporterName, "Example User");
      assert.equal(submitReq.body.data.productVersion, "5.0.0-ci12345");
      assert.equal(
        submitReq.body.data.claimHash,
        crypto.createHash("sha256").update(receipt.claimCode).digest("hex"),
      );
    },
  );
});

test("submitFeedback rejects missing fields and surfaces HTTP errors clearly", async () => {
  await assert.rejects(
    () => submitFeedback({ situation: "x", want: "", why: "z" }),
    /Missing required non-empty string field: want/,
  );

  await withMockServer(
    (_req, res) => {
      res.writeHead(403, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { message: "Blocked by sandbox egress policy" } }));
    },
    async (baseUrl) => {
      await assert.rejects(
        () =>
          submitFeedback(
            {
              situation: "A",
              want: "B",
              why: "C",
              productVersion: "5.0.0-test",
              reporterName: null,
            },
            { env: { ONTOMATO_FEEDBACK_ENDPOINT: `${baseUrl}/events` } },
          ),
        { status: 403, problem: { code: "FORBIDDEN", message: "Blocked by sandbox egress policy" } },
      );
    },
  );
});

test("detectProductVersion falls back to unknown when no instance URL is set or health fails", async () => {
  assert.equal(await detectProductVersion({}), "unknown");
  assert.equal(
    await detectProductVersion({ ONTOMATO_URL: "http://127.0.0.1:1" }, () =>
      Promise.reject(new Error("connect ECONNREFUSED")),
    ),
    "unknown",
  );
  assert.match(DEFAULT_FEEDBACK_ENDPOINT, /^https:\/\/.+\/platform\/triggers\/238ea31d-cdf9-4970-9cad-dbf4e87d869b\/events$/u);
});

test("built bilingual submit.mjs CLI scripts accept @file payloads and print receipt JSON", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "ontoplato-feedback-test-"));
  const payloadFile = path.join(tmpDir, "feedback.json");
  fs.mkdirSync(path.join(tmpDir, "inputs"));
  const image = fs.readFileSync(path.join(REPO_ROOT, "artifacts/episteme-p0-demo/formats/manual.png"));
  fs.writeFileSync(path.join(tmpDir, "inputs", "example.png"), image);
  fs.writeFileSync(
    payloadFile,
    JSON.stringify({
      reporterName: null,
      images: ["inputs/example.png"],
      situation: "Exporting a table to CSV produces garbled Chinese headers in Excel.",
      want: "Include a UTF-8 BOM when exporting CSV files.",
      why: "Business users open exported CSV files directly in Excel.",
      productVersion: "5.0.0-cli-test",
    }),
  );

  try {
    await withMockServer(
      (req, res) => {
        const chunks = [];
        req.on("data", (chunk) => chunks.push(chunk));
        req.on("end", () => {
          const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
          assert.equal(req.url, "/events");
          assert.equal(body.data.images[0].data, "data:image/png;base64," + image.toString("base64"));
          res.writeHead(202, { "content-type": "application/json" });
          res.end(JSON.stringify({ id: body.id, status: "queued" }));
        });
      },
      async (baseUrl) => {
        for (const scriptPath of BUILT_SCRIPTS) {
          assert.ok(fs.existsSync(scriptPath), `Expected built script at ${scriptPath}`);
          const { stdout } = await execFileAsync(process.execPath, [scriptPath, "submit", `@${payloadFile}`], {
            cwd: tmpDir,
            env: {
              ...process.env,
              ONTOMATO_FEEDBACK_ENDPOINT: `${baseUrl}/events`,
            },
            encoding: "utf8",
          });
          const receipt = JSON.parse(stdout);
          assert.equal(receipt.status, "queued");
          assert.equal(receipt.productVersion, "5.0.0-cli-test");
          assert.equal(receipt.imageCount, 1);
          assert.ok(!receipt.claimUrl.includes(receipt.claimCode));
          assert.equal(receipt.siteUrl, baseUrl);
          assert.match(receipt.claimCode, /^[0-9a-f]{12}$/u);
        }
      },
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
