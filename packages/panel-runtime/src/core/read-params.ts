import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelManifest, PanelStateValue } from "@ontomato/contracts/panel-manifest";
import {
  authoredReadParameterSource,
  directObjectSourceType,
  directReadDeclaration,
  panelReadParameterId, readParameterUsesStateField, stagedReadReceiptPort,
  type DirectProjectionData,
} from "@ontomato/contracts/panel-projection";
import type { DirectProjection } from "@ontomato/contracts/product-panels";

/** A projection input's value: a JSON value as the member and the run supply it; absent while nothing is supplied. */
export type MemberInputs = Readonly<Record<string, RuntimeJsonValue>>;

/** A member's placement as a read's parameters see it: the panel state its inputs and outputs bind. */
export type MemberPlacement = Pick<PanelManifest["members"][string], "inputs" | "outputs">;

type PanelFieldValue = PanelStateValue;

function readSourceObjectRef(data: DirectProjectionData, inputs: MemberInputs): { className: string; primaryKey: string } | null {
  const value = sourceObject(data, inputs);
  return value !== null && value !== undefined && typeof value === "object" && !Array.isArray(value)
    && "className" in value && typeof value.className === "string"
    ? value as unknown as { className: string; primaryKey: string }
    : null;
}

/**
 * What a datum's read takes now, parameter by parameter of its owner's signature, from three places in this order: the
 * projection's own mapping (a literal, or one of its inputs); the member's panel state of the same name (an input or an
 * output bound to it), which is the author's binding though the projection writes no mapping; and the member's own value
 * the component set (`params`), which the platform checks against the component's catalogue as a run-time parameter.
 */
export function readParams(
  projection: DirectProjection,
  data: DirectProjectionData,
  member: MemberPlacement,
  inputs: MemberInputs,
  own: MemberInputs,
  ignoreImplicitParams?: readonly string[],
) {
  const values: Record<string, RuntimeJsonValue | null> = {};
  const runtime: Record<string, RuntimeJsonValue> = {};
  // What goes to the owner as the author's: the projection's own inputs, and the member's state bound to a parameter.
  const authored: Record<string, RuntimeJsonValue> = Object.fromEntries(Object.keys(projection.inputs)
    .filter((name) => projection.inputs[name].kind !== "upload-receipts" && Object.hasOwn(inputs, name)).map((name) => [name, inputs[name]!]));
  const declaration = directReadDeclaration(projection, data);
  const signature = declaration?.parameterMode === "fixed" ? Object.keys(declaration.params) : [];
  for (const param of new Set([...Object.keys(data.params), ...signature])) {
    if (ignoreImplicitParams?.includes(param) && !Object.hasOwn(data.params, param)) {
      values[param] = null;
      continue;
    }
    // The contract's one rule for where an authored value comes from: the mapping, else the member's state of the name.
    const staged = declaration && panelReadParameterId(declaration, param) === "stagedFiles";
    if (staged && !stagedReadReceiptPort(data, param, member)) {
      values[param] = null;
      continue;
    }
    const source = authoredReadParameterSource(data.params, param, member);
    if (source && "literal" in source) values[param] = source.literal;
    else if (source && "input" in source) {
      values[param] = inputs[source.input] ?? null;
      if (staged && Object.hasOwn(inputs, source.input)) authored[source.input] = inputs[source.input]!;
    }
    else if (source) {
      values[param] = inputs[param] ?? null;
      if (Object.hasOwn(inputs, param)) authored[param] = inputs[param]!;
    }
    else if (own[param] !== undefined && own[param] !== null) values[param] = runtime[param] = own[param];
    else values[param] = null;
  }
  return { values, runtime, authored };
}

/** What a datum reads now, as one comparable text: it is read again only when this changes. */
export const memberReadKey = (
  projection: DirectProjection,
  data: DirectProjectionData,
  member: MemberPlacement,
  inputs: MemberInputs,
  own: MemberInputs,
  ignoreImplicitParams?: readonly string[],
) =>
  JSON.stringify([sourceObject(data, inputs) ?? null, readParams(projection, data, member, inputs, own, ignoreImplicitParams).values]);

/** The value each of a datum's read parameters takes now (see `readParams`). */
export function paramValues(
  projection: DirectProjection,
  data: DirectProjectionData,
  member: MemberPlacement,
  inputs: MemberInputs,
  own: MemberInputs,
  ignoreImplicitParams?: readonly string[],
) {
  return readParams(projection, data, member, inputs, own, ignoreImplicitParams).values;
}

/**
 * A component's own values for one read, by parameter name: those the projection maps to an input go to that input; the
 * rest are the component's run-time values.
 */
export function runValues(projection: DirectProjection, name: string, params: MemberInputs) {
  const data = projection.data[name];
  if (!data) throw new Error(`Projection ${projection.id} declares no datum '${name}'`);
  const inputs: Record<string, RuntimeJsonValue> = {};
  const own: Record<string, RuntimeJsonValue> = {};
  for (const [param, value] of Object.entries(params)) {
    const source = data.params[param];
    if (source && "input" in source) inputs[source.input] = value;
    else own[param] = value;
  }
  return { inputs, own };
}

/**
 * Whether a datum waits for what its read cannot go without: the object it is read from, or a parameter its owner
 * requires (a type to list objects of, a node to expand). A waiting datum is read nowhere; a literal is always there.
 */
export function awaitsInputs(
  projection: DirectProjection,
  data: DirectProjectionData,
  member: MemberPlacement,
  inputs: MemberInputs,
  own: MemberInputs,
  ignoreImplicitParams?: readonly string[],
): boolean {
  if ("object" in data.source) {
    const target = readSourceObjectRef(data, inputs);
    if (!target || target.className !== directObjectSourceType(projection, data.source.object)) return true;
  }
  const values = paramValues(projection, data, member, inputs, own, ignoreImplicitParams);
  const declaration = directReadDeclaration(projection, data);
  const required = declaration?.parameterMode === "fixed" ? declaration.requiredParams ?? [] : [];
  // An empty state, an unmapped parameter and a literal null all leave a required parameter without a value.
  return required.some(param => values[param] == null) || Object.entries(values).some(([param, value]) =>
    value == null
    && !(ignoreImplicitParams?.includes(param) && !Object.hasOwn(data.params, param))
    && readParameterUsesStateField(authoredReadParameterSource(data.params, param, member), member));
}

/** The object a datum is read from now, when its source is one: the literal, or the input that holds it. */
export function sourceObject(data: DirectProjectionData, inputs: MemberInputs): PanelFieldValue | undefined {
  if (!("object" in data.source)) return undefined;
  const object = data.source.object;
  return "literal" in object ? object.literal : (inputs[object.input] as PanelFieldValue | undefined);
}
