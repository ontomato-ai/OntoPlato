import type { RuntimeImage, RuntimeMessage, RuntimeText } from "@ontomato/contracts/agent-runtime-messages";
import type { HarnessTurnInput } from "../contract";

export interface OpenCodePromptFile {
  readonly uri: string;
  readonly name: string;
}

export interface OpenCodePromptPayload {
  readonly text: string;
  readonly files?: readonly OpenCodePromptFile[];
}

export const textBlock = (value: string): RuntimeText => ({ type: "text", text: value });

const MIME_EXTENSIONS: Readonly<Record<string, string>> = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/jpg": "jpg",
  "image/webp": "webp",
  "image/gif": "gif",
};

function imageExtension(mimeType: string): string {
  return MIME_EXTENSIONS[mimeType.toLowerCase()] ?? "bin";
}

function userBlocks(message: Extract<RuntimeMessage, { role: "user" | "notification" }>): readonly (RuntimeText | RuntimeImage)[] {
  if (message.role === "notification") {
    const header = JSON.stringify({
      kind: message.kind,
      source: message.source,
      replyTo: message.replyTo,
      selectedOption: message.selectedOption,
      answerId: message.answerId,
      outcome: message.outcome,
    });
    const suffix = message.defaultAssumption ? `\nDefault assumption: ${message.defaultAssumption}` : "";
    return [textBlock(`[Agent notification: ${header}]\n${message.content}${suffix}`)];
  }
  return typeof message.content === "string" ? [textBlock(message.content)] : message.content;
}

/** Convert one runtime turn input (with optional host context) into OpenCode v2 prompt payload. */
export function promptPayload(input: HarnessTurnInput, turnContext: string | null = null): OpenCodePromptPayload {
  const { message } = input;
  if (message.role !== "user" && message.role !== "notification") {
    throw new Error(`Invalid OpenCode input role ${message.role}`);
  }
  const textParts: string[] = [];
  if (turnContext) textParts.push(turnContext);
  if (input.context) textParts.push(input.context);

  const files: OpenCodePromptFile[] = [];
  let imageIndex = 0;
  for (const block of userBlocks(message)) {
    if (block.type === "text") {
      textParts.push(block.text);
    } else {
      imageIndex += 1;
      files.push({
        uri: `data:${block.mimeType};base64,${block.data}`,
        name: `image-${imageIndex}.${imageExtension(block.mimeType)}`,
      });
    }
  }

  return {
    text: textParts.join("\n\n"),
    ...(files.length > 0 ? { files } : {}),
  };
}

/**
 * OpenCode v2 message/inbox IDs must start with `msg_`. The adapter keeps an explicit map
 * back to the runtime input ID rather than stripping prefixes.
 */
export function nativeMessageId(inputId: string, sequence: number): string {
  const safe = inputId.replace(/[^A-Za-z0-9_-]/g, "_");
  return `msg_onto_${sequence}_${safe}`;
}
