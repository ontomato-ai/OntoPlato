import type { InjectionKey, Ref } from "vue";
import { markdownLinks } from "@ontomato/foundation-ui/markdown";

export interface KnowledgeCitationLabel { number: number; title: string }
export const knowledgeCitationsKey: InjectionKey<Ref<ReadonlyMap<string, KnowledgeCitationLabel>>> = Symbol("knowledge-citations");

/** Only local passage links are citations; ordinary pages and external URLs retain their labels. */
export function knowledgeCitationKey(href: string): string | null {
  const address = href.startsWith("#") ? href.slice(1) : href;
  if (!address.startsWith("/episteme?")) return null;
  const params = new URLSearchParams(address.slice(address.indexOf("?") + 1));
  const document = params.get("documentId"), passage = params.get("passageId");
  return document && passage ? JSON.stringify([document, params.get("versionId") || "", passage]) : null;
}

export function knowledgeCitations(markdown: string): ReadonlyMap<string, KnowledgeCitationLabel> {
  const citations = new Map<string, KnowledgeCitationLabel>();
  if (!markdown.includes("/episteme?")) return citations;
  for (const link of markdownLinks(markdown)) {
    const key = knowledgeCitationKey(link.href);
    if (key && !citations.has(key)) citations.set(key, { number: citations.size + 1, title: link.text });
  }
  return citations;
}
