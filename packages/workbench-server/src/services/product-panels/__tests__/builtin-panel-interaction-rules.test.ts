import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { listBuiltinPanels } from "@ontomato/builtin-panels";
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

function stripJsComments(source: string): string {
  return source.replace(
    /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|\/\/[^\n]*|\/\*[\s\S]*?\*\//g,
    (match, literal: string | undefined) => literal ?? "",
  );
}

/** Extracts a named function/arrow block from `panel.mjs` while skipping braces inside string literals. */
function extractFunctionBody(source: string, fnName: string): string | null {
  const escaped = fnName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const pattern = new RegExp(
    `(?:async\\s+)?function\\s+${escaped}\\s*\\([^)]*\\)\\s*\\{|(?:const|let)\\s+${escaped}\\s*=\\s*(?:async\\s*)?\\([^)]*\\)\\s*=>\\s*\\{`,
  );
  const match = pattern.exec(source);
  if (!match) return null;
  let index = match.index + match[0].length;
  let depth = 1;
  while (index < source.length && depth > 0) {
    const ch = source[index];
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      index += 1;
      while (index < source.length) {
        if (source[index] === "\\") {
          index += 2;
          continue;
        }
        if (source[index] === quote) {
          index += 1;
          break;
        }
        index += 1;
      }
      continue;
    }
    if (ch === "{") depth += 1;
    else if (ch === "}") depth -= 1;
    index += 1;
  }
  return source.slice(match.index, index);
}

function isStandardToastExecutorSlot(panel: LoadedBuiltinPanel, slotName: string, tagText: string): boolean {
  if (/:?notify-success\s*=\s*["']false["']/i.test(tagText)) return false;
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

  it("Rule 2: forbids duplicate success notify() in @done / @operation-done / @saved callbacks of standard toast executors", () => {
    const duplicates: Record<string, string[]> = {};

    for (const panel of panels) {
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const cleanedScript = stripJsComments(panel.script);
      const hits = new Set<string>();

      for (const match of cleanedHtml.matchAll(/<[^>]*@(?:done|operation-done|saved)\s*=\s*"([A-Za-z_$][\w$]*)"[^>]*>/g)) {
        const tagText = match[0];
        const fnName = match[1]!;
        const slotMatch = /\bslot\s*=\s*"([^"]+)"/.exec(tagText);
        if (!slotMatch) continue;
        if (!isStandardToastExecutorSlot(panel, slotMatch[1]!, tagText)) continue;

        const body = extractFunctionBody(cleanedScript, fnName);
        if (body && /\bnotify\s*\(\s*\{[^}]*\bkind\s*:\s*["']success["']/.test(body)) {
          hits.add(`${slotMatch[1]}:${fnName}`);
        }
      }

      if (hits.size > 0) {
        duplicates[panel.id] = [...hits].sort();
      }
    }

    expect(duplicates).toEqual({});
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
