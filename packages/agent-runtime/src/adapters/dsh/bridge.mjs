import { Socket } from "node:net";
import { createInterface } from "node:readline";

export function openBridge() {
  const channel = new Socket({ fd: 3, readable: true, writable: true });
  const lines = createInterface({ input: channel });
  const send = frame => channel.write(JSON.stringify(frame) + "\n");
  const pending = new Map();
  lines.on("line", line => {
    const { id, outcome } = JSON.parse(line);
    pending.get(id)(outcome);
  });

  return { attach, close() { lines.close(); channel.end(); } };

  function attach(ctx, tools) {
    // Use one pipe for the native events and the execution hook, so a platform
    // invocation cannot overtake the model event that declared the call.
    ctx.on("agent/assistant-stream", ({ agent, frame }) => send({ type: "stream", sessionId: agent.session.id, frame }));
    ctx.on("session/event", (session, event) => send({ type: "event", sessionId: session.id, event }));
    const names = new Set(tools.map(tool => tool.name));
    for (const tool of tools) {
      ctx.tools.register({
        ...tool,
        output: { schema: { type: "array" }, render: (_args, content) => content },
        execute() { throw new Error("Platform tool requires the OntoPlato execution hook"); },
      });
    }

    ctx.on("tools/execute", async (exec, next) => {
      const call = { toolCallId: exec.callId, toolName: exec.name, args: exec.arguments };
      send({ type: "start", ...call });
      if (!names.has(exec.name)) return next();
      const { promise, resolve } = Promise.withResolvers();
      pending.set(exec.callId, resolve);
      const cancel = () => send({ type: "cancel", id: exec.callId });
      exec.signal.addEventListener("abort", cancel, { once: true });
      send({ type: "invoke", ...call });
      try {
        const { result, isError, error } = await promise;
        exec.signal.throwIfAborted();
        if (error) throw new Error(error);
        const content = await ctx.attachments.admitPromptContent(result.content.map(block => block.type === "image"
          ? { type: "image", data: block.data, mediaType: block.mimeType }
          : { type: "text", text: block.text }));
        if (isError) return {
          isError: true, content, error: { message: content.filter(block => block.type === "text").map(block => block.text).join("\n") },
        };
        return { isError: false, value: content, content };
      } finally {
        exec.signal.removeEventListener("abort", cancel);
        pending.delete(exec.callId);
      }
    });
  }
}
