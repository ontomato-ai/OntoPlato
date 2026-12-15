# Execution engine adapters

An execution engine runs the model-and-tool loop and keeps the model's own context: PI, Codex and the engines after
them. Each engine is one adapter in `adapters/<engine>/`. Adding an engine, upgrading its version or fixing it changes
only that directory and the image lines that install its program. If an engine needs a change anywhere else, the
contract is missing something: change the contract for every engine, never add a branch for one.

`contract.ts` is the interface. This file is the checklist every adapter answers in its own
`adapters/<engine>/CAPABILITIES.md`: the program version it was verified on, and for each item below whether it is
supported, limited (with the limit) or unsupported (with the reason), with the native evidence. A claim without
evidence is not supported.

## What the adapter does, and what the runtime does

The adapter starts, resumes and closes the engine; turns the runtime's input, prompt, platform tools and model lease
into native calls; reports what the engine did as engine facts (`HarnessFact`), in order; and describes its own tools.
The runtime builds messages, logical steps and tool records from the facts, settles a tool without a result as
unknown, owns cancellation, and stands in when an engine lacks steering, interruption or history import.

## Checklist

### The engine facts

- Every text, thinking item, tool call and input has a native id that the facts use consistently.
- Text and thinking stream with deltas when the engine streams; an engine with committed content only reports the end.
- The model-call boundary (`model_call_start`) is reported whenever the engine can tell it, before that call's output
  and tools. Without it the runtime infers steps, which cannot always tell two model calls apart: say so here.
- A tool's request, start and result are separate facts. Only a started tool ends, and only with a result the engine
  has. A cancelled call without a result stays open; never report it as failed.
- Every platform input, the opening one included, is reported as consumed where the engine took it into the model
  context, by the engine's own signal.
- Usage comes with `model_call_end` or as `usage`; details (file changes, compaction, warnings) as `detail`.
- Nothing is reported for a turn after `startTurn` returns.

### Optional capabilities the runtime stands in for

| Capability | Supported | Otherwise the runtime |
| --- | --- | --- |
| Steering (`steer`) | Each input accepted or refused on its own; a refused input is not left in the engine's queue | Takes later inputs in the next turn |
| Interruption (`interrupt`) | The engine stops its commands and work, then returns | Ends the engine's process; the next turn resumes the native session |
| History import (`importsHistory`) | `open` writes the history into a new native session without running it | Hands the history to the first turn as text |

### Delivery conditions

- The engine's own tool and rule guidance is kept; the platform prompt is added the engine's supported way.
- Built-in subagents, web search, plans and todos, user questions, user plugins and marketplaces, and built-in skills
  are off. Approvals are configured off, never answered on the user's behalf. A bridge plugin the adapter ships is
  part of the adapter.
- The engine keeps no work across turns: no background commands, scheduled wake-ups or self-started turns.
- The model sees the platform tools, plus the engine's own file and command tools when `engineTools` is true. Platform
  tools are reported by their platform names; an adapter whose engine renames them maps the names back from its own
  registration.
- Only the selected skill directories are readable.
- Every model request, compaction and titles included, goes to the lease's gateway address with the lease's model and
  a protocol the gateway serves.
- `close` keeps the native session on disk. The same `engineRef` resumes it without replaying past tools, also after
  a cancelled turn and after an upgrade; a session that cannot resume reports `NativeSessionMissing` or
  `NativeSessionRebuildRequired`, never one for the other.
- `describeTool` returns `command` with the command line or `file_change` with every changed path for the engine's own
  tools, and `other` for everything else.

## Verification

1. Recorded native lines of the pinned program for a plain answer, a platform tool, steering during a tool, cancelling
   during a tool and resuming after close, replayed in unit tests: they prove the protocol translation.
2. The shared engine scenarios through the real gateway: they prove the runtime behavior and the requests the gateway
   receives, including delegation waits, several tools of one model call and every input's consumption. An engine
   without a capability passes the runtime's stand-in, not a faked native one.
3. The product scenarios on the shared environment.
