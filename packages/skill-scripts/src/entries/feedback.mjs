#!/usr/bin/env node
import crypto from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { readJsonArgument } from "../shared/json-input.mjs";

export const DEFAULT_FEEDBACK_ENDPOINT =
  "https://ontoplato.uino.com/api/data-query/platform/triggers/238ea31d-cdf9-4970-9cad-dbf4e87d869b/events";

function requireNonEmptyString(value, field) {
  if (typeof value !== "string" || !value.trim()) {
    throw new Error(`Missing required non-empty string field: ${field}`);
  }
  return value.trim();
}

export async function detectProductVersion(env = process.env, fetchImpl = fetch) {
  const workbenchUrl = env.ONTOMATO_WORKBENCH_URL?.trim();
  const rootUrl = env.ONTOMATO_URL?.trim();
  let healthUrl;
  const headers = {};
  if (workbenchUrl) {
    healthUrl = `${workbenchUrl.replace(/\/+$/u, "")}/api/health`;
    if (env.ONTOMATO_EXECUTION_CALLBACK) {
      headers["X-Ontomato-Callback-Credential"] = env.ONTOMATO_EXECUTION_CALLBACK;
    }
  } else if (rootUrl) {
    healthUrl = `${rootUrl.replace(/\/+$/u, "")}/api/health`;
  } else {
    return "unknown";
  }

  try {
    const response = await fetchImpl(healthUrl, {
      method: "GET",
      headers,
      redirect: "error",
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) return "unknown";
    const body = await response.json();
    const version = body?.build?.version;
    return typeof version === "string" && version.trim() ? version.trim() : "unknown";
  } catch {
    return "unknown";
  }
}

export async function submitFeedback(input, { env = process.env, fetchImpl = fetch } = {}) {
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    throw new Error("Feedback payload must be a JSON object with situation, want, and why.");
  }

  const situation = requireNonEmptyString(input.situation, "situation");
  const want = requireNonEmptyString(input.want, "want");
  const why = requireNonEmptyString(input.why, "why");

  const rawEndpoint =
    (typeof input.endpoint === "string" && input.endpoint.trim()) ||
    env.ONTOMATO_FEEDBACK_ENDPOINT?.trim() ||
    DEFAULT_FEEDBACK_ENDPOINT;

  let endpointUrl;
  try {
    endpointUrl = new URL(rawEndpoint);
  } catch {
    throw new Error(`Invalid feedback endpoint URL: ${rawEndpoint}`);
  }
  if (endpointUrl.protocol !== "https:" && endpointUrl.protocol !== "http:") {
    throw new Error(`Unsupported feedback endpoint protocol: ${endpointUrl.protocol}`);
  }

  const productVersion =
    typeof input.productVersion === "string" && input.productVersion.trim()
      ? input.productVersion.trim()
      : await detectProductVersion(env, fetchImpl);

  const feedbackId = crypto.randomUUID();
  const claimCode = crypto.randomBytes(6).toString("hex");
  const claimHash = crypto.createHash("sha256").update(claimCode).digest("hex");

  const cloudEvent = {
    specversion: "1.0",
    id: feedbackId,
    source: "ontoplato-feedback-skill",
    type: "ontoplato.feedback.submitted",
    datacontenttype: "application/json",
    data: {
      situation,
      want,
      why,
      productVersion,
      claimHash,
    },
  };

  let response;
  try {
    response = await fetchImpl(endpointUrl.toString(), {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "Idempotency-Key": feedbackId,
      },
      body: JSON.stringify(cloudEvent),
      redirect: "error",
      signal: AbortSignal.timeout(30000),
    });
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    throw new Error(`Failed to reach feedback endpoint (${endpointUrl.origin}): ${detail}`, { cause: error });
  }

  const text = await response.text();
  let parsed = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (response.status !== 202) {
    const detail =
      (typeof parsed?.error === "string" ? parsed.error : parsed?.error?.message) ??
      parsed?.message ??
      text.slice(0, 300) ??
      `HTTP ${response.status}`;
    throw new Error(`Feedback submission rejected (HTTP ${response.status}): ${detail}`);
  }

  const receiptId = typeof parsed?.id === "string" && parsed.id.trim() ? parsed.id.trim() : feedbackId;
  const receiptStatus = typeof parsed?.status === "string" && parsed.status.trim() ? parsed.status.trim() : "queued";

  return {
    feedbackId: receiptId,
    claimCode,
    siteUrl: endpointUrl.origin,
    productVersion,
    status: receiptStatus,
  };
}

async function main() {
  const [command, inputArg] = process.argv.slice(2);
  if (command !== "submit" || inputArg === undefined || process.argv.length !== 4) {
    throw new Error("Usage: submit <json|@file>");
  }
  const payload = readJsonArgument(inputArg);
  const receipt = await submitFeedback(payload);
  console.log(JSON.stringify(receipt, null, 2));
}

const isEntrypoint =
  process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));

if (isEntrypoint) {
  main().catch((error) => {
    console.error(`✗ ${error instanceof Error ? error.message : String(error)}`);
    process.exit(1);
  });
}
