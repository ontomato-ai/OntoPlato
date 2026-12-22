import {expect,it} from "vitest";
import {fileURLToPath} from "node:url";
import {SkillScanner} from "../../../core/skills/discovery/scanner";
import { readBuiltinApplication } from "./fixtures";
it("wires the dashboards application to its builtin panel and keeps the headless CLI skill public",async()=>{
  const app=readBuiltinApplication("dashboards");
  expect(app?.framePanelId).toBe("builtin-product-platform-frame");
  expect(app?.declaration.panelUses).toEqual([expect.objectContaining({
    id:"dashboards-main",
    pageKey:"dashboards",
    panelId:"builtin-product-dashboards",
    path:"/dashboards",
  })]);
  const skills=await new SkillScanner(fileURLToPath(new URL("../../../../../../skills/en",import.meta.url)),true).scan();
  expect(skills.find(skill=>skill.id==="ontoplato-dashboard")).toMatchObject({id:"ontoplato-dashboard",isPublic:true});
});
