import { authenticateWithSso } from "../shared/connection.mjs";

export async function authenticate(cfg, lang = "en") {
  if (!cfg?.user) return {};
  return authenticateWithSso(cfg, { language: lang });
}

export { assertResponseOk, readJsonResponse, reportError, responseError } from "../shared/http-error.mjs";
