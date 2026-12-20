import {
  normalizeGatewayTimeoutErrorBody,
  platformErrorBodyFromPayload,
  platformErrorBodyFromText,
} from "@ontomato/contracts/error-body-core";

const responseErrorTag = Symbol.for("ontomato.skill.responseError");

class ResponseError extends Error {
  [responseErrorTag] = true;

  constructor(problem, status) {
    const code = status === undefined ? problem.code : `HTTP ${status} ${problem.code}`;
    super(problem.message ? `${code}: ${problem.message}` : code);
    this.code = problem.code;
    this.problem = problem;
    this.status = status;
  }
}

export function responseError(response, payload) {
  const { status } = response;
  const correlationId = response.headers.get("X-Correlation-Id") ?? undefined;
  return payloadError(payload, { status, correlationId });
}

export function payloadError(payload, { status, correlationId } = {}) {
  const problem = platformErrorBodyFromPayload(payload ?? "", { status, correlationId });
  return new ResponseError(status === 504 ? normalizeGatewayTimeoutErrorBody(problem) : problem, status);
}

// Parse the response once. Owners that inspect a refusal before acting (for example SSO key
// expiry) can inspect the decoded body before applying their own success criteria.
export async function readJsonBody(response, { allowText = false, allowEmpty = allowText } = {}) {
  if (response.status === 204) return null;
  const text = await response.text();
  if (allowEmpty && !text) return null;
  try {
    return JSON.parse(text);
  } catch {
    if (allowText) return text;
    if (!response.ok) throw responseError(response, text);
    throw new ResponseError(
      platformErrorBodyFromText(text, {
        code: "INVALID_RESPONSE",
        status: response.status,
        correlationId: response.headers.get("X-Correlation-Id"),
        treatAsTechnical: true,
      }),
      response.status,
    );
  }
}

const ERROR_ENVELOPE_KEYS = new Set([
  "error",
  "code",
  "message",
  "msg",
  "reason",
  "detail",
  "params",
  "fieldErrors",
  "correlationId",
]);

function isErrorEnvelope(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return false;
  if (body.success === false) return true;
  if (!body.error) return false;
  for (const key of Object.keys(body)) {
    if (!ERROR_ENVELOPE_KEYS.has(key)) return false;
  }
  return true;
}

export async function readJsonResponse(response, options) {
  const body = await readJsonBody(response, options);
  if (!response.ok || isErrorEnvelope(body)) throw responseError(response, body);
  return body;
}

// Successful binary downloads and streams still belong to their callers.
export async function assertResponseOk(response) {
  if (!response.ok) throw responseError(response, await readJsonBody(response, { allowText: true }));
  return response;
}

export function errorBody(error) {
  for (let cause = error; cause; cause = cause.cause) {
    if (cause[responseErrorTag]) return { status: cause.status, ...cause.problem };
  }
  return {
    code: error.code ?? error.cause?.code ?? "INTERNAL_ERROR",
    message: error.message ?? String(error),
  };
}

export function printError(error) {
  console.error(JSON.stringify(errorBody(error)));
}

export function reportError(error, exitCode = 1) {
  printError(error);
  process.exitCode = exitCode;
}
