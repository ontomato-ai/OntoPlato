import type { Component } from "vue";
import { artifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import { markdownLinks } from "@ontomato/foundation-ui/markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { USER_ATTACHMENT_DIRECTORY, type UserAttachment } from "@ontomato/contracts/user-attachments";
import type { ArtifactRendererOverride } from "./types";

export function linkedArtifacts(markdown: string, matches: (path: string) => boolean) {
  const links = new Map<string, string>();
  for (const { href, text } of markdownLinks(markdown)) {
    const path = artifactPath(href);
    if (path && matches(path)) links.set(path, text || fileName(path));
  }
  return links;
}

function longestExtension<T extends { extensions?: string[] }>(path: string, entries: readonly T[]): T | null {
  const lower = path.toLowerCase();
  let best: T | null = null;
  let bestLength = 0;
  for (const entry of entries) {
    for (const extension of entry.extensions ?? []) {
      const suffix = extension.toLowerCase();
      if (suffix.length > bestLength && lower.endsWith(suffix)) {
        best = entry;
        bestLength = suffix.length;
      }
    }
  }
  return best;
}

/**
 * Renderer lookup: host override (path pattern, then longest extension) → shell default for the
 * extension → none (the caller shows a file card). Returns the chosen component and the one it
 * replaces, so an override can wrap the default.
 */
export function resolveArtifactRenderer(
  path: string,
  overrides: readonly ArtifactRendererOverride[],
  defaults: readonly ArtifactRendererOverride[],
): { component: Component | null; fallback: Component | null } {
  const shellDefault = longestExtension(path, defaults)?.component ?? null;
  const override =
    overrides.find((entry) => entry.path?.test(path)) ?? longestExtension(path, overrides);
  return override
    ? { component: override.component, fallback: shellDefault }
    : { component: shellDefault, fallback: null };
}

export function fileName(path: string): string {
  return path.split("/").at(-1) ?? path;
}

/** A Markdown inline node as markstream hands it to a card: its own words, or the nodes it wraps. */
export interface InlineMarkdownNode {
  type: string;
  content?: string;
  code?: string;
  children?: readonly InlineMarkdownNode[];
}

/**
 * The words an inline Markdown node shows, without its marks: a file card and the panel it opens name a file with the
 * text of its label, so `*emphasis*` reads as emphasis, `**strong**` as strong and `` `code` `` as code.
 */
export function plainText(nodes: readonly InlineMarkdownNode[]): string {
  return nodes
    .map((node) => {
      if (node.type === "text") return node.content ?? "";
      if (node.type === "inline_code") return node.code ?? "";
      return plainText(node.children ?? []);
    })
    .join("");
}

/** Display extension for file cards, e.g. "CHART" for x.chart.json, "DATASET" for x.dataset.json, or "CSV". */
export function fileKind(path: string): string {
  const name = fileName(path).toLowerCase();
  if (name.endsWith(".chart.json")) return "chart";
  if (name.endsWith(".dataset.json")) return "dataset";
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1) : "file";
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** A file the reader attached sits in the conversation's inputs/ directory; the files an agent delivers never do. */
export const isUserAttachmentPath = (path: string) => path.startsWith(`${USER_ATTACHMENT_DIRECTORY}/`);

/**
 * A file the reader attached to a message, in the shape the file preview reads. It is not a registered artifact: it has
 * no digest or sequence of its own, and it is read from the conversation's inputs by its path rather than by an id.
 */
export function userAttachmentArtifact(
  sessionId: string,
  runId: string,
  file: Pick<UserAttachment, "path" | "size" | "mediaType">,
  createdAt: string,
): RuntimeArtifact {
  return {
    id: `${sessionId}:${file.path}`, sessionId, runId, toolCallId: null, path: file.path,
    size: file.size, mediaType: file.mediaType, sha256: "", createdAt, seq: 0,
  };
}
