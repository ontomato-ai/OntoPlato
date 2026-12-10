import type { z } from "zod";
import { panelFormObjectAllFields, type PanelFormDescription, type PanelFormField } from "@ontomato/contracts/panel-projection";
import { tForLocale } from "../../i18n";
import { createLogger } from "../../logging/logger";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import type { SinglePanelOperationOutcome } from "./server-operations";

const logger = createLogger("product-catalog-operations");

/** The fields of the form the values came from, as its owner declares them. */
type FormFields = () => Promise<PanelFormDescription["fields"]>;

/** Values a caller sent that do not fit; `write` answers in the reader's language and logs the issues. */
export class InputRefusal extends Error {
  constructor(readonly issues: z.ZodIssue[], readonly fields?: FormFields, readonly input?: unknown) { super("The input does not fit"); }
}

/** The operation's own request: a misfit is the caller's mistake, said generally. */
export function writeInput<T>(schema: z.ZodType<T, z.ZodTypeDef, unknown>, input: unknown): T {
  const result = schema.safeParse(input);
  if (!result.success) throw new InputRefusal(result.error.issues);
  return result.data;
}

/** Form values: a misfit is named at the form field holding it, so the form shows it there and opens its section. */
export function formValues<T>(schema: z.ZodType<T, z.ZodTypeDef, unknown>, input: unknown, fields: FormFields): T {
  const result = schema.safeParse(input);
  if (!result.success) throw new InputRefusal(result.error.issues, fields, input);
  return result.data;
}

const pointer = (path: readonly (string | number)[]) =>
  path.map(part => "/" + String(part).replaceAll("~", "~0").replaceAll("/", "~1")).join("");
const segments = (path: string) => path.split("/").slice(1).map(part => part.replaceAll("~1", "/").replaceAll("~0", "~"));

/** Each declared field's path as segments; an array row is "*". Includes every variant branch of object controls. */
export function fieldPatterns(fields: readonly PanelFormField[], prefix: string[] = []): string[][] {
  return fields.flatMap(field => {
    const path = [...prefix, ...segments(field.path)];
    const { control } = field;
    if (control.kind === "object") return [path, ...fieldPatterns(panelFormObjectAllFields(control), path)];
    if (control.kind === "object-array") return [path, ...fieldPatterns(control.itemFields, [...path, "*"])];
    return [path];
  });
}

/** The deepest declared field that holds the value at `path`. */
function holdingField(patterns: readonly string[][], path: readonly (string | number)[]) {
  const parts = path.map(String);
  const holds = (pattern: readonly string[]) => pattern.length <= parts.length
    && pattern.every((part, index) => part === "*" ? /^\d+$/.test(parts[index]!) : part === parts[index]);
  const deepest = patterns.filter(holds).sort((left, right) => right.length - left.length)[0];
  return deepest && pointer(parts.slice(0, deepest.length));
}

export async function inputRefusal({ issues, fields, input }: InputRefusal, locale?: string): Promise<Extract<SinglePanelOperationOutcome, { kind: "refusal" }>> {
  logger.warn("A product catalog write was refused for values that do not fit", { issues: JSON.stringify(issues).slice(0, 4096) });
  const refused = { kind: "refusal" as const, code: "INVALID_REQUEST", message: tForLocale(locale, "panels.productCatalog.inputInvalid") };
  if (!fields) return refused;
  const patterns = fieldPatterns(await fields());
  const errors = zodIssuesToFieldErrors(issues, { locale, input, fieldFor: (path) => holdingField(patterns, path) });
  return errors.length ? { ...refused, message: errors[0]!.message, errors } : refused;
}
