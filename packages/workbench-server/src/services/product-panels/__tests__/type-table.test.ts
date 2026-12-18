import { beforeEach, expect, it } from "vitest";
import { HttpError } from "../../../utils/errors";
import { approveOrderAction, credentials, mocks, owner } from "./customer-action-dispatch-fixture";
import { readPanelTypeTable } from "../type-table";

const orderType = {
  className: "Order", showName: "Order", displayLabel: "Order", classDesc: "",
  attributeCount: 2, businessKeyCount: 1, relationshipCount: 0,
  primaryKey: { status: "present", count: 1, name: "order_id", showName: "order_id" },
};
const payableInterface = {
  name: "Payable", showName: "Payable", desc: "Payable contract",
  attrs: [{ name: "amount", type: "double" }],
  relationships: [],
  actionDefs: [{ name: "approve", desc: "Approve payment" }],
  implementations: ["Order"],
};

beforeEach(() => {
  mocks.backendGet.mockImplementation(async (_name, url) => ({
    text: JSON.stringify(String(url).endsWith("/object-types") ? [orderType] : [payableInterface]),
  }));
  mocks.backendPost.mockResolvedValue({ text: JSON.stringify({ success: true, data: [] }) });
});

it("presents only the types and published executable actions the owners return for the viewer", async () => {
  const viewer = { ...credentials, headers: { "X-Ontomato-Retrieval-Caller-Id": "caller" } };
  const table = await readPanelTypeTable(owner, viewer);
  expect(table.objectTypes.Order.reads?.query).toBeDefined();
  expect(table.objectTypes.Order.operations).toBeUndefined();
  expect(table.objectTypes.Payable.reads?.query).toBeDefined();
  expect(table.objectTypes.PrivateOrder).toBeUndefined();
  expect(table.operations).toBeUndefined();
  const options = expect.objectContaining({ headers: expect.objectContaining({
    tk: viewer.token, "X-Ontomato-Retrieval-Caller-Id": "caller",
  }) });
  expect(mocks.backendGet).toHaveBeenCalledWith(
    expect.any(String), expect.stringMatching(/\/ontology\/model\/object-types$/), options,
  );
  expect(mocks.backendPost).toHaveBeenCalledWith(
    expect.any(String), expect.stringMatching(/\/action\/queryList$/), { purpose: "execute", status: "PUBLISHED" }, options,
  );

  mocks.backendPost.mockResolvedValue({ text: JSON.stringify({ success: true, data: [approveOrderAction] }) });
  const withAction = await readPanelTypeTable(owner, viewer);
  expect(withAction.objectTypes.Order.operations).toEqual([expect.objectContaining({ id: "approve-order" })]);
});

it.each(["model", "action"] as const)("propagates the %s owner's authentication failure", async catalogue => {
  const refusal = new HttpError(401, "Expired token", "UNAUTHENTICATED");
  (catalogue === "model" ? mocks.backendGet : mocks.backendPost).mockRejectedValue(refusal);
  await expect(readPanelTypeTable(owner, credentials)).rejects.toBe(refusal);
});

it("propagates an interface catalogue 401 even when the object type catalogue refuses model access", async () => {
  const refusal = new HttpError(401, "Expired token", "UNAUTHENTICATED");
  mocks.backendGet.mockRejectedValueOnce(new HttpError(403, "Model read denied")).mockRejectedValueOnce(refusal);
  await expect(readPanelTypeTable(owner, credentials)).rejects.toBe(refusal);
});

it("degrades only the customer type catalogue on a model-read refusal", async () => {
  mocks.backendGet.mockRejectedValue(new HttpError(403, "Model read denied", "ONTOLOGY_FORBIDDEN"));
  mocks.backendPost.mockResolvedValue({ text: JSON.stringify({ success: true, data: [approveOrderAction] }) });
  const table = await readPanelTypeTable(owner, credentials);
  expect(table.customerTypesUnavailable).toEqual({ reason: "Model read denied" });
  expect(table.objectTypes["platform:Action"]).toBeDefined();
  expect(table.objectTypes.Order.reads).toBeUndefined();
  expect(table.objectTypes.Order.operations).toEqual([expect.objectContaining({ id: "approve-order" })]);
});

it("propagates the action owner's credential scope refusal", async () => {
  const refusal = new HttpError(403, "Outside credential scope", "CREDENTIAL_SCOPE");
  mocks.backendPost.mockRejectedValue(refusal);
  await expect(readPanelTypeTable(owner, credentials)).rejects.toBe(refusal);
});

it.each([{ token: "oq.synthetic-grant" }, { headers: { tk: "oq.synthetic-grant" } }])(
  "rejects a query runtime grant before reading either catalogue (%j)",
  async viewer => {
    await expect(readPanelTypeTable(owner, viewer)).rejects.toMatchObject({ status: 401 });
    expect(mocks.backendGet).not.toHaveBeenCalled();
    expect(mocks.backendPost).not.toHaveBeenCalled();
  },
);
