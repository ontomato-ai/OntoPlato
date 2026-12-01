import { readdirSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { workbenchServerResourceRoot } from "@ontomato/workbench-server/content/resources";
import { expect, it } from "vitest";

function listFiles(root: string, directory = root): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    return entry.isDirectory() ? listFiles(root, path) : [path];
  });
}

function knowledgeFiles(root: string): string[] {
  return listFiles(root).map((path) => relative(root, path).split(sep).join("/")).sort();
}

it("企业默认知识与公共默认知识使用同一套相对文件路径", () => {
  const publicKnowledge = join(workbenchServerResourceRoot, "data/knowledge");
  const enterpriseKnowledge = new URL("../../resources/data/knowledge", import.meta.url).pathname;
  expect(knowledgeFiles(enterpriseKnowledge)).toEqual(knowledgeFiles(publicKnowledge));
});
