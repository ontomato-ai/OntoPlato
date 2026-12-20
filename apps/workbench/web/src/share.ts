import "element-plus/dist/index.css";
import "element-plus/theme-chalk/dark/css-vars.css";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@ontomato/platform-web/styles/style.css";
import "./edition/appearance.css";
import { reloadOnStaleBuild, startShareWeb } from "@ontomato/platform-web";

export function startShare() {
  reloadOnStaleBuild();
  startShareWeb();
}
