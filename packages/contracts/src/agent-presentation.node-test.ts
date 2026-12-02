import assert from "node:assert/strict";
import test from "node:test";
import {
  agentHostSendRequestSchema,
  agentHostSessionLiveFrameSchema,
  agentHostSessionRunEventsQuerySchema,
  agentHostSessionRunFrameSchema,
} from "./agent-host";
import {
  pageContextLine,
  pageContextSchema,
  writtenText,
} from "./page-context";
import {
  classifyPanelOperationDispatch,
  classifyPanelOperationOutcome,
} from "./panel-agent";
import {
  COMPACT_FORM_FIELD_MAX_CHARS,
  COMPACT_FORM_PREVIEW_MAX_CHARS,
  COMPACT_FORM_TOTAL_MAX_CHARS,
  compactDisplaySnapshot,
  compactFormSnapshot,
  detectFormRevisionDrift,
  displayPageAddressInputSchema,
  displaySnapshotSchema,
  fillFormRequestSchema,
  observeDisplayRequestSchema,
  pageActionRequestSchema,
  presentationCallRequestSchema,
  presentationFrameSchema,
  presentationReceiptSchema,
  presentationResultSchema,
  presentRequestSchema,
  stripInternalPresentationBinding,
  PANEL_LOAD_ERROR_CODES,
} from "./agent-presentation";

const id = "a40cfd44-e82c-40f1-8f07-2c1591622381";
const address = "/applications/scheduling/tasks";
const state = { selectedTask: { className: "platform:Trigger", primaryKey: "task-1" } };
const presentationBinding = { viewId: id };

test("present accepts only workspace outputs or a site-relative page and rejects conflicting state", () => {
  assert.deepEqual(presentRequestSchema.parse({ target: "outputs/result.dataset.json" }), {
    target: "outputs/result.dataset.json",
  });
  assert.deepEqual(presentRequestSchema.parse({ target: address, state }), { target: address, state });
  for (const invalid of [
    { target: "result.dataset.json" },
    { target: "outputs/../result.dataset.json" },
    { target: "outputs/", state },
    { target: "outputs/result.dataset.json", state },
    { target: "https://example.com/page" },
    { target: "//[", state },
    { target: "/\\example.com/page" },
    { target: address, state: [] },
    { target: `${address}?%73tate=%7B%7D`, state },
    { target: address, useId: "tasks" },
  ]) assert.equal(presentRequestSchema.safeParse(invalid).success, false, JSON.stringify(invalid));
});

test("pageContext carries declared public state and live form contents on every message line and writtenText strips standalone lines", () => {
  const ctx = pageContextSchema.parse({
    url: address,
    label: "Tasks",
    selection: [],
    state: { tab: "history", filter: "active", checked: [{ className: "platform:Trigger", primaryKey: "t-1" }] },
    forms: [{
      member: "taskForm",
      target: { kind: "object", objectType: "platform:Trigger", primaryKey: "t-1" },
      dirty: true,
      dirtyFields: ["/name"],
      values: { name: "Edited task name" },
    }],
  });
  const prompts = {
    page: ({ label, url }: { label: string; url: string }) => `Current page: ${label} (${url})`,
    pageAddress: (url: string) => `Current page: ${url}`,
    selection: (label: string) => `Selected: ${label}`,
    state: (value: string) => `State: ${value}`,
    forms: (value: string) => `Form: ${value}`,
    file: ({ label, path }: { label: string; path: string }) => `Current file: ${label} (${path})`,
    closed: "Current page: closed",
  };
  const firstLine = pageContextLine(ctx, prompts, true);
  assert.match(firstLine, /^Current page: Tasks \(\/applications\/scheduling\/tasks\)；State: \{"tab":"history".*；Form: \[\{"member":"taskForm"/);
  const followUpLine = pageContextLine(ctx, prompts, false);
  assert.match(followUpLine, /^State: \{"tab":"history".*；Form: \[\{"member":"taskForm"/);
  assert.equal(writtenText(`Check this tab\n\n${followUpLine}`, prompts), "Check this tab");
  assert.equal(writtenText(`Check this tab\n\n${firstLine}`, prompts), "Check this tab");
  const formsOnly = pageContextLine({ url: address, label: "Tasks", selection: [], forms: ctx.forms }, prompts, false);
  assert.match(formsOnly, /^Form: \[\{"member":"taskForm"/);
  assert.equal(writtenText(`Check my edits\n\n${formsOnly}`, prompts), "Check my edits");
});

test("observe display request, live frame and observed result support mid-round re-reads with form contents", () => {
  assert.deepEqual(observeDisplayRequestSchema.parse({ mode: "observe" }), { mode: "observe" });
  assert.deepEqual(presentationCallRequestSchema.parse({ toolCallId: "obs-1", input: { mode: "observe" } }), {
    toolCallId: "obs-1", input: { mode: "observe" },
  });
  const frame = { type: "presentation", sessionId: id, runId: id, toolCallId: "obs-1", target: { kind: "observe" } };
  assert.deepEqual(presentationFrameSchema.parse(frame), frame);
  const observed = {
    status: "observed",
    reason: "current_display",
    current: {
      known: true,
      observedAt: "2026-11-23T10:00:00Z",
      placement: "side",
      target: {
        kind: "page",
        url: address,
        label: "Tasks",
        selection: [],
        state: { tab: "edit" },
        forms: [{ member: "taskForm", dirty: true, dirtyFields: ["/title"], values: { title: "Updated" } }],
      },
      load: { status: "ready" },
    },
  };
  assert.deepEqual(presentationReceiptSchema.parse({ connectionId: id, toolCallId: "obs-1", result: observed }).result, observed);
});

test("run requests carry the view identity and ready identifies a particular connection", () => {
  assert.deepEqual(agentHostSessionRunEventsQuerySchema.parse(presentationBinding), presentationBinding);
  assert.equal(agentHostSessionRunEventsQuerySchema.safeParse({ presentation: "true" }).success, false);
  assert.deepEqual(agentHostSessionRunFrameSchema.parse({ type: "ready" }), { type: "ready" });
  assert.deepEqual(agentHostSessionRunFrameSchema.parse({ type: "ready", connectionId: id }), {
    type: "ready", connectionId: id,
  });
  assert.deepEqual(agentHostSendRequestSchema.parse({ message: "Show the page", presentationBinding }), {
    message: "Show the page", presentationBinding,
  });
  assert.deepEqual(agentHostSendRequestSchema.parse({
    message: "Assign the next reviewer",
    variables: { runId: id, stepId: id },
  }), {
    message: "Assign the next reviewer",
    variables: { runId: id, stepId: id },
  });
  assert.equal(agentHostSendRequestSchema.safeParse({ message: "Show the page", presentationBinding: id }).success, false);
  assert.equal(agentHostSendRequestSchema.safeParse({
    message: "Show the page", presentationBinding: { connectionId: id },
  }).success, false);
});

test("a live display request is distinct from a lifecycle notice, and navigation is distinct from state feedback", () => {
  const frame = {
    type: "presentation", sessionId: id, runId: id, toolCallId: "call-1",
    target: { kind: "page", address, state },
  };
  assert.deepEqual(presentationFrameSchema.parse(frame), frame);
  assert.equal(agentHostSessionRunFrameSchema.safeParse(frame).success, false);
  assert.equal(presentationFrameSchema.safeParse({ ...frame, target: { kind: "artifact", path: "outputs/a" } }).success, false);
  for (const kind of ["navigate", "state"]) {
    const input = { kind, address };
    assert.deepEqual(displayPageAddressInputSchema.parse(input), input);
  }
  assert.equal(displayPageAddressInputSchema.safeParse({ kind: "address", address }).success, false);
});

test("object invalidations are live frames with a root session and object identity", () => {
  const change = {
    type: "object-changed", session: { providerId: "workbench", sessionId: id },
    target: { objectType: "platform:Trigger", primaryKey: "task-1" },
  };
  assert.deepEqual(agentHostSessionLiveFrameSchema.parse(change), change);
  assert.equal(agentHostSessionRunFrameSchema.safeParse(change).success, false);
  assert.equal(agentHostSessionLiveFrameSchema.safeParse({ ...change, target: { ...change.target, data: {} } }).success, false);
});

test("one live invalidation carries the batch's owner-reported objects and types", () => {
  const session = { providerId: "workbench", sessionId: id };
  const objects = [{ objectType: "platform:MetricView", primaryKey: "metric-1" }, { objectType: "platform:Function", primaryKey: "function-1" }];
  const affected = { objects, objectTypes: ["platform:MetricView", "platform:Function"] };
  const batch = { type: "object-changed", session, target: null, affected };
  assert.deepEqual(agentHostSessionLiveFrameSchema.parse(batch), batch);
  const single = { ...batch, target: objects[0] };
  assert.deepEqual(agentHostSessionLiveFrameSchema.parse(single), single);
  const typesOnly = { ...batch, affected: { ...affected, objects: [] } };
  assert.deepEqual(agentHostSessionLiveFrameSchema.parse(typesOnly), typesOnly);
  assert.equal(agentHostSessionLiveFrameSchema.safeParse({ ...batch, affected: undefined }).success, false);
  const completion = {
    type: "object-changed", session, target: null,
    operation: { operationId: "form.save", panelId: "metrics", target: null, created: objects[0] },
  };
  assert.deepEqual(agentHostSessionLiveFrameSchema.parse(completion), completion);
});

test("a receipt reports an observed outcome, keeping an empty view distinct from a missing observation", () => {
  const observedAt = "2026-11-18T10:00:00Z";
  const current = { known: true, observedAt, target: null };
  const selected = {
    known: true, observedAt, placement: "overlay",
    target: { kind: "page", url: address, label: "", selection: [] },
    load: { status: "ready" },
  };
  const binding = { connectionId: id, toolCallId: "call-1" };
  const notFound = { status: "not_opened", reason: "not_found", current };
  assert.deepEqual(presentationReceiptSchema.parse({ ...binding, result: notFound }), {
    ...binding, result: notFound,
  });
  const opened = { status: "opened", reason: "target_selected", current: selected };
  assert.equal(presentationReceiptSchema.safeParse({ ...binding, result: opened }).success, true);
  assert.equal(presentationReceiptSchema.safeParse({ ...binding, result: { ...opened, current } }).success, false);
  assert.equal(presentationReceiptSchema.safeParse({ ...binding, result: { ...opened, reason: "blocked_unsaved" } }).success, false);
  assert.equal(presentationReceiptSchema.safeParse({ toolCallId: binding.toolCallId, result: opened }).success, false);
  assert.equal(displaySnapshotSchema.safeParse({ known: true, target: null }).success, false);

  const missing = { status: "unknown", reason: "receipt_missing", current: { known: false, reason: "receipt_missing" } };
  assert.deepEqual(presentationResultSchema.parse(missing), missing);
  assert.equal(presentationReceiptSchema.safeParse({ ...binding, result: missing }).success, false);

  for (const code of Object.values(PANEL_LOAD_ERROR_CODES)) {
    const message = code === PANEL_LOAD_ERROR_CODES.panelUnavailable ? "403 Forbidden" : "Frame failed";
    const load = { status: "error", error: { code, message } };
    const result = { ...opened, reason: "load_error", current: { ...selected, load } };
    assert.deepEqual(presentationReceiptSchema.parse({ ...binding, result }).result, result);
  }
});

test("fill_form and page_action requests, frames, and receipts validate on the shared presentation channel", () => {
  const fillInput = { mode: "fill_form", member: "form", values: { "/name": "New Action" } };
  assert.deepEqual(fillFormRequestSchema.parse(fillInput), fillInput);
  assert.equal(fillFormRequestSchema.safeParse({ mode: "fill_form", values: {} }).success, false);
  assert.deepEqual(presentationCallRequestSchema.parse({ toolCallId: "fill-1", input: fillInput }), {
    toolCallId: "fill-1",
    input: fillInput,
  });
  const fillFrame = {
    type: "presentation",
    sessionId: id,
    runId: id,
    toolCallId: "fill-1",
    target: { kind: "fill_form", member: "form", values: { "/name": "New Action" }, overwriteUnsaved: true },
  };
  assert.deepEqual(presentationFrameSchema.parse(fillFrame), fillFrame);

  const actionInput = { mode: "page_action", operation: "list.delete", rowKey: "row-1", input: { reason: "cleanup" } };
  assert.deepEqual(pageActionRequestSchema.parse(actionInput), actionInput);
  assert.deepEqual(presentationCallRequestSchema.parse({ toolCallId: "act-1", input: actionInput }), {
    toolCallId: "act-1",
    input: actionInput,
  });
  const actionFrame = {
    type: "presentation",
    sessionId: id,
    runId: id,
    toolCallId: "act-1",
    target: { kind: "page_action", operation: "list.delete", rowKey: "row-1", input: { reason: "cleanup" } },
  };
  assert.deepEqual(presentationFrameSchema.parse(actionFrame), actionFrame);

  const selected = {
    known: true,
    observedAt: "2026-11-23T14:00:00Z",
    placement: "side",
    target: { kind: "page", url: address, label: "Tasks", selection: [] },
    load: { status: "ready" },
  };
  const filledReceipt = {
    connectionId: id,
    toolCallId: "fill-1",
    result: {
      status: "filled",
      reason: "form_updated",
      member: "form",
      filledFields: ["/name"],
      rejectedFields: [{ path: "/id", reason: "read_only", message: "Field /id is read-only." }],
      current: selected,
    },
  };
  assert.deepEqual(presentationReceiptSchema.parse(filledReceipt), filledReceipt);

  const awaitingReceipt = {
    connectionId: id,
    toolCallId: "act-1",
    result: {
      status: "awaiting_confirmation",
      reason: "confirmation_required",
      operation: "form.save",
      intentId: id,
      questionId: id,
      label: "Save",
      current: selected,
    },
  };
  assert.deepEqual(presentationReceiptSchema.parse(awaitingReceipt), awaitingReceipt);

  const missingWithIntent = {
    status: "unknown",
    reason: "receipt_missing",
    intentId: id,
    current: { known: false, reason: "receipt_missing" },
  };
  assert.deepEqual(presentationResultSchema.parse(missingWithIntent), missingWithIntent);

  const outcomeUnknownReceipt = {
    connectionId: id,
    toolCallId: "act-unknown",
    result: {
      status: "unknown",
      reason: "outcome_unknown",
      operation: "batch.updateStatus",
      intentId: id,
      outcome: { kind: "unknown", message: "Owner connection closed before answer." },
      current: selected,
      error: { code: "ACTION_OUTCOME_UNKNOWN", message: "Owner connection closed before answer." },
    },
  };
  assert.deepEqual(presentationReceiptSchema.parse(outcomeUnknownReceipt), outcomeUnknownReceipt);
  assert.deepEqual(presentationResultSchema.parse(outcomeUnknownReceipt.result), outcomeUnknownReceipt.result);

  // LLM tool requests must NOT accept manual expected* binding fields; the platform injects them on PresentationFrame.
  assert.throws(() => fillFormRequestSchema.parse({
    mode: "fill_form",
    member: "form",
    values: { "/name": "Scoped" },
    expectedPageInstanceId: "page-1",
  }));
  assert.throws(() => pageActionRequestSchema.parse({
    mode: "page_action",
    operation: "list.batchDelete",
    expectedTarget: { kind: "draft", objectType: "platform:Trigger" },
    expectedCheckedKeys: ["platform:Trigger:task-1"],
  }));

  const boundFillFrame = {
    type: "presentation",
    sessionId: id,
    runId: id,
    toolCallId: "fill-bound",
    target: {
      kind: "fill_form",
      member: "form",
      memberPath: ["detail"],
      values: { "/name": "Scoped" },
      expectedPageInstanceId: "page-1",
      expectedPanelInstanceId: "panel-1",
      expectedMemberInstanceId: "nested-1",
      expectedFormInstanceId: "form-1",
      expectedTarget: { kind: "object", objectType: "platform:Trigger", primaryKey: "task-1" },
      expectedDashboardId: "dash-1",
      expectedCardId: "card-1",
    },
  };
  assert.deepEqual(presentationFrameSchema.parse(boundFillFrame), boundFillFrame);

  const boundActionFrame = {
    type: "presentation",
    sessionId: id,
    runId: id,
    toolCallId: "action-bound",
    target: {
      kind: "page_action",
      operation: "list.batchDelete",
      rowKey: "platform:Trigger:task-1",
      expectedPageInstanceId: "page-1",
      expectedPanelInstanceId: "panel-1",
      expectedMemberInstanceId: "nested-1",
      expectedEntryInstanceId: "entry-1",
      expectedTarget: { kind: "draft", objectType: "platform:Trigger" },
      expectedCheckedKeys: ["platform:Trigger:task-1", "platform:Trigger:task-2"],
      expectedDashboardId: "dash-1",
      expectedCardId: "card-1",
    },
  };
  assert.deepEqual(presentationFrameSchema.parse(boundActionFrame), boundActionFrame);

  const selectedWithBinding = {
    known: true,
    observedAt: "2026-11-23T14:00:00Z",
    placement: "side",
    target: {
      kind: "page",
      url: address,
      label: "Tasks",
      selection: [],
      pageInstanceId: "page-1",
      panelInstanceId: "panel-1",
      memberInstances: { detail: "nested-1" },
      entryInstances: { "list.batchDelete": "entry-1" },
      checkedKeys: { checked: ["platform:Trigger:task-1"] },
      dashboardId: "dash-1",
      cardId: "card-1",
    },
    load: { status: "ready" },
  };
  const staleFillReceipt = {
    connectionId: id,
    toolCallId: "fill-2",
    result: {
      status: "not_filled",
      reason: "stale",
      member: "form",
      current: selectedWithBinding,
    },
  };
  assert.deepEqual(presentationReceiptSchema.parse(staleFillReceipt), staleFillReceipt);

  const partialReceipt = {
    connectionId: id,
    toolCallId: "action-partial",
    result: {
      status: "partially_executed",
      reason: "partial_completion",
      operation: "form.save",
      intentId: id,
      savedFields: ["/name"],
      outcome: { kind: "refusal", code: "PROTECTED_FIELD", message: "Protected field rejected.", savedFields: { "/name": "Updated" } },
      current: selectedWithBinding,
      error: { code: "PROTECTED_FIELD", message: "Protected field rejected." },
    },
  };
  assert.deepEqual(presentationReceiptSchema.parse(partialReceipt), partialReceipt);
});

test("shared panel operation classifier separates executed, failed (preserving code), partial, and unknown", () => {
  const executed = classifyPanelOperationOutcome({ kind: "success", data: {}, message: "Done" }, "intent-1");
  assert.equal(executed.kind, "executed");

  const refusedTaskRunning = classifyPanelOperationDispatch(
    {
      kind: "dispatched",
      intentId: "intent-2",
      outcome: { kind: "refusal", code: "TASK_RUNNING", message: "Task is already running." },
    },
  );
  assert.equal(refusedTaskRunning.kind, "failed");
  assert.equal(refusedTaskRunning.code, "TASK_RUNNING");

  const notDispatched = classifyPanelOperationDispatch({
    kind: "not-dispatched",
    intentId: "intent-3",
    code: "FORM_CONFIRMATION_STALE",
    message: "Form changed.",
  });
  assert.equal(notDispatched.kind, "failed");
  assert.equal(notDispatched.code, "FORM_CONFIRMATION_STALE");

  const partialRefusal = classifyPanelOperationOutcome(
    {
      kind: "refusal",
      code: "PARTIAL_REJECTED",
      message: "Some fields could not be saved.",
      savedFields: { "/name": "New" },
    },
    "intent-4",
  );
  assert.equal(partialRefusal.kind, "partial");
  assert.equal(partialRefusal.code, "PARTIAL_REJECTED");
  assert.deepEqual(partialRefusal.savedFields, ["/name"]);

  const partialBatch = classifyPanelOperationOutcome(
    {
      kind: "batch",
      items: [
        { target: { objectType: "platform:Trigger", primaryKey: "t1" }, outcome: { kind: "success", data: {} } },
        { target: { objectType: "platform:Trigger", primaryKey: "t2" }, outcome: { kind: "refusal", code: "TASK_RUNNING", message: "Busy" } },
      ],
    },
    "intent-5",
  );
  assert.equal(partialBatch.kind, "partial");
  assert.equal(partialBatch.code, "TASK_RUNNING");

  const unknownSingle = classifyPanelOperationOutcome(null, "intent-6");
  assert.equal(unknownSingle.kind, "unknown");

  const unknownBatch = classifyPanelOperationOutcome(
    {
      kind: "batch",
      items: [
        { target: { objectType: "platform:Trigger", primaryKey: "t1" }, outcome: { kind: "success", data: {} } },
        { target: { objectType: "platform:Trigger", primaryKey: "t2" }, outcome: { kind: "unknown", message: "Timed out" } },
      ],
    },
    "intent-7",
  );
  assert.equal(unknownBatch.kind, "unknown");
});

test("compactFormSnapshot diffs nested paths, elides verbatim fill_form values, separates clear vs remove, and truncates large values", () => {
  const before = {
    member: "form",
    formInstanceId: "form-1",
    target: { kind: "draft" as const, objectType: "platform:MetricView" },
    dirty: false,
    values: {
      name: "Old",
      description: "Keep me",
      function: {
        name: "old_fn",
        returnType: "scalar",
        files: { "main.py": "x".repeat(4000) },
      },
      obsoleteFlag: true,
    },
  };
  const after = {
    member: "form",
    formInstanceId: "form-1",
    target: { kind: "draft" as const, objectType: "platform:MetricView" },
    dirty: true,
    dirtyFields: ["/function/name", "/function/returnType", "/description"],
    values: {
      name: "Old",
      description: "",
      function: {
        name: "calc_revenue",
        returnType: "table",
        files: { "main.py": "x".repeat(4000) },
      },
    },
  };

  // fill_form: /function/name landed verbatim -> omitted from changedFields; linked /function/returnType & cleared /description stay; removed /obsoleteFlag goes to removedFields; unchanged /function/files omitted.
  const fillCompact = compactFormSnapshot(before, after, {
    requestedValues: { "/function/name": "calc_revenue" },
    filledFields: ["/function/name"],
  });
  assert.deepEqual(fillCompact.changedFields, {
    "/description": "",
    "/function/returnType": "table",
  });
  assert.deepEqual(fillCompact.removedFields, ["/obsoleteFlag"]);
  assert.equal("values" in fillCompact, false);
  assert.equal("save" in fillCompact, false);
  assert.equal(fillCompact.truncatedFields, undefined);

  // Normalized fill_form value (requested lowercase, owner uppercased) IS reported in changedFields.
  const normalizedCompact = compactFormSnapshot(before, after, {
    requestedValues: { "/function/name": "CALC_REVENUE" },
    filledFields: ["/function/name"],
  });
  assert.equal(normalizedCompact.changedFields?.["/function/name"], "calc_revenue");

  // Newly opened / target-switched form (no matching before) sets valuesOmitted: true and omits full values.
  const newlyOpened = compactFormSnapshot(null, after);
  assert.equal(newlyOpened.valuesOmitted, true);
  assert.equal(newlyOpened.changedFields, undefined);

  // Single field > COMPACT_FORM_FIELD_MAX_CHARS (512) and cumulative > COMPACT_FORM_TOTAL_MAX_CHARS (2048) move to truncatedFields.
  const oversizedString = "A".repeat(COMPACT_FORM_FIELD_MAX_CHARS + 50);
  const mediumFields: Record<string, string> = {};
  for (let i = 0; i < 8; i += 1) {
    mediumFields[`field${i}`] = String(i).repeat(350);
  }
  const truncatedCompact = compactFormSnapshot(
    { member: "form", formInstanceId: "form-1", dirty: false, values: {} },
    {
      member: "form",
      formInstanceId: "form-1",
      dirty: true,
      values: {
        small: "ok",
        bigText: oversizedString,
        ...mediumFields,
      },
    },
  );
  assert.equal(truncatedCompact.changedFields?.["/small"], "ok");
  assert.equal(truncatedCompact.changedFields?.["/bigText"], undefined);
  assert.ok(JSON.stringify(truncatedCompact.changedFields ?? {}).length <= COMPACT_FORM_TOTAL_MAX_CHARS);
  const bigEntry = truncatedCompact.truncatedFields?.find((item) => item.path === "/bigText");
  assert.deepEqual(bigEntry, {
    path: "/bigText",
    type: "string",
    size: oversizedString.length,
    preview: oversizedString.slice(0, COMPACT_FORM_PREVIEW_MAX_CHARS),
  });
  assert.ok((truncatedCompact.truncatedFields?.length ?? 0) >= 2);
});

test("compactFormSnapshot never leaks secret values into changedFields or truncatedFields even when an adapter fails to redact them", () => {
  const leakedSecret = "sk-live-super-secret-" + "9".repeat(700);
  const before = {
    member: "form",
    formInstanceId: "form-secret",
    dirty: false,
    values: { name: "Conn", auth: { apiKey: "old-secret-value" } },
    secretFields: { "/auth/apiKey": true },
  };
  const after = {
    member: "form",
    formInstanceId: "form-secret",
    dirty: true,
    dirtyFields: ["/auth/apiKey", "/name"],
    values: { name: "Conn2", auth: { apiKey: leakedSecret } },
    secretFields: { "/auth/apiKey": true },
  };
  const compact = compactFormSnapshot(before, after);
  const serialized = JSON.stringify(compact);
  assert.equal(serialized.includes("sk-live-super-secret"), false);
  assert.equal(serialized.includes("old-secret-value"), false);
  assert.deepEqual(compact.changedSecretFields, ["/auth/apiKey"]);
  assert.deepEqual(compact.changedFields, { "/name": "Conn2" });
  assert.equal(compact.truncatedFields, undefined);
});

test("stripInternalPresentationBinding strips internal tokens from operation receipts while keeping observe_display full shape", () => {
  const fullTarget = {
    kind: "page" as const,
    url: address,
    label: "Tasks",
    selection: [],
    pageInstanceId: "page-1",
    panelInstanceId: "panel-1",
    memberInstances: { detail: "m-1" },
    entryInstances: { "form.save": "e-1" },
    formRevisions: { form: "f-1:3" },
    forms: [
      {
        member: "form",
        formInstanceId: "f-1",
        dirty: true,
        dirtyFields: ["/name"],
        values: { name: "Alice" },
      },
    ],
  };
  const observed = stripInternalPresentationBinding({
    status: "observed",
    reason: "current_display",
    current: {
      known: true,
      observedAt: "2026-12-02T10:00:00Z",
      placement: "side",
      target: fullTarget,
      load: { status: "ready" },
    },
  });
  assert.equal(observed.current.known, true);
  assert.equal(observed.current.target?.kind, "page");
  assert.equal("formRevisions" in observed.current.target, false);
  assert.equal(observed.current.target.pageInstanceId, "page-1");
  assert.deepEqual(observed.current.target.forms?.[0]?.values, { name: "Alice" });

  const compactCurrent = compactDisplaySnapshot(null, {
    known: true,
    observedAt: "2026-12-02T10:00:00Z",
    placement: "side",
    target: fullTarget,
    load: { status: "ready" },
  });
  const filled = stripInternalPresentationBinding({
    status: "filled",
    reason: "form_updated",
    member: "form",
    filledFields: ["/name"],
    current: compactCurrent,
  });
  assert.equal(presentationResultSchema.safeParse(filled).success, true);
  assert.equal(filled.current.target.kind, "page");
  assert.equal("pageInstanceId" in filled.current.target, false);
  assert.equal("panelInstanceId" in filled.current.target, false);
  assert.equal("memberInstances" in filled.current.target, false);
  assert.equal("entryInstances" in filled.current.target, false);
  assert.equal("formRevisions" in filled.current.target, false);
  assert.equal("formInstanceId" in (filled.current.target.forms?.[0] ?? {}), false);
  assert.equal("values" in (filled.current.target.forms?.[0] ?? {}), false);
  assert.equal(filled.current.target.forms?.[0]?.valuesOmitted, true);

  // detectFormRevisionDrift distinguishes external edits vs replaced forms.
  assert.equal(detectFormRevisionDrift({ form: "f-1:3" }, { form: "f-1:3" }), null);
  assert.equal(detectFormRevisionDrift({ form: "f-1:3" }, { form: "f-1:4" })?.reason, "form_modified_externally");
  assert.equal(detectFormRevisionDrift({ form: "f-1:3" }, { form: "f-2:1" })?.reason, "form_replaced");
  assert.equal(detectFormRevisionDrift({ form: "f-1:3" }, {})?.reason, "form_replaced");
});

