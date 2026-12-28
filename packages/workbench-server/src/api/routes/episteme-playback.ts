import { Readable } from "node:stream";
import type { ReadableStream } from "node:stream/web";
import { pipeline } from "node:stream/promises";
import { Router } from "express";
import { config } from "../../config/application";
import { authenticateMediaPlayback } from "../../identity/authenticate";
import { requireActiveRuntimeCallback } from "../../services/agent-runtime/callback-credential";
import { callerHeaders } from "../../services/episteme/service";
import { HttpError } from "../../utils/errors";
import { context, id, wrap } from "../utils/agent-host";

export const epistemePlaybackRouter = Router();

epistemePlaybackRouter.get("/versions/:id/playback", (_req, res, next) => {
  res.set({
    "Cache-Control": "private, no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
  });
  next();
}, authenticateMediaPlayback, requireActiveRuntimeCallback, wrap(async (req, res) => {
  const version = id(req, "id"), current = context(req);
  const headers = new Headers(callerHeaders({ ...current.owner, credentials: current.credentials }));
  headers.set("accept-encoding", "identity");
  for (const name of ["range", "if-range"]) {
    const value = req.header(name);
    if (value) headers.set(name, value);
  }
  const controller = new AbortController();
  const abort = () => controller.abort();
  res.once("close", abort);
  try {
    const upstream = await fetch(`${config.dataQuery.baseUrl}/episteme/files/${version}/playback`, {
      method: req.method, headers, signal: controller.signal, redirect: "error",
    });
    if (!upstream.ok && upstream.status !== 416) {
      await upstream.body?.cancel();
      throw new HttpError(upstream.status, "Source unavailable");
    }
    res.status(upstream.status);
    res.setHeader("X-Accel-Buffering", "no");
    for (const name of ["accept-ranges", "content-length", "content-range", "content-type"]) {
      const value = upstream.headers.get(name);
      if (value !== null) res.setHeader(name, value);
    }
    if (upstream.body) await pipeline(Readable.fromWeb(upstream.body as ReadableStream<Uint8Array>), res, { signal: controller.signal });
    else res.end();
  } catch (error) {
    if (!controller.signal.aborted) throw error;
  } finally {
    res.off("close", abort);
  }
}));
