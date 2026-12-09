import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";
import { panelFormDescriptionSchema, type PanelFormField } from "@ontomato/contracts/panel-projection";

const directory = process.env.GOVERNANCE_FORM_CONTRACT_OUTPUT;
if (!directory) throw new Error("Set GOVERNANCE_FORM_CONTRACT_OUTPUT to the directory the Java governance form tests write");

function read(name: string) {
  return panelFormDescriptionSchema.parse(JSON.parse(readFileSync(join(directory!, `${name}.json`), "utf8")));
}

function withChildren(fields: readonly PanelFormField[]): PanelFormField[] {
  return fields.flatMap(field => [field, ...withChildren("itemFields" in field.control ? field.control.itemFields : [])]);
}

it("accepts every governance form the Java owners render under the panel form contract", () => {
  expect(readdirSync(directory).sort()).toEqual(["member-with-derived-attributes.json", "organization-grant.json"]);
  for (const name of ["member-with-derived-attributes", "organization-grant"]) expect(() => read(name)).not.toThrow();
});

it("reads a member with derived attributes, whose read-only derived rows offer no reset", () => {
  const form = read("member-with-derived-attributes");
  const derived = form.fields.find(field => field.path === "/derivedAttributes")!;
  expect(form.values.derivedAttributes).toHaveLength(1);
  expect(derived.readOnly).toBe(true);
  expect(withChildren([derived]).filter(field => field.defaultValue !== undefined)).toEqual([]);
});

it("reads the organization grant dialog, declaring only its real relative-scope default", () => {
  const form = read("organization-grant");
  expect(Object.fromEntries(withChildren(form.fields).filter(field => field.defaultValue !== undefined)
    .map(field => [field.path, field.defaultValue]))).toEqual({ "/relativeScope": "none" });
});
