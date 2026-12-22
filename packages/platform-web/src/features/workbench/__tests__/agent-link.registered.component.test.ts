import { randomUUID } from "node:crypto";
import { flushPromises } from "@vue/test-utils";
import { expect, it, vi } from "vitest";
import type { ProductPanelReadResponse } from "@ontomato/contracts/panel-host";
import { analyst, dashboard, deferred, directoryValue, mountRegisteredConsumer, remember, retired, sales, sessionRow } from "./registered-consumer";

const eventually = vi.waitFor;
function spent(query: Record<string, unknown>) {
  for (const key of ["prompt", "prefill", "agentId", "agentKind"]) expect(query).not.toHaveProperty(key);
}

it("selects the linked agent over the remembered one without sending", async () => {
  localStorage.setItem("ontomato.workbench.agent", sales.id);
  const member = await mountRegisteredConsumer({ query: { agentId: analyst.id } });
  await eventually(() => expect(member.selectedAgent()).toBe(analyst.id));
  spent(member.router.currentRoute.value.query);
  expect(member.publicState()?.sessionId ?? null).toBeNull();
  expect(member.operations("createSession")).toEqual([]);
  expect(member.operations("send")).toEqual([]);
});

it("sends the linked prompt once to the newly admitted session and consumes the URL", async () => {
  const prompt = "How did sales do?";
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id, prompt } });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("createSession")).toMatchObject([{ call: { target: { primaryKey: sales.id } } }]);
  expect(member.operations("send")).toMatchObject([{ call: { target: { primaryKey: member.created[0]!.id }, input: { message: prompt } } }]);
  spent(member.router.currentRoute.value.query);
  await flushPromises();
  expect(member.operations("send"), member.trace()).toHaveLength(1);
});

it.each([false, true])("keeps body hidden until history authorizes a bookmark (explicit agent=%s)", async explicit => {
  const session = sessionRow(analyst.id, "A conversation not on the loaded page");
  const pending = deferred<void>();
  const member = await mountRegisteredConsumer({
    query: { sessionId: session.id, ...(explicit && { agentId: analyst.id }) },
    sessions: [session], visibleRows: [], historyWait: new Map([[session.id, pending.promise]]),
  });
  try {
    await eventually(() => expect(member.reads("history").some(read =>
      (read.inputs?.sessionTarget as { primaryKey?: string } | undefined)?.primaryKey === session.id)).toBe(true));
    expect(member.center().text()).not.toContain(session.title);
    expect(member.operations("send")).toEqual([]);
  } finally {
    pending.resolve();
  }
  await eventually(() => expect(member.center().text()).toContain(session.title));
  expect(member.selectedAgent()).toBe(analyst.id);
  expect(member.operations("send")).toEqual([]);
});

it("refuses another application's session before showing its body or opening its task read", async () => {
  const foreign = sessionRow(analyst.id, "Private other application body", "operations");
  const member = await mountRegisteredConsumer({ query: { sessionId: foreign.id }, sessions: [foreign], visibleRows: [] });
  await eventually(() => expect(document.body.textContent).toMatch(/another application/i));
  expect(member.center().text()).not.toContain(foreign.title);
  expect(member.operations("send")).toEqual([]);
  expect(member.reads("taskSnapshot").some(read =>
    (read.inputs?.sessionTarget as { primaryKey?: string } | undefined)?.primaryKey === foreign.id)).toBe(false);
});

it.each(["initial", "same route"] as const)("selects by kind and prefills without sending (%s)", async variant => {
  const query = { agentKind: "test-agent", prefill: "Inspect slow query" };
  const member = await mountRegisteredConsumer({ query: variant === "initial" ? query : { agentId: sales.id } });
  if (variant === "same route") {
    await eventually(() => expect(member.selectedAgent()).toBe(sales.id));
    await member.arrive(query);
  }
  await eventually(() => expect(member.input().element.value).toBe(query.prefill));
  expect(member.selectedAgent()).toBe(analyst.id);
  expect(member.operations("send")).toEqual([]);
  spent(member.router.currentRoute.value.query);
});

it.each([
  { label: "disabled ID", query: { agentId: retired.id, prompt: "Anyone there?" }, available: [sales, retired], text: "Anyone there?" },
  { label: "deleted ID", query: { agentId: randomUUID(), prompt: "Anyone there?" }, available: [sales], text: "Anyone there?" },
  { label: "missing kind", query: { agentKind: "test-agent", prefill: "Draft preserved" }, available: [sales], text: "Draft preserved" },
  { label: "disabled kind", query: { agentKind: "test-agent", prefill: "Draft preserved" }, available: [sales, { ...analyst, enabled: false }], text: "Draft preserved" },
])("retains the draft and selection when the $label is unavailable", async ({ query, available, text }) => {
  localStorage.setItem("ontomato.workbench.agent", sales.id);
  const pending = deferred<ProductPanelReadResponse>();
  const member = await mountRegisteredConsumer({ query, directory: () => pending.promise });
  await eventually(() => expect(member.directoryReads()).toBeGreaterThan(0));
  expect(document.body.textContent).not.toMatch(/agent.*unavailable/i);
  expect(member.operations("send")).toEqual([]);
  pending.resolve(directoryValue(available));
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe(text));
  expect(member.selectedAgent()).toBe(sales.id);
  expect(member.operations("createSession")).toEqual([]);
  expect(member.operations("send")).toEqual([]);
  spent(member.router.currentRoute.value.query);
});

it.each(["prefill", "prompt"] as const)("waits for the registered directory before placing a %s", async kind => {
  const pending = deferred<ProductPanelReadResponse>();
  const text = "Inspect slow query";
  const member = await mountRegisteredConsumer({
    query: kind === "prefill" ? { agentKind: "test-agent", prefill: text } : { agentId: analyst.id, prompt: text },
    directory: () => pending.promise,
  });
  await eventually(() => expect(member.directoryReads()).toBeGreaterThan(0));
  expect(member.operations("send")).toEqual([]);
  expect(document.body.textContent).not.toMatch(/agent.*unavailable/i);
  expect((member.app.element as Element).querySelector<HTMLTextAreaElement>(".native-conversation-panel textarea")?.value ?? "").toBe("");
  pending.resolve(directoryValue([sales, analyst]));
  if (kind === "prefill") {
    await eventually(() => expect(member.input().element.value).toBe(text));
    expect(member.operations("send")).toEqual([]);
  } else {
    await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
    expect(member.operations("send")[0]?.call.input.message).toBe(text);
  }
  expect(member.selectedAgent()).toBe(analyst.id);
  spent(member.router.currentRoute.value.query);
});

it("applies only the latest link while the registered directory is still loading", async () => {
  const pending = deferred<ProductPanelReadResponse>();
  const member = await mountRegisteredConsumer({ directory: () => pending.promise });
  await member.arrive({ agentKind: "test-agent", prefill: "First link" });
  await member.arrive({ agentId: sales.id, prompt: "Second link" });
  await eventually(() => expect(member.directoryReads()).toBeGreaterThan(0));
  expect(member.operations("send")).toEqual([]);
  pending.resolve(directoryValue([sales, analyst]));
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("send")[0]?.call.input.message).toBe("Second link");
  expect(member.input().element.value).not.toBe("First link");
});

it("joins a spent link's text into the conversation's own draft when admission fails, instead of replacing it", async () => {
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id } });
  await eventually(() => expect(member.selectedAgent()).toBe(sales.id));
  await member.input().setValue("Draft A");
  await flushPromises();
  expect(member.publicState()?.draft).toBe("Draft A");

  // The link's target is unavailable, so nothing is sent: its text goes back beside the reader's own, not over it.
  await member.arrive({ agentId: retired.id, prefill: "Spent link text" });
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Draft A\n\nSpent link text"));
  expect(member.operations("send")).toEqual([]);
});

it("reports the directory owner's reason, retains the draft and retries on a later link", async () => {
  let result: ProductPanelReadResponse = { status: "error", error: { code: "DIRECTORY_UNAVAILABLE", message: "Agent directory unavailable (503)" } };
  const member = await mountRegisteredConsumer({
    query: { agentKind: "test-agent", prefill: "Keep my draft" },
    directory: () => result,
  });
  await eventually(() => expect(document.body.textContent).toContain("Agent directory unavailable (503)"));
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Keep my draft"));
  expect(member.operations("send")).toEqual([]);
  const before = member.directoryReads();
  result = directoryValue([sales, analyst]);
  await member.arrive({ agentKind: "test-agent", prefill: "Recovered link" });
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Recovered link"));
  expect(member.directoryReads()).toBeGreaterThan(before);
  expect(member.selectedAgent()).toBe(analyst.id);
  expect(member.operations("send")).toEqual([]);
});

it("merges a failed linked send into the draft the target conversation already holds", async () => {
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id }, sendFailure: {} });
  await eventually(() => expect(member.selectedAgent()).toBe(sales.id));
  // The reader's own handwritten draft sits in the target conversation when the link arrives.
  await member.input().setValue("Draft A");
  await flushPromises();
  expect(member.publicState()?.draft).toBe("Draft A");

  await member.arrive({ agentId: sales.id, prompt: "Linked text B" });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Draft A\n\nLinked text B"));
  expect(member.operations("send")[0]?.call.input.message).toBe("Linked text B");
});

it("merges a failed linked send into the draft as it stands when the send fails, edits included", async () => {
  const gate = deferred<void>();
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id }, sendFailure: { wait: gate.promise } });
  await eventually(() => expect(member.selectedAgent()).toBe(sales.id));
  await member.input().setValue("Draft A");
  await flushPromises();

  await member.arrive({ agentId: sales.id, prompt: "Linked text B" });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  // While the send is in flight the reader keeps writing: their edit is the draft the failure must merge into.
  await member.input().setValue("Draft A edited");
  await flushPromises();
  gate.resolve();
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Draft A edited\n\nLinked text B"));
});

it("merges a mirrored linked text back beside the reader's replacement edit when its send fails", async () => {
  const gate = deferred<void>();
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id, prompt: "Linked text B" }, sendFailure: { wait: gate.promise } });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  // The composer held nothing of its own, so the link's text was mirrored in. Replacing it mid-flight is the
  // reader's newer word: the failure must not take the link's text with it nor throw the edit away.
  await member.input().setValue("New edit");
  await flushPromises();
  gate.resolve();
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("New edit\n\nLinked text B"));
});

it("keeps a mirrored linked text in place without duplication when its send fails", async () => {
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id, prompt: "Linked text B" }, sendFailure: {} });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  // The composer held nothing of its own: the link's text was mirrored into the draft before sending and stays as is.
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Linked text B"));
});

it("reports the send failure in the conversation state once, and clears it when a send is accepted again", async () => {
  const gate = deferred<void>();
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id, prompt: "Linked text B" }, sendFailure: { wait: gate.promise } });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  gate.resolve();
  // One failure, one place: the conversation's own state carries it for whichever composer is showing.
  await eventually(() => expect(member.publicState()?.sendError, member.trace()).toMatchObject({
    code: "UPSTREAM_UNAVAILABLE", detail: "upstream connect error or disconnect/reset before headers",
  }));
});

it("clears the reported send failure once the conversation accepts a send again", async () => {
  const member = await mountRegisteredConsumer({ query: { agentId: sales.id, prompt: "Linked text B" }, sendFailure: { times: 1 } });
  await eventually(() => expect(member.publicState()?.sendError, member.trace()).toMatchObject({ code: "UPSTREAM_UNAVAILABLE" }));
  const draft = member.publicState()?.draft ?? "";
  expect(draft).toBe("Linked text B");

  // The reader retries the same text from the composer: accepted this time, the one error state clears.
  await member.input().setValue("Linked text B");
  await flushPromises();
  member.input().element.closest("form")?.dispatchEvent(new Event("submit", { cancelable: true }));
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(2));
  await eventually(() => expect(member.publicState()?.sendError ?? null, member.trace()).toBeNull());
});

const handedSkill = { namespace: { kind: "provider", provider: "platform" }, name: "report-writer" } as const;
const otherSkill = { namespace: { kind: "provider", provider: "platform" }, name: "chart-maker" } as const;

it("sends a page-foot handoff's skill references with its prompt in the conversation it continues", async () => {
  const held = sessionRow(sales.id, "Held conversation");
  remember(held);
  const member = await mountRegisteredConsumer({
    query: { agentId: sales.id, prompt: "Analyze this page", page: dashboard, skills: JSON.stringify([handedSkill]) },
    sessions: [held],
  });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  // The references go through the same handoff as the text: no conversation of their own is created for them, and
  // the one send carries the page's context and presentation binding beside them.
  expect(member.operations("createSession")).toEqual([]);
  expect(member.operations("send")).toMatchObject([{ call: { target: { primaryKey: held.id } } }]);
  const input = member.operations("send")[0]!.call.input as Record<string, unknown>;
  expect(input.message).toBe(`Analyze this page\n\nCurrent page: Sales dashboard (${dashboard})`);
  expect(input.referencedSkills).toEqual([handedSkill]);
  expect(input.presentationBinding).toMatchObject({ initialPage: { kind: "page", url: dashboard } });
  const query = member.router.currentRoute.value.query;
  spent(query);
  expect(query).not.toHaveProperty("skills");
});

it("gives a failed handoff's skill references back as chips beside its text", async () => {
  const member = await mountRegisteredConsumer({
    query: { agentId: sales.id, prompt: "Linked text B", skills: JSON.stringify([handedSkill]) },
    sendFailure: {},
  });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("send")[0]?.call.input).toMatchObject({ referencedSkills: [handedSkill] });
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe("Linked text B"));
  await eventually(() => expect(member.publicState()?.referencedSkills, member.trace())
    .toMatchObject([{ skill: handedSkill }]));
});

it.each([
  { label: "different text and same skill", existingText: "Draft A", handoffText: "Linked text B", handoffSkill: handedSkill },
  { label: "empty text and same skill", existingText: "", handoffText: "Linked text B", handoffSkill: handedSkill },
  { label: "same text and different skill", existingText: "Analyze this", handoffText: "Analyze this", handoffSkill: otherSkill },
  { label: "same text and same skill", existingText: "Analyze this", handoffText: "Analyze this", handoffSkill: handedSkill },
])("keeps the composer's own draft and chip when a handoff sends $label", async ({ existingText, handoffText, handoffSkill }) => {
  const held = sessionRow(sales.id, "Held conversation");
  remember(held);
  const member = await mountRegisteredConsumer({
    query: { agentId: sales.id, sessionId: held.id },
    sessions: [held],
    availableSkills: [
      { skill: handedSkill, title: "Report writer", description: "Writes a report", preload: false, surface: "intent" },
      { skill: otherSkill, title: "Chart maker", description: "Builds a chart", preload: false, surface: "intent" },
    ],
  });
  await eventually(() => expect(member.selectedAgent()).toBe(sales.id));
  await eventually(() => expect(member.publicState()?.sessionId).toBe(held.id));
  await eventually(() => expect(member.center().find(".composer-skill-trigger").exists()).toBe(true));
  await member.center().get(".composer-skill-trigger").trigger("click");
  await eventually(() => expect(document.body.querySelector(".skill-menu-option")).not.toBeNull());
  document.body.querySelector<HTMLButtonElement>(".skill-menu-option")!.click();
  await eventually(() => expect(member.publicState()?.referencedSkills).toMatchObject([{ skill: handedSkill }]));
  if (existingText) {
    await member.input().setValue(existingText);
    await eventually(() => expect(member.publicState()?.draft).toBe(existingText));
  }

  await member.arrive({ agentId: sales.id, prompt: handoffText, skills: JSON.stringify([handoffSkill]) });
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("send")[0]?.call.input).toMatchObject({
    message: handoffText,
    referencedSkills: [handoffSkill],
  });
  await flushPromises();
  expect(member.publicState()?.draft ?? "").toBe(existingText);
  expect(member.publicState()?.referencedSkills).toMatchObject([{ skill: handedSkill }]);
});

it("keeps a skill chip chosen while a mirrored handoff is still creating its new session", async () => {
  const createGate = deferred<void>();
  const member = await mountRegisteredConsumer({
    query: { agentId: sales.id, prompt: "Analyze this", skills: JSON.stringify([handedSkill]) },
    createWait: createGate.promise,
    availableSkills: [
      { skill: handedSkill, title: "Report writer", description: "Writes a report", preload: false, surface: "intent" },
    ],
  });
  try {
    await eventually(() => expect(member.operations("createSession"), member.trace()).toHaveLength(1));
    await eventually(() => expect(member.publicState()?.draft).toBe("Analyze this"));
    await eventually(() => expect(member.center().find(".composer-skill-trigger").exists()).toBe(true));
    await member.center().get(".composer-skill-trigger").trigger("click");
    await eventually(() => expect(document.body.querySelector(".skill-menu-option")).not.toBeNull());
    document.body.querySelector<HTMLButtonElement>(".skill-menu-option")!.click();
    await eventually(() => expect(member.publicState()?.referencedSkills).toMatchObject([{ skill: handedSkill }]));
  } finally {
    createGate.resolve();
  }
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("send")[0]?.call.input).toMatchObject({
    message: "Analyze this",
    referencedSkills: [handedSkill],
  });
  await flushPromises();
  expect(member.publicState()?.draft).toBe("Analyze this");
  expect(member.publicState()?.referencedSkills).toMatchObject([{ skill: handedSkill }]);
});
