import crypto from 'node:crypto';
import { waitFor } from './client.mjs';

/**
 * Pins a verified conversation artifact to a personal board through the registered `personalBoards.pin` operation, as the
 * signed-in installer: the agent conversation declares it as `chat.pinToBoard`. Only the artifact reference and the target
 * travel; the server reads and verifies the artifact.
 */
async function pinToBoard(client, input) {
  const intent=await client.request('/api/panel-operations/intents',{applicationId:'agents',useId:'agents',operationId:'chat.pinToBoard',call:{target:null,input}},'POST');
  const answer=await client.request(`/api/panel-operations/intents/${encodeURIComponent(intent.intentId)}/dispatch`,{},'POST');
  if(answer.kind!=='dispatched'||answer.outcome?.kind!=='success')throw Error(`Pin to board failed (${answer.outcome?.code??answer.code??answer.kind})`);
  return answer.outcome.data;
}

export async function runExperience(client, state, save) {
  if (!state.agentId) throw Error('Install the sample first');
  if (!state.experience) {
    const sessionId=crypto.randomUUID(),runId=crypto.randomUUID();
    await client.request('/api/assistant/sessions',{agentId:state.agentId},'POST',{'Idempotency-Key':sessionId});
    await client.request(`/api/assistant/sessions/${sessionId}`,{title:'Manufacturing Demo | Reports, Presentations, and Personal Boards'},'PATCH');
    state.experience={sessionId,runId,status:'created',boards:{},cards:{}};save();
  }
  const e=state.experience;
  if(e.status==='created') {
    await client.request(`/api/assistant/sessions/${e.sessionId}/runs`,{message:`Complete the manufacturing operations demo analysis in English and save outputs/ artifacts:
1. Use ontoplato-query run-metric to execute the following published metrics. Read their current revisions first and save registered datasets. Metric IDs: ${JSON.stringify(state.metrics)}.
2. Write outputs/reports/manufacturing/report.md and complete work/report-review.json. Use valid orders for January-November 2026. Explain East region sales and gross margin, supplier delays, inventory screening risks, and open work orders. State the fictional-data notice, snapshot 2026-12-06, distinction between customer and plant regions, exclusion of December, and potentially overlapping downtime.
3. Use ontoplato-report to create report.pptx in the same directory. Use white backgrounds, dark blue headings, blue accents, and editable charts and shapes. Generate OOXML with the Python standard library; do not install pip packages or python-pptx.
4. Use ontoplato-chart and the registered datasets to create outputs/growth.chart.json (monthly net order value by four regions), outputs/supply.chart.json (supplier average delay, horizontal bars), and outputs/equipment.chart.json (high-temperature alerts by plant). Read actual field names first, retain metric provenance, and do not recalculate business metrics. All titles, labels, explanations, report text, and presentation text must be English; use USD for currency.
Generate and deliver these files and registered datasets only. Do not create boards or probe artifact APIs. After the run ends the installer will pin the registered artifacts to personal boards. Do not execute maintenance actions, enable schedules, or publish applications.`},'POST',{'Idempotency-Key':e.runId});
    e.status='submitted';save();
  }
  console.log(`Real generation session: ${client.url}/#/agents/chat?sessionId=${e.sessionId}`);
  await waitFor(()=>client.request(`/api/assistant/sessions/${e.sessionId}/runs/${e.runId}/chain`),x=>x.settled,'experience run',1800000);
  const snapshot=await client.request(`/api/assistant/sessions/${e.sessionId}`);
  if(snapshot.latestRun?.run?.errorMessage)throw Error('Experience run failed; inspect the saved session');
  const artifacts=snapshot.latestRun?.artifacts??[];
  const artifact=suffix=>{const matches=artifacts.filter(a=>a.path.endsWith(suffix));if(!matches.length)throw Error(`Missing real artifact: ${suffix}; inspect the saved session`);return matches.sort((a,b)=>(a.seq??0)-(b.seq??0)).at(-1);};
  artifact('/report.md');artifact('/report.pptx');
  const sourceRunId=snapshot.latestRun.run.id;
  const datasets=[];
  for(const entry of artifacts.filter(a=>a.path.endsWith('.dataset.json'))){
    const content=await client.request(`/api/assistant/sessions/${e.sessionId}/artifacts/${entry.id}/content`);
    if(content.recipe?.kind==='metric')datasets.push({artifact:entry,metricId:content.recipe.metricId});
  }
  const plans=[
    {key:'growth',name:'DEMO | Business Growth',dataset:'monthly_regions'},
    {key:'supply',name:'DEMO | Supply Chain and Inventory Risk',dataset:'inventory'},
    {key:'equipment',name:'DEMO | Equipment Maintenance',dataset:'open_work'},
  ];
  e.boards??={};e.cards??={};
  for(const plan of plans){
    const chart=artifact(`/${plan.key}.chart.json`);
    const matching=datasets.filter(d=>d.metricId===state.metrics[plan.dataset]);
    if(!matching.length)throw Error(`No formal dataset for ${plan.dataset}`);
    const dataset=matching.at(-1).artifact;
    if(!e.boards[plan.key]){
      const matches=(await client.request('/api/platform/home/boards')).boards.filter(b=>b.name===plan.name);
      if(matches.length>1)throw Error(`Ambiguous personal board: ${plan.name}`);
      if(matches.length){
        const [board]=matches;
        if(!board.available||!board.editable||board.layoutKind!=='standard')throw Error(`Existing board ${plan.name} cannot take pins; inspect it before adopting`);
        e.boards[plan.key]={panelId:board.panelId};
      }else{
        // The first pin creates the board tab under the plan's name.
        const pinned=await pinToBoard(client,{sessionId:e.sessionId,runId:dataset.runId??sourceRunId,artifactId:dataset.id,kind:'dataset',boardName:plan.name});
        e.boards[plan.key]={panelId:pinned.panelId};
        e.cards[plan.key+':table']=true;
      }
      save();
    }
    const target=e.boards[plan.key];
    if(!e.cards[plan.key+':table']){
      await pinToBoard(client,{sessionId:e.sessionId,runId:dataset.runId??sourceRunId,artifactId:dataset.id,kind:'dataset',boardPanelId:target.panelId});
      e.cards[plan.key+':table']=true;save();
    }
    if(!e.cards[plan.key+':chart']){
      const pinned=await pinToBoard(client,{sessionId:e.sessionId,runId:chart.runId??sourceRunId,artifactId:chart.id,kind:'chart',boardPanelId:target.panelId});
      if(pinned.panelId!==target.panelId)throw Error(`The chart for ${plan.name} landed on another board`);
      e.cards[plan.key+':chart']=true;save();
    }
  }
  const {boards}=await client.request('/api/platform/home/boards');
  const ours=plans.map(p=>boards.find(b=>b.panelId===e.boards[p.key].panelId));
  if(ours.some(b=>!b?.available))throw Error('A demo personal board is not available; inspect the personal workspace');
  e.status='verified';state.boards=plans.map(p=>({panelId:e.boards[p.key].panelId,name:p.name}));save();
  await client.request('/api/platform/home/favorites',{items:[{kind:'agent',id:state.agentId},{kind:'application',id:'app-builder'}]},'PUT');
  const panelIds=[...state.boards.map(b=>b.panelId),...boards.map(b=>b.panelId).filter(id=>!state.boards.some(b=>b.panelId===id))];
  await client.request('/api/platform/home/boards',{panelIds,selectedPanelId:state.boards[0].panelId},'PUT');
  console.log('Verified real report/PPT artifacts and pinned every chart and dataset to the demo personal boards.');
}
