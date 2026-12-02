import { authenticateWithSso } from "../shared/connection.mjs";

export async function authenticate(cfg, lang = "en") {
  if (!cfg?.user) return {};
  return authenticateWithSso(cfg, { language: lang });
}
