import pg from "pg";
import { randomUUID } from "node:crypto";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { readStoredPanelOperationIntent, type PanelHumanOperationIntent } from "@ontomato/contracts/panel-agent";
import { closePostgres } from "../../../infrastructure/postgres";
import { panelOperationStore } from "../../product-panels/operation-store";

const testUrl = process.env.GEWU_TEST_DATABASE_URL?.trim() || "";
const schema = `gewu_r2r2_${randomUUID().replaceAll("-", "")}`;
if (testUrl) {
  process.env.DATABASE_URL = testUrl;
  process.env.PG_SCHEMA = schema;
}

let admin: pg.Pool | undefined;
const owner = { domainId: "fixture-domain", userId: "fixture-user" };
const ontologyId = 9;
const payload = { objects: [{ class_name: "DocUnsettled", name_zh: "未结算文档概念" }] };
const guard = {
  ontologyId, action: "batch_write", effectPayload: payload,
  supersedeReason: { code: "GEWU_WRITE_SUPERSEDED", message: "superseded" },
};
const resolution = {
  code: "GEWU_WRITE_NOT_APPLIED_VERIFIED" as const, method: "trusted-ontology-readback" as const,
  verifiedAt: "2026-01-01T00:00:00.000Z", verifiedBy: owner.userId, effectDigest: "c".repeat(64),
  target: { projectId: 7, ontologyId, action: "batch_write" },
  evidence: { status: "published", version: "v1.0", objectCount: 1, attributeCount: 0,
    relationshipCount: 0, expectedKeyCount: 1, matchedKeyCount: 0 as const },
};

function intent(id: number, options: {
  session?: string; run?: string; ontology?: number; dispatched?: boolean;
  outcome?: PanelHumanOperationIntent["outcome"]; writeResolution?: PanelHumanOperationIntent["writeResolution"];
} = {}): PanelHumanOperationIntent {
  const session = options.session ?? "00000000-0000-4000-8000-000000000001";
  const run = options.run ?? "00000000-0000-4000-8000-000000000002";
  const targetOntology = options.ontology ?? ontologyId;
  return {
    intentId: `00000000-0000-4000-8000-${String(id).padStart(12, "0")}`,
    use: { applicationId: "app-datagov-workbench", useId: "datagov-workbench-main" },
    panelId: "P-gewu", projectionId: "builtin-product-gewu-modeling-session", binding: null,
    initiator: owner,
    dispatched: options.dispatched ?? false,
    outcome: options.outcome ?? null,
    ...(options.writeResolution ? { writeResolution: options.writeResolution } : {}),
    operation: {
      id: "modeling.gewu_writeOntology", handlerRef: "gewu.writeOntology", label: "写本体", target: { source: "none" },
      inputSchema: { type: "object" }, batch: false, kind: "action", effect: "write", slot: "modeling",
      resultSchema: { type: "object" },
    },
    source: { kind: "agent-page", sessionId: session, runId: run, toolCallId: `call-${id}`,
      autoMode: false, questionId: null },
    confirmation: { kind: "none" },
    call: { target: null, input: { args: [targetOntology, session, { action: "batch_write", payload }] } },
  } as PanelHumanOperationIntent;
}

async function seed(value: PanelHumanOperationIntent) {
  await admin!.query(`INSERT INTO "${schema}".panel_operation_intents
    (domain_id,id,owner_id,question_id,intent) VALUES($1,$2,$3,$4,$5)`,
    [owner.domainId, value.intentId, owner.userId, null, value]);
}

describe("operation-store integration fixture", () => {
  it("parses every seeded intent through the real stored-intent schema", () => {
    for (const value of [intent(1), intent(2, { dispatched: true, outcome: { kind: "unknown", message: "lost reply" } }),
      intent(3, { dispatched: true, outcome: { kind: "refusal", code: "REFUSED", message: "not written" } }),
      intent(4, { dispatched: true, outcome: null }), intent(5, { writeResolution: resolution })]) {
      expect(readStoredPanelOperationIntent(value)).toMatchObject({kind: "current", intent: {intentId: value.intentId}});
    }
  });
});

const suite = describe.skipIf(!testUrl);
suite("operation-store real PostgreSQL guard SQL", () => {
  beforeAll(async () => {
    await closePostgres().catch(() => undefined);
    process.env.DATABASE_URL = testUrl;
    process.env.PG_SCHEMA = schema;
    admin = new pg.Pool({ connectionString: testUrl });
    await admin.query(`CREATE SCHEMA "${schema}"`);
    await admin.query(`CREATE TABLE "${schema}".panel_operation_intents (
      domain_id text NOT NULL, id uuid NOT NULL, owner_id text NOT NULL, question_id uuid,
      intent jsonb NOT NULL, PRIMARY KEY(domain_id,id), UNIQUE(domain_id,question_id))`);
  });

  beforeEach(async () => {
    await admin!.query(`TRUNCATE TABLE "${schema}".panel_operation_intents`);
  });

  afterAll(async () => {
    await closePostgres().catch(() => undefined);
    await admin?.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await admin?.end();
  });

  it("uses integer JSONB indexes and ignores session while matching the same target/effect", async () => {
    const old = intent(1, { dispatched: true, outcome: { kind: "unknown", message: "lost reply" } });
    await seed(old);
    const blocked = await panelOperationStore.insertGuardedGewuWrite(owner,
      intent(2, { session: "00000000-0000-4000-8000-000000000003", run: "00000000-0000-4000-8000-000000000004" }), guard);
    expect(blocked).toMatchObject({ kind: "blocked", intentId: old.intentId, state: "unknown" });
  });

  it("does not cross-block a different ontology and does not block settled refusal or undispatched rows", async () => {
    await seed(intent(1, { dispatched: true, outcome: { kind: "refusal", code: "REFUSED", message: "not written" } }));
    await seed(intent(2, { dispatched: true, outcome: { kind: "unknown", message: "lost reply" }, ontology: 8 }));
    expect(await panelOperationStore.insertGuardedGewuWrite(owner, intent(3), guard)).toMatchObject({ kind: "inserted" });
    await admin!.query(`TRUNCATE TABLE "${schema}".panel_operation_intents`);
    await seed(intent(4, { dispatched: false }));
    const reused = await panelOperationStore.insertGuardedGewuWrite(owner, intent(5), guard);
    expect(reused).toMatchObject({ kind: "existing", intent: { intentId: intent(4).intentId } });
    expect((await admin!.query(`SELECT count(*)::int AS count FROM "${schema}".panel_operation_intents`)).rows[0].count).toBe(1);

    await admin!.query(`TRUNCATE TABLE "${schema}".panel_operation_intents`);
    await seed(intent(6, { dispatched: false }));
    const replacement = await panelOperationStore.insertGuardedGewuWrite(owner,
      intent(7, { session: "00000000-0000-4000-8000-000000000009", run: "00000000-0000-4000-8000-000000000010" }), guard);
    expect(replacement).toMatchObject({ kind: "inserted", intent: { intentId: intent(7).intentId } });
    const old = await admin!.query(`SELECT intent FROM "${schema}".panel_operation_intents WHERE id=$1`, [intent(6).intentId]);
    expect(old.rows[0].intent.invalidated?.code).toBe("GEWU_WRITE_SUPERSEDED");
    expect((await admin!.query(`SELECT count(*)::int AS count FROM "${schema}".panel_operation_intents WHERE intent->>'invalidated' IS NULL`)).rows[0].count).toBe(1);
  });

  it("blocks outcome=null in-flight rows and refuses to record a resolution for them", async () => {
    const inFlight = intent(1, { dispatched: true, outcome: null });
    await seed(inFlight);
    expect(await panelOperationStore.insertGuardedGewuWrite(owner, intent(2), guard))
      .toMatchObject({ kind: "blocked", intentId: inFlight.intentId, state: "in-flight" });
    expect(await panelOperationStore.recordWriteResolution(owner, inFlight.intentId, resolution)).toBe(false);
  });

  it("serializes concurrent inserts and allows a terminal unknown only after a recorded resolution", async () => {
    const [first, second] = await Promise.all([
      panelOperationStore.insertGuardedGewuWrite(owner, intent(1), guard),
      panelOperationStore.insertGuardedGewuWrite(owner, intent(2), guard),
    ]);
    expect([first.kind, second.kind].sort()).toEqual(["existing", "inserted"]);
    const active = await admin!.query(`SELECT id,intent FROM "${schema}".panel_operation_intents WHERE intent->>'invalidated' IS NULL`);
    expect(active.rows).toHaveLength(1);
    expect([first, second].find(result => result.kind === "existing")?.intent.intentId).toBe(active.rows[0].id);
    await admin!.query(`TRUNCATE TABLE "${schema}".panel_operation_intents`);
    const unknown = intent(3, { dispatched: true, outcome: { kind: "unknown", message: "lost reply" } });
    await seed(unknown);
    expect(await panelOperationStore.recordWriteResolution(owner, unknown.intentId, resolution)).toBe(true);
    expect(await panelOperationStore.recordWriteResolution(owner, unknown.intentId, resolution)).toBe(false);
    expect(await panelOperationStore.insertGuardedGewuWrite(owner, intent(4), guard)).toMatchObject({ kind: "inserted" });
  });
});
