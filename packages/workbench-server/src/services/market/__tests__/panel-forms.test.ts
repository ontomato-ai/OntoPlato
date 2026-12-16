import { expect, it } from "vitest";
import { panelFormDescriptionSchema, panelRecordListSchema } from "@ontomato/contracts/panel-projection";
import { describeMarketExport, describeMarketPrepare, marketApplyDraftSchema, marketDraftRequest, marketExportRequest } from "../panel-forms";
import { supportedLocales } from "../../../i18n";
import { inventoryRow, marketUsageRows } from "../panel-rows";

const artifact = { id: "example:application:sample", version: "1.0.0" };
const root = { ...artifact, title: "Sample application", description: "A sample application" };
const scope = { kind: "domain" as const, domainId: "example" };
const defaults = { ...artifact, title: root.title, platformRange: "^5.0.0", description: root.description,
  sourceLevel: "private" as const, maintainerName: "Ada" };
const references = [{ kind: "upload" as const, uploadId: "00000000-0000-4000-8000-000000000001" }];

it("describes one standard install form, ordering dependent inputs and carrying its staged selection on submit", () => {
  const build = (roots = [root]) => panelFormDescriptionSchema.parse(describeMarketPrepare({
    references, incoming: {}, selected: root, roots, locale: "en",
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

it("describes export settings, tucks overridable display/source fields into advanced details, and locks inputs that would leave a live use unbound", () => {
  const form = panelFormDescriptionSchema.parse(describeMarketExport({
    defaults,
    slots: [
      { key: "record", title: "Record", inputType: "OBJECT_TYPE", constraints: {}, usePoints: ["preview"], disableableUsePoints: ["preview"] },
      { key: "action", title: "Action", inputType: "ACTION", constraints: {}, usePoints: ["save"], disableableUsePoints: [] },
    ],
  }, { ...defaults, "input/export/record": "optional", "input/export/action": "optional" }, "en"));
  expect(form.fields.filter(field => !field.section && field.advanced !== true).map(field => field.path)).toEqual([
    "/id", "/version", "/platformRange", "/maintainerName", "/maintainerContact",
  ]);
  expect(form.fields.filter(field => field.advanced === true).map(field => field.path)).toEqual([
    "/title", "/description", "/sourceLevel",
  ]);
  expect(form.fields.find(field => field.path === "/sourceLevel")?.help).toBeTruthy();
  expect(form.fields.find(field => field.label === "Action")).toMatchObject({
    readOnly: true, readOnlyReason: expect.any(String),
  });
  expect(form.fields.find(field => field.label === "Record")).toMatchObject({ help: "Leave empty to disable: preview" });
  expect(marketExportRequest({ ...form.values, ...artifact, maintainerName: "Example", maintainerContact: "https://example.com" }).inputs)
    .toEqual({ record: { required: false }, action: { required: true } });
});

it("uses package titles, owner names and localized captions in the inventory", () => {
  const installation = {
    ...artifact, title: "示例套件", scope, instanceId: "00000000-0000-4000-8000-000000000000", platformRange: "^5.0.0",
    checksum: "not used in presentation", sourceLevel: "public" as const, acquisition: "file" as const, inputs: {}, grants: [],
    products: [{ kind: "APPLICATION", id: "app-example", version: "1.0.0", ownership: "installed" as const }],
  };
  const names = new Map([["APPLICATION:app-example", "示例应用"]]);
  const row = inventoryRow(installation, false, names, "zh-CN", "app-example");
  expect(panelRecordListSchema.parse([row])[0]).toMatchObject({
    primaryKey: installation.instanceId, label: "示例套件 · 1.0.0",
    fields: { title: "示例套件", version: "1.0.0", acquisition: "file", products: ["应用 · 示例应用 · 1.0.0"], canChange: false },
    valueLabels: { sourceLevel: "公开", acquisition: "本地文件" },
  });
  expect(inventoryRow({ ...installation, title: undefined }, false, names, "zh-CN", "app-example").fields.title)
    .toBe("示例应用");
  expect(panelRecordListSchema.parse(marketUsageRows([{
    code: "OBJECT_IN_USE", message: "In use", reference: "/applications/example/detail",
    entry: { className: "platform:Application", primaryKey: "app-example" },
  }]))[0]?.fields.location).toMatchObject({ kind: "reference", primaryKey: "app-example" });
});

it("refuses inventory for a reader with only change permission", async () => {
  const { marketInventoryRows } = await import("../panel-rows");
  await expect(marketInventoryRows({ canRead: false, canChange: true, scope, installations: null },
    { userId: "example-user", domainId: scope.domainId }, { token: "fixture", locale: "en" })).rejects.toMatchObject({ status: 403, code: "MANAGEMENT_FORBIDDEN" });
});


it("localizes export fields and upgrade prompts and preserves user-edited values", () => {
  const exportLabels = new Set<string>();
  const rootLabels = new Set<string>();
  for (const locale of supportedLocales()) {
    const exported = panelFormDescriptionSchema.parse(describeMarketExport({ defaults, slots: [] }, undefined, locale));
    const prepared = panelFormDescriptionSchema.parse(describeMarketPrepare({
      references, instanceId: "00000000-0000-4000-8000-000000000002", incoming: {}, roots: [root, { ...root, version: "2.0.0" }],
      plan: [], problem: "Owner preflight issue", locale,
    }));
    const id = exported.fields.find(field => field.path === "/id")!;
    exportLabels.add(id.label);
    rootLabels.add(prepared.fields.find(field => field.path === "/root")!.label);
    expect(id.help).toContain("application");
    expect(exported.values).toEqual(defaults);
    expect(prepared.fields.some(field => field.path === "/audience")).toBe(false);
    if (locale === "zh-CN") {
      expect(id.label).toBe("包标识");
      expect(exported.fields.find(field => field.path === "/sourceLevel")).toMatchObject({
        label: "来源级别", control: { options: [{ label: "公开" }, { label: "私有" }] },
      });
      expect(prepared.sections?.[0]?.title).toBe("预检");
    }
  }
  expect(exportLabels.size).toBe(8);
  expect(rootLabels.size).toBe(8);
  const edited = { id: "example:application:edited", sourceLevel: "public" };
  expect(describeMarketExport({ defaults, slots: [] }, edited, "en").values).toEqual(edited);
});

it("requires confirmation with localized irreversible warnings before transferring to local maintenance", async () => {
  const { marketPanelOperations } = await import("../panel-capability");
  const { marketText } = await import("../text");
  const transferOp = marketPanelOperations.find(op => op.handlerRef === "market.localMaintenance");
  expect(transferOp).toBeDefined();
  expect(transferOp!.effect).toBe("write");
  expect("inspectImpact" in transferOp! && transferOp.inspectImpact?.handlerRef).toBe("market.localMaintenance.inspect-impact");
  const summaries = new Set(supportedLocales().map(locale => marketText(locale, "localMaintenanceConfirm")));
  expect(summaries.size).toBe(8);
  expect(marketText("zh-CN", "localMaintenanceConfirm")).toContain("不再随市场升级");
});
