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
  // Preserve strings while removing line and block comments so comment mentions do not trigger false positives.
  return source.replace(
    /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|\/\/[^\n]*|\/\*[\s\S]*?\*\//g,
    (match, literal: string | undefined) => literal ?? "",
  );
}

/**
 * Extracts a top-level or setup-local named function or arrow-function block from `panel.mjs`.
 */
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
  if (member.component === "ObjectList") {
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
      return component.endsWith("ObjectList");
    });
  }
  return false;
}

/**
 * Baseline ratchet for Rule 1: Built-in panels must use SDK form controls (`sdk-input`, `sdk-select`, etc.) instead
 * of raw HTML `<input>`, `<select>`, or `<textarea>` elements. Hidden `<input type="file">` triggers used solely to
 * invoke the native file picker from an `<sdk-button>` are excluded.
 *
 * Ratchet invariant: only shrink or remove entries as legacy panels are migrated; never add new offenders.
 */
const NATIVE_FORM_CONTROL_BASELINE: Readonly<Record<string, readonly string[]>> = {
  "ops/ops-turn-evidence": ["input"],
  "workspace/dashboards": ["select"],
};

/**
 * Baseline ratchet for Rule 3b: Built-in panel callbacks wired to `@done` / `@operation-done` / `@saved` / `@deleted` or
 * named `on*Done` / `on*Saved` / `on*Deleted` that still call `notify(...)`.
 *
 * Note:
 * - Standard executor `@done` / `@operation-done` success duplicates are enforced at 0 separately (Rule 3a).
 * - Remaining entries below are `ObjectForm` `@saved` handlers (where `ObjectForm` does not emit a toast when staying
 *   mounted on the same target), `OperationButton` slots that explicitly set `notifySuccess: false` to show custom
 *   tones/messages, `usePanelOperation` callbacks, or secondary domain warnings.
 *
 * Ratchet invariant: only shrink or remove entries; never add new offenders.
 */
const OPERATION_CALLBACK_NOTIFY_BASELINE: Readonly<Record<string, readonly string[]>> = {
  "agents/agent-detail": ["onSaved"],
  "governance/governance-member-detail": ["onEditSaved"],
  "governance/governance-members": ["onCreateSaved"],
  "governance/governance-policies": ["onPolicyCreated"],
  "governance/governance-policy-detail": ["onSaved"],
  "governance/governance-role-detail": ["onMetaSaved"],
  "governance/governance-user-attributes": ["onSaved"],
  "ontology/action-detail": ["onPublishDone", "onReExplainDone", "onTrialDone"],
  "ontology/actions": ["onSandboxChecked"],
  "ontology/application-detail": ["onCopied", "onEntriesFormSaved", "onEntryFormSaved", "onSaved"],
  "ontology/applications": ["onCopied"],
  "ontology/data-browser": ["onDetailPanelSaved"],
  "ontology/function-detail": ["onReExplainDone", "onSaved"],
  "ontology/metric-view-detail": ["onSaved"],
  "ontology/object-detail": ["onDetailPanelSaved"],
  "ontology/ontology-objects": ["onDetailPanelSaved"],
  "ontology/panel-detail": ["onDeleteDone", "onSaved"],
  "ontology/projection-detail": ["onSaved"],
  "schedules/schedules": ["created", "onTaskOperationDone", "saved"],
  "settings/data-adapters": ["onSandboxChecked"],
  "settings/external-mcp": ["onCreated", "onEdited"],
  "settings/general-settings": ["onSettingsSaved"],
  "settings/model-connections": ["onConnectionCreated", "onConnectionSaved", "onModelSaved"],
  "settings/model-usage": ["onRebuildPaused", "onUsageSaved"],
  "workspace/dashboards": ["onCardParametersSaved"],
};

describe("builtin panel interaction rules (ratchet baselines)", () => {
  it("Rule 1: forbids native HTML form controls (<input>, <select>, <textarea>) beyond the ratchet baseline", () => {
    const offenders: Record<string, string[]> = {};

    for (const panel of panels) {
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const tags: string[] = [];
      for (const match of cleanedHtml.matchAll(/<(input|select|textarea)\b([^>]*)>/gi)) {
        const tagName = match[1]!.toLowerCase();
        const attrs = match[2] ?? "";
        // Hidden file-picker triggers (<input type="file">) are driven by an <sdk-button> and excluded from this rule.
        if (tagName === "input" && /\btype\s*=\s*["']file["']/i.test(attrs)) continue;
        tags.push(tagName);
      }
      if (tags.length > 0) {
        offenders[panel.id] = tags.sort();
      }
    }

    expect(offenders).toEqual(NATIVE_FORM_CONTROL_BASELINE);
  });

  it("Rule 2: forbids direct ElMessage / ElNotification usage in every built-in panel (zero baseline)", () => {
    const offenders: Record<string, string[]> = {};

    for (const panel of panels) {
      const hits = new Set<string>();
      const cleanedScript = stripJsComments(panel.script);
      for (const match of cleanedScript.matchAll(/\b(ElMessage|ElNotification)\b/g)) {
        hits.add(`panel.mjs:${match[1]}`);
      }
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      for (const match of cleanedHtml.matchAll(/\b(ElMessage|ElNotification)\b/g)) {
        hits.add(`panel.html:${match[1]}`);
      }
      if (hits.size > 0) {
        offenders[panel.id] = [...hits].sort();
      }
    }

    expect(offenders).toEqual({});
  });

  it("Rule 3a: forbids duplicate success notify() in @done / @operation-done callbacks of standard toast executors (zero baseline)", () => {
    const duplicates: Record<string, string[]> = {};

    for (const panel of panels) {
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const cleanedScript = stripJsComments(panel.script);
      const hits = new Set<string>();

      for (const match of cleanedHtml.matchAll(/<[^>]*@(?:done|operation-done)\s*=\s*"([A-Za-z_$][\w$]*)"[^>]*>/g)) {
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

  it("Rule 3b: locks the ratchet baseline for notify() inside operation result callbacks (@done/@saved/@deleted/on*Done/on*Saved/on*Deleted)", () => {
    const offenders: Record<string, string[]> = {};

    for (const panel of panels) {
      if (!panel.script) continue;
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const cleanedScript = stripJsComments(panel.script);
      const candidateFns = new Set<string>();

      for (const match of cleanedHtml.matchAll(/@(?:done|operation-done|saved|deleted)\s*=\s*"([A-Za-z_$][\w$]*)"/g)) {
        candidateFns.add(match[1]!);
      }
      for (const match of cleanedScript.matchAll(/(?:function|(?:const|let))\s+(on\w*(?:Done|Saved|Deleted))\b/g)) {
        candidateFns.add(match[1]!);
      }

      const hits: string[] = [];
      for (const fnName of [...candidateFns].sort()) {
        const body = extractFunctionBody(cleanedScript, fnName);
        if (body && /\bnotify\s*\(/.test(body)) {
          hits.push(fnName);
        }
      }
      if (hits.length > 0) {
        offenders[panel.id] = hits;
      }
    }

    expect(offenders).toEqual(OPERATION_CALLBACK_NOTIFY_BASELINE);
  });

  it("Rule 4: forbids hand-written pure Close buttons inside <sdk-dialog> <template #footer> (zero baseline)", () => {
    const offenders: Record<string, string[]> = {};
    const pureCloseLabel = /^(?:close|关闭|關閉)$/i;

    for (const panel of panels) {
      const cleanedHtml = stripHtmlCommentsAndStyles(panel.html);
      const enMessages = panel.descriptor.content?.messages?.en ?? {};
      const zhMessages = panel.descriptor.content?.messages?.["zh-CN"] ?? {};
      const hits: string[] = [];

      for (const dialogMatch of cleanedHtml.matchAll(/<(?:sdk-dialog|SdkDialog)\b[^>]*>([\s\S]*?)<\/(?:sdk-dialog|SdkDialog)>/g)) {
        const footerMatch = /<template\b[^>]*\s(?:#footer|v-slot:footer)\b[^>]*>([\s\S]*?)<\/template>/i.exec(dialogMatch[0]);
        if (!footerMatch) continue;

        const footerContent = footerMatch[1] ?? "";
        for (const buttonMatch of footerContent.matchAll(
          /<(?:sdk-button|SdkButton|button)\b[^>]*>([\s\S]*?)<\/(?:sdk-button|SdkButton|button)>/g,
        )) {
          const innerText = (buttonMatch[1] ?? "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
          const resolvedTexts: string[] = [];

          for (const keyMatch of innerText.matchAll(/\bt\(\s*['"]([^'"]+)['"]/g)) {
            const key = keyMatch[1]!;
            if (typeof enMessages[key] === "string") resolvedTexts.push(enMessages[key].trim());
            if (typeof zhMessages[key] === "string") resolvedTexts.push(zhMessages[key].trim());
            // Also catch close keys even when locale text varies slightly, excluding cancel buttons.
            if (/(?:^|\.)close$/i.test(key)) resolvedTexts.push("Close");
          }

          const literalText = innerText.replace(/\{\{[\s\S]*?\}\}/g, "").trim();
          if (literalText) resolvedTexts.push(literalText);

          if (resolvedTexts.some((text) => pureCloseLabel.test(text))) {
            hits.push(innerText);
          }
        }
      }

      if (hits.length > 0) {
        offenders[panel.id] = hits;
      }
    }

    expect(offenders).toEqual({});
  });
});
