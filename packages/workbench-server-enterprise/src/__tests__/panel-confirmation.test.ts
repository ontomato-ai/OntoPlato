import { afterEach, expect, it, vi } from "vitest";
import { panelConfirmation } from "@ontomato/workbench-server/services/product-panels/confirmation";
vi.mock("@ontomato/workbench-server/config/application",()=>({config:{dataQuery:{baseUrl:"http://identity.test"}}}));
afterEach(()=>{vi.unstubAllGlobals();});
it.each([
  ["zh-CN", "是否以“张三”的身份，对“库存日报”执行“立即运行”？", "不执行", "执行这项操作", "除非你选择执行，否则不会运行这项操作。"],
  ["en", "Run “立即运行” on “库存日报” as 张三?", "Do not execute", "Execute this operation", "This operation will not run unless you choose to execute it."],
])("uses the initiating request's language (%s) and the identity owner's display name",async(locale,message,decline,approve,assumption)=>{
 const read=vi.fn(async(url:string,init:NonNullable<Parameters<typeof fetch>[1]>)=>{
   expect(new URL(url).searchParams.get("selected")).toBe("executor-id");
   expect(new Headers(init.headers).get("tk")).toBe("initiator-token");
   return Response.json({canSetExecutionUser:false,users:[],selected:{id:"executor-id",name:"张三",available:true}});
 });vi.stubGlobal("fetch",read);
 expect(await panelConfirmation({token:"initiator-token",locale},{operation:"立即运行",target:"库存日报",executionUserId:"executor-id",initiatorName:"发起人"})).toEqual({
   message,defaultAssumption:assumption,options:[{label:decline,isDefault:true},{label:approve}],
 });
 expect(read).toHaveBeenCalledTimes(1);
});

it("uses the authenticated human's display name without querying a member directory in self mode",async()=>{
 const read=vi.fn();vi.stubGlobal("fetch",read);
 expect((await panelConfirmation({token:"initiator-token",locale:"zh-CN"},{operation:"立即运行",target:"库存日报",executionUserId:null,initiatorName:"李四"})).message)
   .toBe("是否以“李四”的身份，对“库存日报”执行“立即运行”？");
 expect(read).not.toHaveBeenCalled();
});
