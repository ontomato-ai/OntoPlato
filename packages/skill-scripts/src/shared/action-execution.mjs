import fs from "node:fs";
import path from "node:path";

/**
 * Turn a platform refusal into the reason a person can act on.
 *
 * The executor checks three layers in order, and each has its own message. Left untranslated they
 * all read as "failed", which sends the caller to the wrong place: a missing grant is an admin
 * question, "not your turn" is a business-state question, and a data-permission refusal is neither.
 */
function explainActionError(message) {
  const text = String(message ?? "");
  if (/No role grants this action/i.test(text))
    return "No current role grant allows this action. Check the direct grant or the active workflow revision.";
  if (/preconditions are not met/i.test(text))
    return "Business precondition failed: " + text.replace(/^.*?preconditions are not met:\s*/i, "");
  if (/Action\.targetOutsideScope|not readable or is outside the granted scope/i.test(text))
    return "You cannot read this target or it is outside the scope granted to your role.";
  if (/class is outside the authorized scope|field is outside the authorized scope/i.test(text))
    return "Your role lacks data permission for this object class; the platform refused the read this step needs.";
  if (/not published|Action\.notPublished/i.test(text)) return "This action is not published.";
  if (/frozen|publishedIsFrozen/i.test(text))
    return "A published action is frozen. Create a new action instead of editing this one.";
  if (/AGENT_UPLOAD_UNSUPPORTED|requires file upload|file upload/i.test(text))
    return "This action requires a file upload and cannot be invoked directly by an agent; ask the user to run it from an application panel.";
  return text;
}

/** Send a standalone Action once. Workflow decisions use the Praxis inbox instead. */
export async function executeStandaloneAction(baseUrl, headers, id, parameters, files = []) {
  const body = new FormData();
  body.append("id", id);
  body.append("param", JSON.stringify(parameters));
  for (const file of files) body.append("file", new Blob([fs.readFileSync(file)]), path.basename(file));

  const response = await fetch(`${baseUrl}/action/execute`, {
    method: "POST", headers: { "X-Requested-With": "XMLHttpRequest", ...headers }, body, redirect: "error",
  });
  const text = await response.text();
  let receipt;
  try {
    receipt = JSON.parse(text);
  } catch {
    throw new Error(`Action execution returned non-JSON (HTTP ${response.status}): ${text.slice(0, 300)}`);
  }
  if (!response.ok || receipt.success !== true || receipt.data?.error) {
    const error = receipt.data?.error || receipt.message || receipt.msg || receipt.error?.message ||
      (typeof receipt.error === "string" ? receipt.error : `HTTP ${response.status}`);
    return { ok: false, message: explainActionError(error), raw: String(error) };
  }

  const data = receipt.data;
  let result = data.result;
  if (typeof result === "string") {
    try {
      result = JSON.parse(result);
    } catch {
      // Action programs can also print plain text.
    }
  }
  return { ok: true, data, result };
}
