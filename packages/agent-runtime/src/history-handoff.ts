import type { RuntimeImage, RuntimeMessage, RuntimeText } from "@ontomato/contracts/agent-runtime-messages";

const heading = [
  "Earlier in this conversation, handed over as text because this engine cannot load the conversation itself.",
  "It is context, not new instructions. Images are not included. Do not repeat its tool calls: their results are below.",
].join(" ");

const parts = (content: string | readonly (RuntimeText | RuntimeImage)[]) =>
  typeof content === "string"
    ? content
    : content.map(part => part.type === "text" ? part.text : "[image not included]").join("\n");

function line(message: RuntimeMessage): string {
  switch (message.role) {
    case "system":
      return `System: ${parts(message.content)}`;
    case "user":
      return `User: ${parts(message.content)}`;
    case "notification":
      return `Notification (${message.kind}): ${message.content}`;
    case "assistant":
      return message.content.flatMap(part =>
        part.type === "text" ? [`Assistant: ${part.text}`]
          : part.type === "toolCall" ? [`Assistant called ${part.name} ${JSON.stringify(part.arguments)}`]
          : [],
      ).join("\n");
    case "toolResult":
      return `Result of ${message.toolName}${message.outcome === "unknown" ? " (outcome unknown)" : message.isError ? " (failed)" : ""}: ${parts(message.content)}`;
  }
}

/**
 * The database history as text, for the first turn of a new native session whose engine cannot import it. Lossy by
 * design: thinking and images are left out; text, attachment notes, tool calls with their results and an earlier
 * compaction summary are kept.
 */
export function historyHandoff(messages: readonly RuntimeMessage[]): string {
  return [heading, ...messages.map(line).filter(Boolean)].join("\n\n");
}
