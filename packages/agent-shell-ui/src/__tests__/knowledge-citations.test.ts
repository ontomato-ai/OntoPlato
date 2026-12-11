import { expect, it, vi } from "vitest";
import { createApp, h, nextTick, ref } from "vue";
import ShellMarkdown from "../components/ShellMarkdown.vue";
import { shellContextKey, type ShellContext } from "../context";
import { knowledgeCitationKey, knowledgeCitations } from "../knowledge-citations";

it("numbers distinct passage versions in reading order and ignores code and external links", () => {
  const rows = knowledgeCitations([
    "[First](#/episteme?documentId=d&passageId=p)",
    "[Repeated](/episteme?passageId=p&documentId=d)",
    "[Historical](/episteme?documentId=d&passageId=p&versionId=v1)",
    "`[Code](/episteme?documentId=d&passageId=code)`",
    "[External](https://example.com/episteme?documentId=d&passageId=external)",
    "[Document](/episteme?documentId=d)",
  ].join("\n\n"));
  expect([...rows.values()].map(row => row.number)).toEqual([1, 2]);
  expect(rows.get(knowledgeCitationKey("/episteme?documentId=d&passageId=p")!)?.title).toBe("First");
});

it("renders compact citations with accessible source titles and opens their original page", async () => {
  const root = document.createElement("div");
  document.body.append(root);
  const open = vi.fn(), content = ref("Evidence [Manual · Handover](#/episteme?documentId=d&passageId=p). [Website](https://example.com)");
  const app = createApp(() => h(ShellMarkdown, { content: content.value, final: true, runId: "run" }));
  app.provide(shellContextKey, { artifactRevision: ref(0), pageLink: (href: string) => href.startsWith("#/episteme?") ? () => open(href) : null } as unknown as ShellContext);
  app.mount(root);
  try {
    await vi.waitFor(() => expect(root.querySelector(".knowledge-citation")?.textContent).toBe("1"));
    const citation = root.querySelector<HTMLAnchorElement>(".knowledge-citation")!;
    expect(citation.getAttribute("aria-label")).toBe("Manual · Handover");
    citation.click();
    expect(open).toHaveBeenCalledWith("#/episteme?documentId=d&passageId=p");
    expect(root.querySelector('a[href="https://example.com"]')?.textContent).toBe("Website");
    content.value += " [Another](#/episteme?documentId=e&passageId=q)";
    await nextTick();
    await vi.waitFor(() => expect([...root.querySelectorAll(".knowledge-citation")].map(node => node.textContent)).toEqual(["1", "2"]));
  } finally { app.unmount(); root.remove(); }
});
