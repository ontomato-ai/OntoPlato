import { expect, it } from "vitest";
import { panelFormDescriptionSchema, panelRecordListSchema } from "@ontomato/contracts/panel-projection";
import { describeMarketExport, describeMarketPrepare, marketApplyDraftSchema, marketDraftRequest, marketExportRequest } from "../panel-forms";
import { inventoryRow, marketUsageRows } from "../panel-rows";

const artifact = { id: "example:application:sample", version: "1.0.0" };
const root = { ...artifact, title: "Sample application", description: "A sample application" };
const scope = { kind: "domain" as const, domainId: "example" };
const references = [{ kind: "upload" as const, uploadId: "00000000-0000-4000-8000-000000000001" }];

it("describes one standard install form, ordering dependent inputs and carrying its staged selection on submit", () => {
  const build = (roots = [root]) => panelFormDescriptionSchema.parse(describeMarketPrepare({
    references, incoming: {}, selected: root, roots,
    plan: [{ artifact, title: root.title, description: root.description, scope, issues: [], impacts: [],
      inputs: [
        { key: "record", title: "Record type", type: "site", required: true, usePoints: ["table"], candidates: [
          { label: "Invoices", target: { id: "invoice", scope } },
        ] },
        { key: "field", title: "Record field", type: "site", required: false, dependsOn: ["record"],
          usePoints: ["summary"], disableWhenMissing: ["summary"], candidates: [
            { label: "Name", target: { id: "name", scope }, unavailable: "Requires a numeric field" },
          ] },
      ] }],
  }));
  const form = build();
  expect(form.fields.filter(field => field.control.kind !== "hidden").map(field => field.label)).toEqual(["Record type", "Record field"]);
  expect(form.fields.find(field => field.label === "Record type")?.refreshOnChange).toBe(true);
  expect(form.fields.find(field => field.label === "Record field")).toMatchObject({
    required: false, help: "Leave empty to disable: summary",
    control: { options: [{ disabled: true, disabledReason: "Requires a numeric field" }] },
  });
  expect(form.values.packages).toEqual(references);
  expect(marketApplyDraftSchema.parse(form.values).root).toEqual(artifact);
  const firstInput = form.fields.find(field => field.label === "Record type")!;
  const response = { ...form.values, [firstInput.path.slice(1).replaceAll("~1", "/")]: { id: "invoice", scope } };
  expect(marketDraftRequest(response, artifact, undefined)).toMatchObject({
    operation: "install", choices: { [artifact.id]: { inputs: { record: { id: "invoice", scope } } } },
  });
  expect(build([root, { ...root, version: "2.0.0" }]).fields).toContainEqual(expect.objectContaining({
    path: "/root", refreshOnChange: true, control: expect.objectContaining({ kind: "select" }),
  }));
});

it("describes export settings and locks inputs that would leave a live use unbound", () => {
  const form = panelFormDescriptionSchema.parse(describeMarketExport({
    defaults: { title: root.title, platformRange: "^5.0.0", description: root.description },
    slots: [
      { key: "record", title: "Record", inputType: "OBJECT_TYPE", constraints: {}, usePoints: ["preview"], disableableUsePoints: ["preview"] },
      { key: "action", title: "Action", inputType: "ACTION", constraints: {}, usePoints: ["save"], disableableUsePoints: [] },
    ],
  }, { "input/export/record": "optional", "input/export/action": "optional" }));
  expect(form.fields.find(field => field.label === "Action")).toMatchObject({
    readOnly: true, readOnlyReason: expect.any(String),
  });
  expect(form.fields.find(field => field.label === "Record")).toMatchObject({ help: "Leave empty to disable: preview" });
  expect(marketExportRequest({ ...form.values, ...artifact, maintainerName: "Example", maintainerContact: "https://example.com" }).inputs)
    .toEqual({ record: { required: false }, action: { required: true } });
});

it("carries installation columns and a usage reference as standard list records", () => {
  expect(panelRecordListSchema.parse([inventoryRow({
    ...artifact, scope, instanceId: "00000000-0000-4000-8000-000000000000", platformRange: "^5.0.0",
    checksum: "not used in presentation", sourceLevel: "public", acquisition: "file", inputs: {}, grants: [],
    products: [{ kind: "APPLICATION", id: "app-example", version: "1.0.0", ownership: "installed" }],
  }, false, "app-example")])[0]?.fields).toMatchObject({ version: "1.0.0", acquisition: "file", canChange: false });
  expect(panelRecordListSchema.parse(marketUsageRows([{
    code: "OBJECT_IN_USE", message: "In use", reference: "/applications/example/detail",
    entry: { className: "platform:Application", primaryKey: "app-example" },
  }]))[0]?.fields.location).toMatchObject({ kind: "reference", primaryKey: "app-example" });
});

it("refuses inventory for a reader with only change permission", async () => {
  const { marketInventoryRows } = await import("../panel-rows");
  await expect(marketInventoryRows({ canRead: false, canChange: true, scope, installations: null },
    { token: "fixture", locale: "en" })).rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });
});
