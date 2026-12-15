const stopReason = reason => ({
  max_tokens: "length", tool_use: "toolUse", end_turn: "stop", stop_sequence: "stop",
})[reason] ?? "stop";

function usageCounts(usage) {
  const { input_tokens: input, output_tokens: output, cache_read_input_tokens: cacheRead = 0,
    cache_creation_input_tokens: cacheWrite = 0 } = usage;
  return { input, output, cacheRead, cacheWrite, totalTokens: input + output + cacheRead + cacheWrite };
}

function resultContent(content) {
  if (typeof content === "string") return [{ type: "text", text: content }];
  return (content ?? []).flatMap(block => {
    if (block.type === "text") return [{ type: "text", text: block.text }];
    if (block.type === "image" && block.source.type === "base64") {
      return [{ type: "image", data: block.source.data, mimeType: block.source.media_type }];
    }
    return [];
  });
}

export class ClaudeEvents {
  #platformCalls = new Set();
  #blocks = new Map();
  #ready = new Map();
  #batch = [];

  #message;
  #usage;
  #reason;
  #lastUsage;

  constructor(send, platformNames, inputUuid, inputId) {
    this.send = send;
    this.platformNames = platformNames;
    this.inputUuid = inputUuid;
    this.inputId = inputId;
  }

  #toolReceipt(id) {
    if (!this.#ready.has(id)) this.#ready.set(id, Promise.withResolvers());
    return this.#ready.get(id);
  }

  toolCall(id) {
    return this.#toolReceipt(id).promise;
  }

  fact(fact) {
    this.send({ type: "fact", fact });
  }

  receive(message) {
    if (message.parent_tool_use_id) return;
    if (message.type === "command_lifecycle" && message.state === "started" && message.command_uuid === this.inputUuid) {
      this.fact({ type: "input_consumed", inputId: this.inputId });
    } else if (message.type === "stream_event") {
      this.stream(message.event);
    } else if (message.type === "assistant") {
      if (message.error) return;
      // The SDK commits one assistant frame per content block while messages are streaming.
      for (const block of message.message.content) {
        if (block.type === "tool_use") {
          const platform = this.platformNames.get(block.name);
          const call = { toolCallId: block.id, toolName: platform ?? block.name, args: block.input };
          if (platform) this.#platformCalls.add(block.id);
          this.fact({ type: "tool_call", ...call });
          this.#batch.push(call);
        }
      }
    } else if (message.type === "user" && !message.isReplay && Array.isArray(message.message.content)) {
      for (const block of message.message.content) {
        if (block.type === "tool_result" && this.#platformCalls.delete(block.tool_use_id)) {
          this.send({ type: "platform_tool_end", toolCallId: block.tool_use_id });
        }
      }
    } else if (message.type === "system" && message.subtype === "compact_boundary") {
      this.fact({ type: "detail", detail: { category: "compaction", scope: "run", status: "completed",
        key: message.uuid, text: "Context compacted", ref: null } });
    } else if (message.type === "result") {
      if (message.usage) {
        this.fact({ type: "usage", usage: { turn: this.#lastUsage ?? usageCounts(message.usage), total: usageCounts(message.usage) } });
      }
      const failed = message.is_error || message.subtype !== "success";
      this.send({ type: "end", result: {
        stopReason: failed ? "error" : stopReason(message.stop_reason),
        errorMessage: failed ? (message.errors?.join("\n") || message.result || message.subtype) : null,
      } });
    }
  }

  stream(event) {
    switch (event.type) {
      case "message_start":
        this.#message = event.message.id;
        this.#usage = event.message.usage;
        this.#reason = null;
        this.#batch = [];
        this.fact({ type: "model_call_start" });
        break;
      case "content_block_start": {
        const block = event.content_block;
        if (block.type !== "text" && block.type !== "thinking") break;
        const item = `${this.#message}:${event.index}`;
        const value = block.type === "text" ? block.text : block.thinking;
        this.#blocks.set(event.index, { type: block.type, item, value, signature: block.signature });
        if (value) this.fact({ type: `${block.type}_delta`, item, delta: value });
        break;
      }
      case "content_block_delta": {
        const block = this.#blocks.get(event.index);
        if (!block) break;
        const delta = event.delta;
        if (delta.type === "signature_delta") {
          block.signature = (block.signature ?? "") + delta.signature;
        } else if (delta.type === "text_delta" || delta.type === "thinking_delta") {
          const value = delta.type === "text_delta" ? delta.text : delta.thinking;
          block.value += value;
          this.fact({ type: `${block.type}_delta`, item: block.item, delta: value });
        }
        break;
      }
      case "content_block_stop": {
        const block = this.#blocks.get(event.index);
        if (!block) break;
        this.#blocks.delete(event.index);
        this.fact(block.type === "text"
          ? { type: "text_end", item: block.item, text: block.value }
          : { type: "thinking_end", item: block.item, text: block.value, thinkingSignature: block.signature });
        break;
      }
      case "message_delta":
        this.#usage = { ...this.#usage, ...event.usage };
        this.#reason = event.delta.stop_reason ?? this.#reason;
        break;
      case "message_stop":
        this.#lastUsage = usageCounts(this.#usage);
        this.fact({ type: "model_call_end", meta: { stopReason: stopReason(this.#reason), rawStopReason: this.#reason ?? undefined } });
        this.fact({ type: "usage", usage: { turn: this.#lastUsage, total: null } });
        for (const call of this.#batch) this.#toolReceipt(call.toolCallId).resolve(call);
        break;
    }
  }

  async nativeStart(toolCallId) {
    const call = await this.toolCall(toolCallId);
    this.fact({ type: "tool_start", ...call });
  }

  nativeEnd(toolCallId, value, isError) {
    const content = typeof value === "string" || Array.isArray(value)
      ? resultContent(value)
      : [{ type: "text", text: JSON.stringify(value) }];
    this.fact({ type: "tool_end", toolCallId, isError, result: { content, details: {} } });
  }
}
