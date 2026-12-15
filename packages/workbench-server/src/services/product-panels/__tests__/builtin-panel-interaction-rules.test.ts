import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { listBuiltinPanels } from "@ontomato/builtin-panels";
import ts from "typescript";
import { describe, expect, it } from "vitest";

interface BuiltinPanelDescriptor {
  manifest?: {
    members?: Record<string, {
      component?: string;
      config?: { notifySuccess?: boolean };
      target?: { fromState?: string; candidates?: { projectionIds?: string[] } };
    }>;
  };
  content?: {
    messages?: Record<string, Record<string, string>>;
  };
}

interface BuiltinPanelProjectionEntry {
  id?: string;
  input?: {
    componentId?: string;
    component?: string;
    config?: { notifySuccess?: boolean };
  };
}

interface LoadedBuiltinPanel {
  id: string;
  html: string;
  script: string;
  descriptor: BuiltinPanelDescriptor;
  projections: readonly BuiltinPanelProjectionEntry[];
}

interface ParsedOpeningTag {
  tagName: string;
  attrs: ReadonlyMap<string, string>;
}

const panels: readonly LoadedBuiltinPanel[] = listBuiltinPanels()
  .map((entry) => {
    const htmlPath = path.join(entry.dir, "panel.html");
    const scriptPath = path.join(entry.dir, "panel.mjs");
    const jsonPath = path.join(entry.dir, "panel.json");
    const projectionsPath = path.join(entry.dir, "projections.json");
    return {
      id: entry.relative,
      html: existsSync(htmlPath) ? readFileSync(htmlPath, "utf8") : "",
      script: existsSync(scriptPath) ? readFileSync(scriptPath, "utf8") : "",
      descriptor: existsSync(jsonPath) ? (JSON.parse(readFileSync(jsonPath, "utf8")) as BuiltinPanelDescriptor) : {},
      projections: existsSync(projectionsPath)
        ? (JSON.parse(readFileSync(projectionsPath, "utf8")) as BuiltinPanelProjectionEntry[])
        : [],
    };
  })
  .sort((a, b) => a.id.localeCompare(b.id));

function stripHtmlCommentsAndStyles(html: string): string {
  return html
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<style\b[\s\S]*?<\/style>/gi, "");
}

/**
 * Quote-aware HTML opening tag scanner so `>` inside quoted attribute expressions
 * (e.g., `@saved="(_target, outcome) => onSaved(outcome)"`) never truncates a tag.
 */
function parseOpeningTags(html: string): ParsedOpeningTag[] {
  const tags: ParsedOpeningTag[] = [];
  let i = 0;
  const n = html.length;
  while (i < n) {
    const start = html.indexOf("<", i);
    if (start === -1) break;
    if (start + 1 >= n) break;
    const next = html[start + 1]!;
    if (next === "/" || next === "!" || next === "?" || !/[A-Za-z]/.test(next)) {
      i = start + 1;
      continue;
    }
    let pos = start + 1;
    while (pos < n && /[A-Za-z0-9:-]/.test(html[pos]!)) pos += 1;
    const tagName = html.slice(start + 1, pos);
    const attrs = new Map<string, string>();
    while (pos < n) {
      while (pos < n && /\s/.test(html[pos]!)) pos += 1;
      if (pos >= n) break;
      const ch = html[pos]!;
      if (ch === ">") {
        pos += 1;
        break;
      }
      if (ch === "/" && html[pos + 1] === ">") {
        pos += 2;
        break;
      }
      const nameStart = pos;
      while (pos < n && !/[\s=/>]/.test(html[pos]!)) pos += 1;
      const attrName = html.slice(nameStart, pos);
      if (!attrName) {
        pos += 1;
        continue;
      }
      while (pos < n && /\s/.test(html[pos]!)) pos += 1;
      let attrValue = "";
      if (html[pos] === "=") {
        pos += 1;
        while (pos < n && /\s/.test(html[pos]!)) pos += 1;
        const quote = html[pos];
        if (quote === '"' || quote === "'") {
          pos += 1;
          const valStart = pos;
          while (pos < n && html[pos] !== quote) pos += 1;
          attrValue = html.slice(valStart, pos);
          if (pos < n) pos += 1;
        } else {
          const valStart = pos;
          while (pos < n && !/[\s>]/.test(html[pos]!)) pos += 1;
          attrValue = html.slice(valStart, pos);
        }
      }
      attrs.set(attrName, attrValue);
    }
    tags.push({ tagName, attrs });
    i = pos;
  }
  return tags;
}

function isStandardToastExecutorSlot(
  panel: LoadedBuiltinPanel,
  slotName: string,
  attrs: ReadonlyMap<string, string>,
): boolean {
  for (const [name, value] of attrs) {
    if (/^(?::|v-bind:)?notify-success$/i.test(name) && value.trim().toLowerCase() === "false") {
      return false;
    }
  }
  const member = panel.descriptor.manifest?.members?.[slotName];
  if (!member) return false;
  if (member.component === "OperationButton") {
    return member.config?.notifySuccess !== false;
  }
  if (member.component === "ObjectList" || member.component === "ObjectForm") {
    return true;
  }
  const candidateIds = member.target?.candidates?.projectionIds ?? [];
  if (candidateIds.length > 0) {
    return candidateIds.some((candidateId) => {
      const projection = panel.projections.find((item) => item.id === candidateId);
      const component = projection?.input?.componentId ?? projection?.input?.component ?? "";
      if (component.endsWith("OperationButton")) {
        return projection?.input?.config?.notifySuccess !== false;
      }
      return component.endsWith("ObjectList") || component.endsWith("ObjectForm");
    });
  }
  return false;
}

function collectFunctionBindings(script: string): Map<string, ts.Node[]> {
  const bindings = new Map<string, ts.Node[]>();
  if (!script.trim()) return bindings;
  const sourceFile = ts.createSourceFile("panel.mjs", script, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  const addBinding = (name: string, node: ts.Node) => {
    const existing = bindings.get(name);
    if (existing) existing.push(node);
    else bindings.set(name, [node]);
  };
  const visit = (node: ts.Node) => {
    if (ts.isFunctionDeclaration(node) && node.name && node.body) {
      addBinding(node.name.text, node);
    } else if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      if (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer) || ts.isIdentifier(node.initializer)) {
        addBinding(node.name.text, node.initializer);
      }
    } else if (ts.isMethodDeclaration(node) && ts.isIdentifier(node.name) && node.body) {
      addBinding(node.name.text, node);
    } else if (ts.isPropertyAssignment(node) && ts.isIdentifier(node.name)) {
      if (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer) || ts.isIdentifier(node.initializer)) {
        addBinding(node.name.text, node.initializer);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  return bindings;
}

function isNonErrorNotifyCall(call: ts.CallExpression): boolean {
  const callee = call.expression;
  const isNotifyCallee =
    (ts.isIdentifier(callee) && callee.text === "notify")
    || (ts.isPropertyAccessExpression(callee) && callee.name.text === "notify");
  if (!isNotifyCallee) return false;

  const firstArg = call.arguments[0];
  if (firstArg && ts.isObjectLiteralExpression(firstArg)) {
    for (const prop of firstArg.properties) {
      if (
        ts.isPropertyAssignment(prop)
        && ((ts.isIdentifier(prop.name) && prop.name.text === "kind")
          || (ts.isStringLiteral(prop.name) && prop.name.text === "kind"))
      ) {
        if (ts.isStringLiteral(prop.initializer) || ts.isNoSubstitutionTemplateLiteral(prop.initializer)) {
          return prop.initializer.text !== "error";
        }
        return true;
      }
    }
  }
  return true;
}

function collectNodeReferences(root: ts.Node): { hasDuplicateNotify: boolean; referencedIds: Set<string> } {
  let hasDuplicateNotify = false;
  const referencedIds = new Set<string>();
  const visit = (node: ts.Node) => {
    if (ts.isCallExpression(node) && isNonErrorNotifyCall(node)) {
      hasDuplicateNotify = true;
    }
    if (ts.isIdentifier(node)) {
      const parent = node.parent;
      const isNonRef =
        (ts.isPropertyAccessExpression(parent) && parent.name === node)
        || (ts.isPropertyAssignment(parent) && parent.name === node)
        || (ts.isMethodDeclaration(parent) && parent.name === node)
        || (ts.isFunctionDeclaration(parent) && parent.name === node)
        || (ts.isFunctionExpression(parent) && parent.name === node)
        || (ts.isParameter(parent) && parent.name === node)
        || (ts.isVariableDeclaration(parent) && parent.name === node)
        || (ts.isBindingElement(parent) && (parent.name === node || parent.propertyName === node))
        || (ts.isLabeledStatement(parent) && parent.label === node);
      if (!isNonRef) referencedIds.add(node.text);
    }
    ts.forEachChild(node, visit);
  };
  visit(root);
  return { hasDuplicateNotify, referencedIds };
}

function parseTemplateHandlerAst(expr: string): ts.SourceFile {
  const trimmed = expr.trim();
  const asExpr = ts.createSourceFile("handler.js", `(${trimmed})`, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  const parseDiagnostics = (asExpr as ts.SourceFile & { parseDiagnostics?: readonly unknown[] }).parseDiagnostics;
  if (!parseDiagnostics || parseDiagnostics.length === 0) return asExpr;
  return ts.createSourceFile("handler.js", trimmed, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
}

function findDuplicateToastHandlers(panel: LoadedBuiltinPanel): string[] {
  const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
  const bindings = collectFunctionBindings(panel.script);
  const hits = new Set<string>();

  for (const tag of parseOpeningTags(cleanedHtml)) {
    const slotName = tag.attrs.get("slot");
    if (!slotName) continue;
    if (!isStandardToastExecutorSlot(panel, slotName, tag.attrs)) continue;

    for (const [attrName, attrValue] of tag.attrs) {
      if (!/^(?:@|v-on:)(?:done|operation-done|saved)$/.test(attrName)) continue;
      if (!attrValue.trim()) continue;

      const handlerAst = parseTemplateHandlerAst(attrValue);
      const rootScan = collectNodeReferences(handlerAst);
      if (rootScan.hasDuplicateNotify) {
        hits.add(`${slotName}:${attrValue.trim()}`);
        continue;
      }

      const visited = new Set<string>();
      const queue: Array<{ name: string; chain: string[] }> = [];
      for (const id of rootScan.referencedIds) {
        if (bindings.has(id) && !visited.has(id)) {
          visited.add(id);
          queue.push({ name: id, chain: [id] });
        }
      }

      while (queue.length > 0) {
        const current = queue.shift()!;
        const nodes = bindings.get(current.name) ?? [];
        for (const node of nodes) {
          const scan = collectNodeReferences(node);
          if (scan.hasDuplicateNotify) {
            hits.add(`${slotName}:${current.chain.join("->")}`);
            continue;
          }
          for (const nextId of scan.referencedIds) {
            if (bindings.has(nextId) && !visited.has(nextId)) {
              visited.add(nextId);
              queue.push({ name: nextId, chain: [...current.chain, nextId] });
            }
          }
        }
      }
    }
  }

  return [...hits].sort();
}

/** Extracts top-level balanced `<sdk-dialog>...</sdk-dialog>` inner fragments without breaking on nested dialogs. */
function extractSdkDialogFooters(html: string): string[] {
  const footers: string[] = [];
  const openTagRe = /<(?:sdk-dialog|SdkDialog)\b[^>]*>/g;
  const closeTagRe = /<\/(?:sdk-dialog|SdkDialog)>/g;
  const anyTagRe = /<(\/)?(?:sdk-dialog|SdkDialog)\b[^>]*>/g;
  const stack: number[] = [];

  for (const match of html.matchAll(anyTagRe)) {
    const isClose = Boolean(match[1]);
    if (!isClose) {
      stack.push(match.index! + match[0].length);
    } else if (stack.length > 0) {
      const innerStart = stack.pop()!;
      const body = html.slice(innerStart, match.index!);
      // Strip nested dialogs from this dialog's body so we only inspect this dialog's own #footer slot.
      let ownBody = body;
      while (openTagRe.test(ownBody) && closeTagRe.test(ownBody)) {
        openTagRe.lastIndex = 0;
        closeTagRe.lastIndex = 0;
        const replaced = ownBody.replace(/<(?:sdk-dialog|SdkDialog)\b[^>]*>[\s\S]*?<\/(?:sdk-dialog|SdkDialog)>/g, "");
        if (replaced === ownBody) break;
        ownBody = replaced;
      }
      openTagRe.lastIndex = 0;
      closeTagRe.lastIndex = 0;
      const footerMatch = /<template\b[^>]*\s(?:#footer|v-slot:footer)\b[^>]*>([\s\S]*?)<\/template>/i.exec(ownBody);
      if (footerMatch) footers.push(footerMatch[1] ?? "");
    }
  }
  return footers;
}

describe("builtin panel interaction rules", () => {
  it("Rule 1: forbids raw HTML form controls (<input>, <select>, <textarea>) in built-in panels", () => {
    const offenders: Record<string, string[]> = {};

    for (const panel of panels) {
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const tags: string[] = [];
      for (const match of cleanedHtml.matchAll(/<(input|select|textarea)\b([^>]*)>/gi)) {
        const tagName = match[1]!.toLowerCase();
        const attrs = match[2] ?? "";
        if (tagName === "input" && /\btype\s*=\s*["']file["']/i.test(attrs)) continue;
        tags.push(tagName);
      }
      if (tags.length > 0) {
        offenders[panel.id] = tags.sort();
      }
    }

    expect(offenders).toEqual({});
  });

  it("Rule 2: forbids duplicate notify() in @done / @operation-done / @saved callbacks of standard toast executors (including inline arrows and helper chains)", () => {
    const duplicates: Record<string, string[]> = {};

    for (const panel of panels) {
      const hits = findDuplicateToastHandlers(panel);
      if (hits.length > 0) {
        duplicates[panel.id] = hits;
      }
    }

    expect(duplicates).toEqual({});
  });

  it("Rule 2 guard catches inline arrows, direct inline notify(), transitive helper chains, warning/info toasts, and v-on bindings", () => {
    const formDescriptor: BuiltinPanelDescriptor = {
      manifest: {
        members: {
          adapterForm: { component: "ObjectForm" },
          silentOp: { component: "OperationButton", config: { notifySuccess: false } },
          loudOp: { component: "OperationButton" },
        },
      },
    };

    // 1. Inline arrow wrapper calling a helper that delegates to another helper with warning/info/success toasts.
    expect(findDuplicateToastHandlers({
      id: "synthetic/inline-arrow-helper",
      html: `<projection slot="adapterForm" @saved="(_target, outcome) => onAdapterSaved(outcome)"></projection>`,
      script: `
        function notifySaved(outcome) {
          if (outcome?.warn) notify({ kind: "warning", text: "saved with warning" });
          else notify({ kind: "info", text: "saved info" });
        }
        function onAdapterSaved(outcome) { notifySaved(outcome); }
      `,
      descriptor: formDescriptor,
      projections: [],
    })).toEqual(["adapterForm:onAdapterSaved->notifySaved"]);

    // 2. Direct inline notify() inside template arrow expression or v-on:saved with single quotes.
    expect(findDuplicateToastHandlers({
      id: "synthetic/inline-direct-notify",
      html: `<projection slot="adapterForm" v-on:saved='() => panel.notify({ kind: "success", text: "Saved" })'></projection>`,
      script: "",
      descriptor: formDescriptor,
      projections: [],
    })).toEqual([`adapterForm:() => panel.notify({ kind: "success", text: "Saved" })`]);

    // 3. Concise arrow alias and object method shorthand calling panel.notify().
    expect(findDuplicateToastHandlers({
      id: "synthetic/concise-arrow-chain",
      html: `<projection slot="loudOp" @done="handleDone($event)"></projection>`,
      script: `
        const emit = (text) => panel.notify({ kind: "success", text });
        const handleDone = (outcome) => emit(outcome.message);
      `,
      descriptor: formDescriptor,
      projections: [],
    })).toEqual(["loudOp:handleDone->emit"]);

    // 4. Allowed cases: notifySuccess: false, error-only notify(), and unrelated helpers not reachable from @saved/@done.
    expect(findDuplicateToastHandlers({
      id: "synthetic/allowed",
      html: `
        <projection slot="adapterForm" @saved="onSaved"></projection>
        <projection slot="silentOp" @done="onSilentDone"></projection>
      `,
      script: `
        function onSaved(outcome) {
          if (outcome.failed) notify({ kind: "error", text: "Error" });
        }
        function onSilentDone() {
          notify({ kind: "success", text: "Handled because notifySuccess is false" });
        }
        function copyToClipboard() {
          notify({ kind: "success", text: "Copied" });
        }
      `,
      descriptor: formDescriptor,
      projections: [],
    })).toEqual([]);
  });

  it("Rule 3: forbids <sdk-dialog> footers whose sole button is a pure Close button", () => {
    const offenders: Record<string, string[]> = {};
    const pureCloseLabel = /^(?:close|关闭|關閉)$/i;

    for (const panel of panels) {
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const enMessages = panel.descriptor.content?.messages?.en ?? {};
      const zhMessages = panel.descriptor.content?.messages?.["zh-CN"] ?? {};
      const hits: string[] = [];

      for (const footerContent of extractSdkDialogFooters(cleanedHtml)) {
        const buttons = [
          ...footerContent.matchAll(/<(?:sdk-button|SdkButton|button)\b[^>]*>([\s\S]*?)<\/(?:sdk-button|SdkButton|button)>/g),
        ];
        // A Cancel/Close button paired with a commit action (or any multi-button footer) is valid.
        if (buttons.length !== 1) continue;
        // Skip footers that also embed a projection/operation-button alongside the button.
        if (/<(?:projection|operation-button)\b/i.test(footerContent)) continue;

        const innerText = (buttons[0]![1] ?? "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
        const resolvedTexts: string[] = [];
        for (const keyMatch of innerText.matchAll(/\bt\(\s*['"]([^'"]+)['"]/g)) {
          const key = keyMatch[1]!;
          if (typeof enMessages[key] === "string") resolvedTexts.push(enMessages[key].trim());
          if (typeof zhMessages[key] === "string") resolvedTexts.push(zhMessages[key].trim());
          if (/(?:^|\.)close$/i.test(key)) resolvedTexts.push("Close");
        }
        const literalText = innerText.replace(/\{\{[\s\S]*?\}\}/g, "").trim();
        if (literalText) resolvedTexts.push(literalText);

        if (resolvedTexts.some((text) => pureCloseLabel.test(text))) {
          hits.push(innerText);
        }
      }

      if (hits.length > 0) {
        offenders[panel.id] = hits;
      }
    }

    expect(offenders).toEqual({});
  });
});
