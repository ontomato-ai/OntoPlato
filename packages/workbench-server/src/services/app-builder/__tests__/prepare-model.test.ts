import {expect,it,vi} from 'vitest';
const mocks=vi.hoisted(()=>({
  definition:vi.fn((..._args:unknown[])=>({})),
  skillCallbacks:vi.fn(async(..._args:unknown[])=>({businessCallbacks:{workbench:'declared'}})),
}));
vi.mock('../sdk',()=>({currentAppSdk:async()=>({version:'sdk'})}));
vi.mock('../../../platform/agent-runtime/runtime',()=>({runDefinition:mocks.definition}));
vi.mock('../../assistant/skills',()=>({
  publishPlatformSkillsForLocale:async(refs:unknown[])=>({
    skills:refs.map(skill=>({skill,digest:'a'.repeat(64)})),
    callbacks:new Set(['page-control','retrieval']),
  }),
  validateCurrentPageContext:async()=>null,
}));
vi.mock('../../assistant/prompts',()=>({effectiveSystemPrompt:()=>''}));
vi.mock('../../assistant/prepare',()=>({prepareSkillCallbacks:mocks.skillCallbacks}));
import {prepareAppBuilderRun} from '../prepare';
it('uses the app-builder selected model and declares the callbacks its skills name, as any agent',async()=>{
 const preparation={a:{id:'builder',kind:'app-builder',model_selection:{modelId:'provider/model',reasoningLevel:'low'}},session:{id:'session',workspace_id:'workspace'},turn:{id:'turn',created_at:new Date()},message:'Build',owner:{domainId:'domain',userId:'user'},credentials:{locale:'en',token:'human-secret'}} as Parameters<typeof prepareAppBuilderRun>[0];
 const run=await prepareAppBuilderRun(preparation);
 expect(mocks.definition.mock.calls[0][1]).toEqual({modelId:'provider/model',reasoningLevel:'low'});
 expect(mocks.definition.mock.calls[0][5]).toBe(true);
 expect(run.definition.delegationTargets).toEqual([]);
 expect(run).not.toHaveProperty("environment");
 expect(mocks.skillCallbacks).toHaveBeenCalledWith(new Set(['page-control','retrieval']),preparation);
 expect(run.businessCallbacks).toEqual({workbench:'declared'});
 expect(JSON.stringify(run)).not.toContain('human-secret');
});
