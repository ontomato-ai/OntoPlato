import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessPlugin } from "../../adapters/contract";
import type { Protocol } from "./upstream";

export interface ModelToolCall {
  name: string;
  args: RuntimeJsonObject;
}

/** Each adapter supplies the launch and wire details. The scenarios own the assertions. */
export interface ConformanceAdapter {
  name: string;
  create(): HarnessPlugin | undefined;
  launch(command: string, args: readonly string[]): [string, ...string[]];
  protocol: Protocol;
  nativeInstructions: RegExp;
  nativeCommand?(command: string): ModelToolCall;
  platformToolName?(name: string): string;
  /** Model-visible native tools for the fixture model, when narrower than the engine's catalog. */
  nativeTools?: readonly string[];
  /** The engine issues another model request after a length stop in the same turn. */
  lengthContinuation?: {
    exhausted?: { continuations: number; errorMessage: RegExp };
  };
  /** Total model requests observed on rejection, including the initial request. */
  rejectedCallAttempts?: number;
  limitations?: {
    steering?: string;
    interruption?: string;
    historyImport?: string;
    modelCallBoundary?: string;
    lengthStop?: string;
  };
}
