import assert from "node:assert/strict";
import { test } from "vitest";
import { PRAXIS_READER_VIEWS } from "../src/domain-provisioner.js";

test("reader role grants every public Praxis ledger view and no internal tables", () => {
  assert.deepEqual(PRAXIS_READER_VIEWS, [
    "workflow_run",
    "workflow_case",
    "step_run",
    "node_instance",
    "node_transition",
    "work_item",
    "artifact",
    "approval_decision",
    "model_decision",
    "context_assembly",
    "assignment_request",
    "agent_execution_request",
    "agent_mailbox_item",
  ]);
  assert.ok(PRAXIS_READER_VIEWS.every((view) => !view.startsWith("_")));
});
