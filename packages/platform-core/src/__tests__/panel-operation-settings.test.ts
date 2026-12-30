import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { installWorkbenchI18n } from "../i18n";
import { createPanelOperationSettings } from "../assistant-host";

/*
 * The assistant's conversations keep whether agents ask before a panel operation at the owner-only settings route of
 * their provider, `workbench`. Only the owner reads it; the host refuses anyone else, and a conversation bound to no agent
 * channel cannot be the root of a panel operation. Both answers mean the shell offers no choice; any other failure is the
 * reader's to see.
 */

const sessionId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const path = `/api/panel-operation-settings/workbench/${sessionId}`;
const requests: { method: string; url: string; body: unknown }[] = [];
let answer: { status: number; body: unknown };

beforeEach(() => {
  installWorkbenchI18n();


  requests.length = 0;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    requests.push({ method: init.method!, url, body: init.body === undefined ? undefined : JSON.parse(init.body as string) });
    return new Response(JSON.stringify(answer.body), { status: answer.status, headers: { "content-type": "application/json" } });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const held = (confirmBeforeExecute: boolean) => ({ rootSession: { providerId: "workbench", sessionId }, confirmBeforeExecute });

it("reads and writes the owner's choice for the conversation", async () => {
  const settings = createPanelOperationSettings();
  answer = { status: 200, body: held(true) };
  expect(await settings.read(sessionId)).toBe(true);
  answer = { status: 200, body: held(false) };
  expect(await settings.write(sessionId, false)).toBe(false);
  expect(requests).toEqual([
    { method: "GET", url: path, body: undefined },
    { method: "PUT", url: path, body: { confirmBeforeExecute: false } },
  ]);
});

/** An error as the host's agent routes write it. */
const refusal = (status: number, code: string, message: string) => ({ status, body: { error: { code, message }, correlationId: "c1" } });

it("offers nothing to a reader the host refuses, and lets other failures through", async () => {
  const settings = createPanelOperationSettings();
  answer = refusal(403, "FORBIDDEN", "Only the session owner may change confirmation");
  expect(await settings.read(sessionId)).toBeNull();
  await expect(settings.write(sessionId, false)).rejects.toMatchObject({ status: 403 });
  answer = refusal(500, "INTERNAL", "Broken");
  await expect(settings.read(sessionId)).rejects.toMatchObject({ status: 500 });
});

it("offers nothing for a conversation bound to no agent channel, and only for that conflict", async () => {
  const settings = createPanelOperationSettings();
  answer = refusal(409, "CHANNEL_UNAVAILABLE", "Session has no registered agent provider");
  expect(await settings.read(sessionId)).toBeNull();
  // Another conflict is an error the reader sees.
  answer = refusal(409, "SESSION_BUSY", "Busy");
  await expect(settings.read(sessionId)).rejects.toMatchObject({ status: 409, message: "Busy" });
});

it("exposes named host operations for owner-scoped unsettled reads and explicit write reconciliation", async () => {
  const settings = createPanelOperationSettings() as ReturnType<typeof createPanelOperationSettings> & {
    readUnsettledWrites?: () => Promise<unknown>;
    reconcileUnsettledWrite?: (intentId: string) => Promise<unknown>;
  };
  const intentId = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
  const listed = { items: [{
    intentId, operationId: "modeling.gewu_writeOntology", label: "write", state: "unknown", action: "batch_write",
    ontologyId: 9, expectedRevision: "-", scopeHash: "-", sessionId, rootSessionId: null, sourceKind: "agent-page",
    counts: { objects: 4, attributes: 45, relationships: 7, domains: 0 }, scopeValid: true,
    effectDigest: "d".repeat(64), canReconcile: true, nextStep: "explicit-owner-reconcile",
  }], complete: true };
  answer = { status: 200, body: listed };
  expect(await settings.readUnsettledWrites!()).toEqual(listed);
  const resolved = { intentId, alreadyRecorded: false, resolution: {
    code: "GEWU_WRITE_NOT_APPLIED_VERIFIED", method: "trusted-ontology-readback",
    verifiedAt: "2026-01-01T00:00:00.000Z", verifiedBy: "reader", effectDigest: "d".repeat(64),
    target: { projectId: 7, ontologyId: 9, action: "batch_write" },
    evidence: { status: "published", version: "v1.0", objectCount: 12, attributeCount: 139,
      relationshipCount: 15, expectedKeyCount: 56, matchedKeyCount: 0 },
  } };
  answer = { status: 200, body: resolved };
  expect(await settings.reconcileUnsettledWrite!(intentId)).toEqual(resolved);
  expect(requests).toEqual([
    { method: "GET", url: "/api/panel-operations/unsettled-writes", body: undefined },
    { method: "POST", url: `/api/panel-operations/intents/${intentId}/reconcile-write`, body: { confirm: true } },
  ]);
});