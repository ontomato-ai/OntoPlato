import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { afterEach, expect, it, vi } from "vitest";
import type { PanelOperationHost } from "../../product-panels/server-operations";
import { panelOperationStore } from "../../product-panels/operation-store";
import { gewuOperations, invokeGeWu } from "../operations";

vi.mock("../../../infrastructure/data-engine-postgres", () => ({ getDataEnginePool: () => { throw Error("fixture only"); } }));
vi.mock("../../data-sync/governance-session", () => ({
  governanceApiBase: () => "https://fixture.invalid",
  governanceSession: async () => ({ projectId: 7, accessToken: "fixture" }),
}));

const actor = { owner: { domainId: "d", userId: "u" }, credentials: {} };
const host = { initiator: actor, executor: actor } as PanelOperationHost;
const writer = gewuOperations.find(op => op.handlerRef === "gewu.writeOntology")!;
const root = new URL("../../../../../../", import.meta.url);
const env = { ONTOMATO_SESSION_ID: "s", ONTOMATO_RUN_ID: "r", ONTOMATO_EXECUTION_CALLBACK: "fixture",
  ONTOMATO_WORKBENCH_URL: "https://fixture.invalid/sessions/s/business/workbench" };
const cli = () => import(/* @vite-ignore */ fileURLToPath(new URL("skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs", root)).replaceAll("\\", "/"));
function confirmed(input: unknown, effect: string) {
  return { use: { applicationId: "app-datagov-workbench", useId: "datagov-workbench-main" },
    projectionId: "builtin-product-gewu-modeling-session", dispatched: true, invalidated: false, intentId: "i", operation: { handlerRef: "gewu.writeOntology" },
    source: { kind: "agent-page", autoMode: false, runId: "r", sessionId: "s", questionId: "q", confirmedBy: "u" },
    initiator: actor.owner, call: { target: null, input }, confirmation: { kind: "impact" }, basis: { project: 7, effect } };
}

afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.restoreAllMocks(); });

it("rejects auto mode, cancellation, unclaimed, stale or forged structure calls before transport", async () => {
  vi.stubEnv("DATAGOV_ASSERTION_SECRET", "fixture");
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const effect = "a".repeat(64);
  const payload = { operations: [{ op: "delete_entity", entity_key: "old" }], expected_effect: effect };
  const input = { args: [9, "s", { action: "apply_operations", payload }] };
  const intent = confirmed(input, effect);
  const get = vi.spyOn(panelOperationStore, "get");
  for (const override of [{ use: { applicationId: "another" } }, { dispatched: false }, { invalidated: true }, { outcome: { kind: "success" } },
    { initiator: { ...actor.owner, domainId: "another" } }, { call: { input: { args: [] } } },
    { basis: { project: 8, effect } }, { source: { kind: "human" } },
    ...[{ autoMode: true }, { questionId: null }, { confirmedBy: "other" }, { sessionId: "other" }]
      .map(s => ({ source: { ...intent.source, ...s } }))]) {
    get.mockResolvedValueOnce({ kind: "current", intent: { ...intent, ...override } } as never);
    await expect(invokeGeWu(host, "writeOntology", input, "i", intent.basis)).rejects.toThrow();
  }
  const pretend = { args: [9, "s", { action: "apply_operations", payload: { ...payload, user_confirmed: true } }] };
  await expect(invokeGeWu(host, "writeOntology", pretend, "i", intent.basis)).rejects.toThrow();
  expect(fetch).not.toHaveBeenCalled();
});

it("does not retry an unverified dispatch or accept a changed preview", async () => {
  if (writer.effect !== "write") throw Error("missing writer");
  vi.stubEnv("DATAGOV_ASSERTION_SECRET", "fixture");
  const effect = "a".repeat(64);
  const input = { args: [9, "s", { action: "apply_operations", payload: {
    operations: [{ op: "delete_entity", entity_key: "old" }], expected_effect: effect,
  } }] };
  const totals = { entity: 4, attribute: 2, relationship: 0, domain: 1, mapping: 0 };
  const impact = { before: totals, net: { ...totals, entity: -1 }, after: { ...totals, entity: 3 },
    explicit_deletes: ["entity:old"], cascade_already_explicit: [], rewired: [], added: [], changed: [],
    moved: [], migrated: [], merged: {}, relabeled: [], identity_replacements: {} };
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ data: { project_id: 7, ontology_id: 9, version: "v1",
    outcome: "previewed", effect: "b".repeat(64), impact } })).mockResolvedValueOnce(Response.json({ data: {
    success: true, project_id: 7, ontology_id: 9, action: "apply_operations", outcome: "applied",
    effect, impact, change_set_id: 1, readback: totals,
  } }));
  vi.stubGlobal("fetch", fetch);
  await expect(writer.inspectImpact!.inspect(host, [{ target: null, input }])).rejects.toThrow("重新预览");
  expect(fetch).toHaveBeenCalledOnce();
  const intent = confirmed(input, effect);
  vi.spyOn(panelOperationStore, "get").mockResolvedValueOnce({ kind: "current", intent } as never);
  await expect(invokeGeWu(host, "writeOntology", input, "i", intent.basis)).rejects.toThrow("勿重发");
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("keeps all five non-plan actions and refuses a model's deletion markers", async () => {
  if (writer.effect !== "write" || !writer.prepareCall) throw Error("missing writer");
  for (const action of ["batch_write", "entities", "attributes", "relationships", "domains"]) {
    const collection = action === "batch_write" ? "objects" : action;
    const prepare = (item: object) => writer.prepareCall!(host, { target: null,
      input: { args: [9, "s", { action, payload: { [collection]: [item] } }] } },
    { agentRun: { sessionId: "s", runId: "r", toolCallId: "fixture" } });
    await expect(prepare({ name_zh: "示例" })).resolves.toBeDefined();
    await expect(prepare({ name_zh: "示例", _delete: true })).rejects.toThrow();
  }
});

it("never dispatches a plan under automatic confirmation", async () => {
  const { execute } = await cli();
  const request = vi.fn(async (url: string) => Response.json(url.endsWith("/read")
    ? { kind: "json", value: { projectId: 7, ontologyId: 9, sources: [] } }
    : { operationId: "modeling.gewu_writeOntology", intentId: "i", autoMode: true }));
  await expect(execute("write", { ontologyId: 9, action: "apply_operations", payload: {
    operations: [{ op: "delete_entity", entity_key: "old" }], expected_effect: "a".repeat(64),
  } }, env, request)).rejects.toThrow("EXPLICIT_PLATFORM_CONFIRMATION_REQUIRED");
  expect(request).toHaveBeenCalledTimes(2);
});

// Only the callback, platform store, transport and user identity are fixtures. The CLI, operation,
// signatures, route models, transaction, rule compiler and snapshot exporter run their production code.
it.skipIf(!process.env.GEWU_FIXTURE_PYTHON)("returns real DataGov refusal categories through the native controlled read without preparing or writing", async () => {
  for (const category of ["identity_mismatch","physical_relationship"]) {
    const backend=fileURLToPath(new URL("services/data-gov-api/backend/",root));
    const child=spawn(process.env.GEWU_FIXTURE_PYTHON!,["-B","-X","utf8","tests/test_gewu_structure.py"],{
      cwd:backend,env:{...process.env,PYTHONPATH:[backend,process.env.GEWU_FIXTURE_PATH].filter(Boolean)
        .join(process.platform === "win32" ? ";" : ":")},stdio:["pipe","pipe","inherit"],windowsHide:true,
    });
    const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
    async function rpc(path:string,body:unknown={}) {
      child.stdin.write(JSON.stringify([path,body]) + "\n");
      const line=await lines.next();
      if(line.done) throw Error("synthetic DataGov stopped");
      return JSON.parse(line.value);
    }
    try {
      const operations=await rpc("blocked-setup",{category});
      const before=await rpc("state");
      let intentCount=0,writeCount=0;
      vi.stubGlobal("fetch",async (url:URL,options:RequestInit) => {
        expect(url.hostname).toBe("fixture.invalid");
        const path=url.pathname.split("/").at(-1)!;
        if(path === "write-ontology") writeCount++;
        expect(path).toBe("structure-impact");
        return Response.json({data:await rpc(path,JSON.parse(String(options.body)))});
      });
      const request=async (url:string,options:RequestInit) => {
        if(!url.endsWith("/read")) {intentCount++;throw Error("unexpected intent");}
        const body=JSON.parse(String(options.body));
        const name=body.operationId.split("gewu_")[1];
        return Response.json({kind:"json",value:name === "sourceOverview"
          ? {projectId:7,ontologyId:9,sources:[]} : await invokeGeWu(host,name,body.call.input)});
      };
      const {execute}=await cli();
      const result=await execute("structure-preview",{ontologyId:9,operations},env,request);
      expect(result).toMatchObject({status:"blocked",zeroWrites:true,confirmationCreated:false,
        blockers:[{category,targets:expect.any(Array),next:expect.any(String)}]});
      expect(result.blockers[0].targets.length).toBeGreaterThan(0);
      expect(await rpc("state")).toEqual(before);
      expect({intentCount,writeCount}).toEqual({intentCount:0,writeCount:0});
    } finally {child.stdin.end();}
  }
},60000);

it.skipIf(!process.env.GEWU_FIXTURE_PYTHON)("joins native CLI and Workbench with the in-memory DataGov draft", async () => {
  vi.stubEnv("DATAGOV_ASSERTION_SECRET", "fixture");
  const backend = fileURLToPath(new URL("services/data-gov-api/backend/", root));
  const child = spawn(process.env.GEWU_FIXTURE_PYTHON!, ["-B", "-X", "utf8", "tests/test_gewu_structure.py"], {
    cwd: backend, env: { ...process.env, PYTHONPATH: [backend, process.env.GEWU_FIXTURE_PATH].filter(Boolean)
      .join(process.platform === "win32" ? ";" : ":"), DATABASE_URL: "postgresql+asyncpg://invalid/fixture" },
    stdio: ["pipe", "pipe", "inherit"], windowsHide: true,
  });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  async function rpc(path: string, body: unknown = {}) {
    child.stdin.write(JSON.stringify([path, body]) + "\n");
    const line = await lines.next();
    if (line.done) throw Error("fixture stopped");
    return JSON.parse(line.value);
  }
  try {
    const operations = await rpc("plan");
    const { execute } = await cli();
    let writes = 0;
    vi.stubGlobal("fetch", async (url: URL, opts: RequestInit) => {
      expect(url.searchParams.get("project_id")).toBe("7");
      const path = url.pathname.split("/").at(-1)!;
      if (path === "write-ontology") writes++;
      return Response.json({ data: await rpc(path, JSON.parse(String(opts.body ?? "{}"))) });
    });
    let dispatch: (() => Promise<unknown>) | undefined;
    async function callback(url: string, opts: RequestInit) {
      const { operationId, call, agentRun, applicationId } = JSON.parse(String(opts.body));
      expect(applicationId).toBe("app-datagov-workbench");
      const name = operationId.split("gewu_")[1];
      if (url.endsWith("/read")) return Response.json({ kind: "json", value: name === "sourceOverview"
        ? { projectId: 7, ontologyId: 9, sources: [] } : await invokeGeWu(host, name, call.input) });
      if (!url.endsWith("/intents") || writer.effect !== "write" || name !== "writeOntology") throw Error("unexpected call");
      const prepared = await writer.prepareCall!(host, call, { agentRun });
      const impact = await writer.inspectImpact!.inspect(host, [prepared]);
      const described = await writer.describeConfirmation!(host, prepared);
      expect(described?.summary).toContain("17→10");
      expect(described?.summary).toContain("map_channel");
      const intent = confirmed(call.input, call.input.args[2].payload.expected_effect);
      expect(impact?.basis).toEqual(intent.basis);
      dispatch = () => {
        vi.spyOn(panelOperationStore, "get").mockResolvedValueOnce({ kind: "current", intent } as never);
        const run = writer.execute as (host: PanelOperationHost, target: null, input: Record<string, unknown>,
          id: string, basis: typeof intent.basis) => Promise<unknown>;
        return run(host, null, prepared.input, "i", intent.basis);
      };
      return Response.json({ intentId: "i", operationId, questionId: "q", autoMode: false });
    }
    const preview = await execute("structure-preview", { ontologyId: 9, operations }, env, callback);
    const result = await execute("write", { ontologyId: 9, action: "apply_operations",
      payload: { operations, expected_effect: preview.expected_effect } }, env, callback);
    expect(result.status).toBe("pending_confirmation");
    expect(writes).toBe(0);
    expect(await dispatch!()).toMatchObject({ kind: "success", data: { result: { readback: preview.impact.after } } });
    const { model } = await execute("model", {}, env, callback);
    const { mappings } = await execute("mappings", {}, env, callback);
    expect(model.classes).toHaveLength(10);
    expect(Object.keys(preview.impact.identity_replacements)).toHaveLength(7);
    expect(preview.impact.before).toMatchObject({ entity: 17, relationship: 14, mapping: 24 });
    expect(preview.impact.rewired).toHaveLength(4);
    expect(preview.impact.after.relationship).toBe(preview.impact.before.relationship + preview.impact.net.relationship);
    expect(model.relationships).toHaveLength(preview.impact.after.relationship);
    expect(model.relationships).toContainEqual(expect.objectContaining({ relationship_key: "places", from_class: "member", to_class: "sale" }));
    expect(mappings.mapping_definitions).toContainEqual(expect.objectContaining({ id: "map_channel",
      target: expect.objectContaining({ class_name: "shop", attribute_name: "channel_ref" }) }));
    expect(mappings.mapping_definitions).toHaveLength(preview.impact.before.mapping);
    expect(writes).toBe(1);
  } finally { child.stdin.end(); }
}, 60000);
