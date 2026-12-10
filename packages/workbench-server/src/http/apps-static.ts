import path from "path";
import express, { Express, Request, Response } from "express";
import { readFileSync } from "node:fs";

/**
 * The governance application's own single-page bundles, served from the platform.
 *
 * The fused deployment used to load these SPAs from a separate preview server. Serving them
 * from the same origin removes that process, keeps one version per platform release, and lets
 * the gateway apply the same compression and cache rules as the platform shell.
 *
 * The module ships two bundles: the workbench itself and the data-sync module it opens in a
 * nested frame. Both are optional: an image built without them simply does not mount.
 */
const MOUNT = "/apps/app-datagov-workbench";
const SHELL_CACHE_CONTROL = "no-cache, no-store";
const ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable";

export function governanceUiDist(): string {
  return process.env.DATAGOV_UI_DIST || path.join("/app/applications/data-governance/ui");
}

function mountBundle(app: Express, mountPath: string, dist: string): void {
  app.use(
    mountPath,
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
  const indexFile = path.join(dist, "index.html");
  app.get(`${mountPath}/*`, (req: Request, res: Response) => {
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
    // The module is loaded as the reader: the panel hands over the session it exchanged,
    // so the page stores it before the application boots (no second sign-in).
    const handed = typeof req.query.datagovSession === "string" ? req.query.datagovSession : "";
    if (handed && /^[A-Za-z0-9._-]{20,4096}$/.test(handed)) {
      const script = `<script>try{localStorage.setItem('accessToken',${JSON.stringify(handed)});window.__DATAGOV_EMBED_CONTEXT__=Object.freeze({origin:location.origin,token:${JSON.stringify(handed)}});}catch(e){}</script>`;
      html = html.includes("</head>") ? html.replace("</head>", script + "</head>") : script + html;
    }
    // The panel covers the frame until the workbench paints its shell. Announce readiness
    // from here because the bundle itself never talks to its host before the first render.
    const readyToken = typeof req.query.datagovPreviewReady === "string" ? req.query.datagovPreviewReady : "";
    if (readyToken && /^[A-Za-z0-9._-]{8,128}$/.test(readyToken)) {
      const ready = `<script>(function(){var token=${JSON.stringify(readyToken)};if(!token||window.parent===window)return;var origin=location.origin;window.__DATAGOV_EMBED_CONTEXT__=Object.freeze({origin:origin,token:token});function post(){try{window.parent.postMessage({type:'datagov:workbench-ready',token:token},origin);}catch(e){}}var observer=new MutationObserver(check);function check(){var shell=document.querySelector('.project-shell');if(!shell||!shell.getClientRects().length)return;observer.disconnect();requestAnimationFrame(post);}observer.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden']});check();setTimeout(post,8000);})();</script>`;
      html = html.includes("</head>") ? html.replace("</head>", ready + "</head>") : ready + html;
    }
    res.type("html").send(html);
  });
}

export function mountGovernanceUi(app: Express): void {
  const dist = governanceUiDist();
  // The data-sync bundle is nested under the workbench path, so it must be mounted first.
  mountBundle(app, `${MOUNT}/sync`, path.join(dist, "sync"));
  mountBundle(app, MOUNT, dist);
}
