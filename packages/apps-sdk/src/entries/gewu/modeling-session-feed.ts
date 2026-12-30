import type { SessionRunPort } from "@ontomato/agent-shell-ui";
import { agentHostSessionLiveFrameSchema, agentHostSessionRunFrameSchema } from "@ontomato/contracts/agent-host";
import {
  browserConnectionHeader, browserEventFrameSchema, browserEventIdSchema,
  browserEventsPath, browserSubscriptionHeader,
} from "@ontomato/contracts/browser-events";
import { randomId } from "@ontomato/contracts/random-id";
import { readSseData } from "@ontomato/contracts/sse";

type Request = (path: string, method: string, body: undefined, options: {
  signal: AbortSignal; headers: Record<string, string>;
}) => Promise<Response>;

// Some embedded browsers open the panel but never deliver the shared worker's
// ready frame. Only adapt transport; the authenticated platform port still owns
// the session, view, action checks and presentation receipts.
export function gewuSessionPort(platform: SessionRunPort, request: Request, disconnected: () => void): SessionRunPort {
  return {
    read: ids => platform.read(ids),
    presentationResult: (...args) => platform.presentationResult(...args),
    subscribe(handlers) {
      const controller = new AbortController();
      const { signal } = controller;
      const start = async () => {
        const view = handlers.view;
        if (!view) throw Error("未取得当前格物页面");
        const subscription = randomId();
        const events = await request(browserEventsPath, "GET", undefined, {
          signal, headers: { Accept: "text/event-stream" },
        });
        const connection = browserEventIdSchema.parse(events.headers.get(browserConnectionHeader));
        signal.throwIfAborted();
        await request("/assistant/sessions/run-events?" + new URLSearchParams({ viewId: view.id }), "POST", undefined, {
          signal, headers: { [browserConnectionHeader]: connection, [browserSubscriptionHeader]: subscription },
        });
        await readSseData(events, async data => {
          if (signal.aborted) return true;
          const envelope = browserEventFrameSchema.parse(data);
          if (envelope.subscriptionId !== subscription) return false;
          if (envelope.type === "end") return true;
          if (envelope.type !== "data") return false;
          const frame = agentHostSessionRunFrameSchema.safeParse(envelope.data);
          if (frame.success) await handlers.frame(frame.data);
          else view.frame(agentHostSessionLiveFrameSchema.parse(envelope.data));
          return false;
        }, () => !signal.aborted);
        throw Error("格物页面实时连接已断开");
      };
      const close = () => {
        controller.abort();
        disconnected();
      };
      void start().catch(error => {
        if (signal.aborted) return;
        close();
        handlers.error(error);
      });
      return close;
    },
  };
}
