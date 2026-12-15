// In-process OpenCode bridge plugin shipped with the adapter: narrows built-in tools, exposes
// platform tools under their exact platform names, forwards tool calls and progress to launch.mjs,
// blocks background shell commands, and turns off internal retries and title generation.
const NATIVE_FILE_AND_SHELL_TOOLS = new Set(["read", "write", "edit", "patch", "glob", "grep", "shell"]);

function toOpenCodeContent(blocks) {
  if (!Array.isArray(blocks) || blocks.length === 0) return [{ type: "text", text: "" }];
  const items = [];
  for (const block of blocks) {
    if (!block || typeof block !== "object") continue;
    if (block.type === "text" && typeof block.text === "string") {
      items.push({ type: "text", text: block.text });
    } else if (block.type === "image" && typeof block.mimeType === "string" && typeof block.data === "string") {
      items.push({ type: "file", mediaType: block.mimeType, data: block.data });
    }
  }
  return items.length > 0 ? items : [{ type: "text", text: "" }];
}

function errorTextFromBlocks(blocks) {
  if (!Array.isArray(blocks)) return "";
  return blocks
    .filter((block) => block && block.type === "text" && typeof block.text === "string")
    .map((block) => block.text)
    .join("\n")
    .trim();
}

async function invokeBridgeTool(bridgeUrl, bridgeToken, payload, context) {
  const response = await fetch(`${bridgeUrl}/tool`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${bridgeToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    signal: context.signal,
  });
  if (!response.ok || !response.body) {
    const detail = await response.text().catch(() => "");
    throw new Error(`Platform tool bridge returned HTTP ${response.status}${detail ? `: ${detail}` : ""}`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let settled;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let newline;
    while ((newline = buffer.indexOf("\n")) !== -1) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (!line) continue;
      const frame = JSON.parse(line);
      if (frame.type === "progress") {
        await context.progress({ ontomatoPartial: frame.partialResult });
      } else if (frame.type === "result") {
        settled = frame;
      } else if (frame.type === "cancelled") {
        throw new Error("Platform tool call cancelled");
      }
    }
  }
  if (!settled) throw new Error("Platform tool bridge ended without a result");
  if (settled.isError) {
    throw new Error(errorTextFromBlocks(settled.content) || "Platform tool failed");
  }
  return {
    content: toOpenCodeContent(settled.content),
    metadata: { ontomatoPlatform: true },
  };
}

export default {
  id: "ontomato.bridge",
  async setup(ctx) {
    const options = ctx.options ?? {};
    const bridgeUrl = typeof options.bridgeUrl === "string" ? options.bridgeUrl : "";
    const bridgeToken = typeof options.bridgeToken === "string" ? options.bridgeToken : "";
    const engineTools = Boolean(options.engineTools);
    const tools = Array.isArray(options.tools) ? options.tools : [];
    if (!bridgeUrl || !bridgeToken) {
      throw new Error("ontomato.bridge requires bridgeUrl and bridgeToken options");
    }

    await ctx.tool.transform((editor) => {
      for (const existing of editor.list()) {
        if (!engineTools || !NATIVE_FILE_AND_SHELL_TOOLS.has(existing.id)) {
          editor.remove(existing.id);
        }
      }
      for (const tool of tools) {
        editor.add({
          name: tool.name,
          description: tool.description,
          options: { codemode: false },
          input: tool.parameters,
          async execute(input, context) {
            return invokeBridgeTool(
              bridgeUrl,
              bridgeToken,
              {
                callId: context.id,
                toolName: tool.name,
                args: input && typeof input === "object" && !Array.isArray(input) ? input : {},
              },
              context,
            );
          },
        });
      }
    });

    // Reject cross-turn background shell commands; commands must stay bound to the active turn.
    await ctx.tool.hook("execute.before", (event) => {
      if (event.tool === "shell" && event.input && typeof event.input === "object" && event.input.background === true) {
        throw new Error("Background shell commands are disabled in this runtime; run the command in the foreground.");
      }
    });

    // The gateway owns request retries; disable OpenCode's internal retry loop.
    await ctx.session.hook("retry", (event) => {
      event.decision = { retry: false };
    });

    // Disable automatic background title-generation model calls.
    await ctx.session.hook("title", (event) => {
      event.result = "OntoPlato session";
    });
  },
};
