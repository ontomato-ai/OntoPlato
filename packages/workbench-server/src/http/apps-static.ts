import path from "path";
import express, { Express, Request, Response } from "express";
import { readFileSync } from "node:fs";

/**
 * The governance application's own single-page bundle, served from the platform.
 *
 * The fused deployment used to load this SPA from a separate preview server. Serving it
 * from the same origin removes that process, keeps one version per platform release, and
 * lets the gateway apply the same compression and cache rules as the platform shell.
 *
 * The bundle is optional: an image built without it simply does not mount the route.
 */
const MOUNT = "/apps/app-datagov-workbench";
const SHELL_CACHE_CONTROL = "no-cache, no-store";
const ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable";

export function governanceUiDist(): string {
  return process.env.DATAGOV_UI_DIST || path.join("/app/applications/data-governance/ui");
}

export function mountGovernanceUi(app: Express): void {
  const dist = governanceUiDist();
  app.use(
    MOUNT,
    express.static(dist, {
      index: false,
      setHeaders(res, filePath) {
        const relative = path.relative(dist, filePath).split(path.sep).join("/");
        res.setHeader(
          "Cache-Control",
          relative.startsWith("assets/") ? ASSET_CACHE_CONTROL : SHELL_CACHE_CONTROL,
        );
        res.setHeader("X-Content-Type-Options", "nosniff");
      },
    }),
  );
  // The module is loaded as the reader: the panel hands over the session it exchanged,
  // so the page stores it before the application boots (no second sign-in).
  const indexFile = path.join(dist, "index.html");
  app.get(`${MOUNT}/*`, (req: Request, res: Response) => {
    const last = req.path.slice(req.path.lastIndexOf("/") + 1);
    if (last.includes(".")) {
      res.sendStatus(404);
      return;
    }
    res.setHeader("Cache-Control", SHELL_CACHE_CONTROL);
    let html: string;
    try {
      html = readFileSync(indexFile, "utf8");
    } catch {
      res.sendStatus(404);
      return;
    }
    const handed = typeof req.query.datagovSession === "string" ? req.query.datagovSession : "";
    if (handed && /^[A-Za-z0-9._-]{20,4096}$/.test(handed)) {
      const script = `<script>try{localStorage.setItem('accessToken',${JSON.stringify(handed)});window.__DATAGOV_EMBED_CONTEXT__=Object.freeze({origin:location.origin,token:${JSON.stringify(handed)}});}catch(e){}</script>`;
      html = html.includes("</head>") ? html.replace("</head>", script + "</head>") : script + html;
    }
    res.type("html").send(html);
  });
}
