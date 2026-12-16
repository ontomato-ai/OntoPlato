import { runtimeRelativePathSchema } from "./agent-runtime-values";

/** References scheme-qualified, host-rooted or fragment-only assets outside the package's relative files. */
const absolutePackageAsset = /^(?:[a-z][a-z0-9+.-]*:|\/|#)/iu;

export function isAbsolutePackageAsset(reference: string): boolean {
  return absolutePackageAsset.test(reference);
}

/** Resolves a package-local reference against the file that wrote it, refusing paths outside the release. */
export function resolvePackageRelativePath(fromPath: string, reference: string): string | null {
  if (isAbsolutePackageAsset(reference)) return null;
  let decoded: string;
  try {
    decoded = decodeURIComponent(reference.split(/[?#]/u, 1)[0]!);
  } catch {
    throw new Error(`Invalid relative file reference '${reference}'`);
  }
  if (!decoded || isAbsolutePackageAsset(decoded)) throw new Error(`Invalid relative file reference '${reference}'`);
  const segments = fromPath.split("/").slice(0, -1);
  for (const part of decoded.split("/")) {
    if (!part || part === ".") continue;
    if (part === "..") {
      if (!segments.length) throw new Error(`Relative reference '${reference}' is outside the release`);
      segments.pop();
      continue;
    }
    segments.push(part);
  }
  const resolved = segments.join("/");
  if (!runtimeRelativePathSchema.safeParse(resolved).success) {
    throw new Error(`Relative reference '${reference}' is outside the release`);
  }
  return resolved;
}

export interface CssAssetReference {
  readonly kind: "import" | "url";
  /** For an import, the whole `@import` statement; for `url()`, the whole function. */
  readonly start: number;
  readonly end: number;
  /** The exact reference text inside its quotes or unquoted `url()` argument. */
  readonly valueStart: number;
  readonly valueEnd: number;
  readonly value: string;
}

function whitespace(character: string | undefined): boolean {
  return character !== undefined && /\s/u.test(character);
}

function skipComment(source: string, index: number): number {
  const end = source.indexOf("*/", index + 2);
  return end < 0 ? source.length : end + 2;
}

function skipWhitespaceAndComments(source: string, index: number): number {
  let cursor = index;
  for (;;) {
    while (whitespace(source[cursor])) cursor += 1;
    if (source[cursor] === "/" && source[cursor + 1] === "*") {
      cursor = skipComment(source, cursor);
      continue;
    }
    return cursor;
  }
}

function skipString(source: string, quoteIndex: number): number {
  const quote = source[quoteIndex]!;
  let cursor = quoteIndex + 1;
  while (cursor < source.length) {
    if (source[cursor] === "\\") {
      cursor += 2;
      continue;
    }
    if (source[cursor] === quote) return cursor + 1;
    cursor += 1;
  }
  return cursor;
}

function identifierBoundary(character: string | undefined): boolean {
  return character === undefined || !/[\w-]/u.test(character);
}

function readUrl(source: string, start: number): Omit<CssAssetReference, "kind"> | null {
  if (source.slice(start, start + 3).toLowerCase() !== "url" || !identifierBoundary(source[start - 1])) return null;
  let cursor = skipWhitespaceAndComments(source, start + 3);
  if (source[cursor] !== "(") return null;
  cursor = skipWhitespaceAndComments(source, cursor + 1);
  let valueStart: number;
  let valueEnd: number;
  if (source[cursor] === '"' || source[cursor] === "'") {
    valueStart = cursor + 1;
    valueEnd = skipString(source, cursor) - 1;
    if (source[valueEnd] !== source[cursor]) return null;
    cursor = skipWhitespaceAndComments(source, valueEnd + 1);
  } else {
    valueStart = cursor;
    while (cursor < source.length && source[cursor] !== ")") cursor += 1;
    if (cursor >= source.length) return null;
    valueEnd = cursor;
    while (valueEnd > valueStart && whitespace(source[valueEnd - 1])) valueEnd -= 1;
  }
  if (source[cursor] !== ")") return null;
  return {
    start,
    end: cursor + 1,
    valueStart,
    valueEnd,
    value: source.slice(valueStart, valueEnd),
  };
}

function readImport(source: string, start: number): CssAssetReference | null {
  if (source.slice(start, start + 7).toLowerCase() !== "@import" || !identifierBoundary(source[start + 7])) return null;
  let cursor = skipWhitespaceAndComments(source, start + 7);
  let valueStart: number;
  let valueEnd: number;
  let value: string;
  if (source.slice(cursor, cursor + 3).toLowerCase() === "url" && identifierBoundary(source[cursor + 3])) {
    const parsed = readUrl(source, cursor);
    if (!parsed) return null;
    ({ valueStart, valueEnd, value } = parsed);
    cursor = parsed.end;
  } else if (source[cursor] === '"' || source[cursor] === "'") {
    valueStart = cursor + 1;
    valueEnd = skipString(source, cursor) - 1;
    if (source[valueEnd] !== source[cursor]) return null;
    value = source.slice(valueStart, valueEnd);
    cursor = valueEnd + 1;
  } else {
    return null;
  }

  let depth = 0;
  while (cursor < source.length) {
    const character = source[cursor]!;
    if (character === "/" && source[cursor + 1] === "*") {
      cursor = skipComment(source, cursor);
      continue;
    }
    if (character === '"' || character === "'") {
      cursor = skipString(source, cursor);
      continue;
    }
    if (character === "(") depth += 1;
    else if (character === ")") depth = Math.max(0, depth - 1);
    else if (character === ";" && depth === 0) {
      return { kind: "import", start, end: cursor + 1, valueStart, valueEnd, value };
    }
    cursor += 1;
  }
  return null;
}

/** Finds `url()` and `@import` references outside comments and ordinary strings, preserving exact replacement spans. */
export function scanCssAssetReferences(source: string, includeImports = true): CssAssetReference[] {
  const references: CssAssetReference[] = [];
  let cursor = 0;
  while (cursor < source.length) {
    const character = source[cursor]!;
    if (character === "/" && source[cursor + 1] === "*") {
      cursor = skipComment(source, cursor);
      continue;
    }
    if (character === '"' || character === "'") {
      cursor = skipString(source, cursor);
      continue;
    }
    if (includeImports && character === "@") {
      const imported = readImport(source, cursor);
      if (imported) {
        references.push(imported);
        cursor = imported.end;
        continue;
      }
    }
    if ((character === "u" || character === "U") && identifierBoundary(source[cursor - 1])) {
      const url = readUrl(source, cursor);
      if (url) {
        references.push({ kind: "url", ...url });
        cursor = url.end;
        continue;
      }
    }
    cursor += 1;
  }
  return references;
}

/** Resolve only files owned by the package. External sheets cannot be scoped by the panel host. */
export function packageStylesheetReferences(source: string, fromPath: string) {
  return scanCssAssetReferences(source).map(reference => {
    const path = reference.value ? resolvePackageRelativePath(fromPath, reference.value) : null;
    if (reference.kind === "import" && !path)
      throw new Error(`${fromPath} imports external CSS '${reference.value}', which cannot be scoped to the component`);
    return { ...reference, path };
  });
}
