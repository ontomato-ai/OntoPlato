import { randomBytes, randomUUID } from "node:crypto";
import express from "express";
import { once } from "node:events";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { GEWU_ENTRY, modelingOperation, agentOperation, modelingCapabilities, registeredModelingOperation } from "../../../services/gewu/definition";
import { createGewuModelingRouter } from "../gewu-modeling";
import { dispatchModeling } from "../../../services/gewu/dispatch";

const source = { operation: "manual_modeling_draft", project_id: 1, ontology_id: 2, datasource_id: 3 };
const draft = { operation: "save_modeling_draft", project_id: 1, ontology_id: 2, draft_id: randomUUID(),
  payload: { objects: [{ name: "Customer" }] }, expected_revision: 0, confirmed: true };

describe("Gewu modeling admission", () => {
  afterEach(() => { vi.unstubAllEnvs(); });

  it("registers every named operation as a Workbench Function or Action", () => {
    for (const name of ["modeling_context", "read_graph_layout", "read_composition_drafts", "read_ontology_model",
      "read_field_mappings", "manual_modeling_draft", "direct_mapping_proposal", "read_modeling_draft",
      "preview_modeling_draft", "read_session_draft", "preview_session_draft"])
      expect(registeredModelingOperation(name)).toEqual({ kind: "Function" });
    for (const name of ["save_modeling_draft", "generate_session_draft"])
      expect(registeredModelingOperation(name)).toEqual({ kind: "Action" });
    expect(registeredModelingOperation("apply_formal_model")).toBeUndefined();
    expect(modelingCapabilities.save_modeling_draft).toBe("Action");
    expect(modelingCapabilities.read_ontology_model).toBe("Function");
  });

  it("binds draft generation to the trusted run, not parameters chosen by the model", async () => {
    const input = { operation: "generate_session_draft", datasource_id: 3,
      table_names: ["sales_order"], decision: "event_or_fact_object", reason: "Order fact",
      expected_revision: 0, scope_hash: "inventory-1" };
    expect(modelingOperation.safeParse(input).success).toBe(false);
    expect(agentOperation.safeParse(draft).success).toBe(false);
    for (const override of [{ run_id: randomUUID() }, { session_id: randomUUID() }, { project_id: 1 },
      { ontology_id: 1 }, { confirmed: true }, { table_names: [] }, { expected_revision: -1 }])
      expect(agentOperation.safeParse({ ...input, ...override }).success).toBe(false);
    const execution = { session_id: randomUUID(), run_id: randomUUID() };
    const viewer = { domainId: "isolated", userId: "actor" };
    vi.stubEnv("DATAGOV_API_URL", "https://service.invalid");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", randomBytes(32).toString("hex"));
    const exchange = vi.fn().mockResolvedValue(Response.json({ operation: input.operation, data: { revision: 1 } }));
    await dispatchModeling(agentOperation.parse(input), viewer, {}, exchange,
      vi.fn().mockResolvedValue({ status: "ready", viewer }), execution);
    const { assertion } = JSON.parse(exchange.mock.calls[0][1].body);
    expect(JSON.parse(Buffer.from(assertion.split(".")[0], "base64url").toString()))
      .toMatchObject({ execution, input, domain: "isolated", user: "actor" });
  });

  it("does not expose arbitrary requests, identities, unconfirmed actions or a formal commit", () => {
    expect(modelingOperation.parse(draft)).toEqual(draft);
    for (const body of [
      { ...source, url: "/" }, { ...source, userId: "other" }, { ...draft, confirmed: false },
      { ...draft, operation: "apply_modeling_draft" }, { ...draft, expected_revision: -1 },
      { ...source, datasource_id: 0 }, { ...draft, payload: { remapping: {} } },
    ]) expect(modelingOperation.safeParse(body).success).toBe(false);
  });

  it("requires the admitted entry and same viewer before calling the fixed endpoint", async () => {
    vi.stubEnv("DATAGOV_API_URL", "https://service.invalid");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", randomBytes(32).toString("hex"));
    const viewer = { domainId: "d", userId: "u" };
    const admit = vi.fn().mockResolvedValue({ status: "ready", viewer });
    const exchange = vi.fn().mockImplementation(async () => Response.json({
      operation: source.operation, data: { tables: [] }, access_token: "never-return",
    }));
    const app = express();
    app.use(express.json(), (req, _res, next) => {
      Object.assign(req, viewer, { interactiveLogin: true });
      next();
    }, createGewuModelingRouter(exchange, admit));
    const server = app.listen(0, "127.0.0.1");
    try {
      await once(server, "listening");
      const addr = server.address();
      if (!addr || typeof addr === "string") throw Error("Expected loopback");
      const send = (headers = {}) => fetch("http://127.0.0.1:" + addr.port, {
        method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(source),
      });
      expect((await send({ [AGENT_EXECUTION_HEADER]: "1" })).status).toBe(403);
      admit.mockResolvedValueOnce({ status: "forbidden" });
      expect((await send()).status).toBe(403);
      admit.mockResolvedValueOnce({ status: "ready", viewer: { ...viewer, userId: "other" } });
      expect((await send()).status).toBe(403);
      expect(exchange).not.toHaveBeenCalled();
      expect(await (await send()).json()).toEqual({ operation: source.operation, data: { tables: [] } });
      expect(admit.mock.calls[0][0]).toEqual(GEWU_ENTRY);
      const [url, options] = exchange.mock.calls[0];
      expect(url).toBe("https://service.invalid/api/v1/platform/gewu/modeling");
      const envelope = JSON.parse(options.body);
      expect(Object.keys(envelope)).toEqual(["assertion"]);
      const body = JSON.parse(Buffer.from(envelope.assertion.split(".")[0], "base64url").toString());
      expect(body).toMatchObject({ aud: "gewu.modeling.v1", input: source, domain: "d", user: "u" });
      expect(body.sub).toBeUndefined();
    } finally {
      server.close();
    }
  });
});
