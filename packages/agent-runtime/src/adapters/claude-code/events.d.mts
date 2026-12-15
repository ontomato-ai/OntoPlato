import type { HarnessFact, HarnessTurnResult } from "../contract";

export type ClaudeBridgeFrame =
  | { type: "fact"; fact: HarnessFact }
  | { type: "platform_tool_end"; toolCallId: string }
  | { type: "end"; result: HarnessTurnResult };

export class ClaudeEvents {
  constructor(send: (frame: ClaudeBridgeFrame) => void, platformNames: Map<string, string>, inputUuid: string, inputId: string);
  receive(message: unknown): void;
  nativeStart(id: string): Promise<void>;
  nativeEnd(id: string, value: unknown, isError: boolean): void;
  platformResultSent(id: string): void;
  toolCall(id: string): Promise<{ toolCallId: string; toolName: string; args: unknown }>;
}
