import { posix } from "node:path";
import { parseProductMarkdown, type ImageNode, type LinkNode } from "@ontomato/markdown";
import { nodesOfType } from "../analysis-agent/delivery/markdown-nodes";

export function reportBoardReferences(markdown: string, reportPath: string): string[] {
  const nodes = parseProductMarkdown(markdown);
  const paths = [
    ...nodesOfType<LinkNode>(nodes, "link").map(node => node.href),
    ...nodesOfType<ImageNode>(nodes, "image").map(node => node.src),
  ];
  return [...new Set(paths.flatMap(path => {
    if (/^(?:\/|[\w+.-]+:|#)/u.test(path)) return [];
    const resolved = path.startsWith("outputs/") ? posix.normalize(path) : posix.join(posix.dirname(reportPath), path);
    return /^outputs\/.*\.(?:chart|dataset)\.json$/u.test(resolved) ? [resolved] : [];
  }))];
}
