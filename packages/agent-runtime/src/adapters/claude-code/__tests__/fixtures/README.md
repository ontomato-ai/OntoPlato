# Native SDK recordings

These JSONL excerpts came from Claude Code 2.1.347 and Agent SDK 0.3.347 running the shared conformance cases against LiteLLM and the scripted loopback upstream. Rows identify the bridge's host input, the submitted native UUID, session opens, and the matching SDK frames, in delivery order. The captures retain the fields used for replay. Machine paths, redundant metadata, and the CLI's synthetic cancellation text are omitted.

The non-streaming excerpt came from a loopback Messages upstream that interrupted its first stream and supplied a complete response to the CLI's fallback request. It includes the SDK's separate committed frames for reasoning, text, and both tool calls.
