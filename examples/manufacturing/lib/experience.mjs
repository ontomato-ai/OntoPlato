import crypto from 'node:crypto';
import { waitFor } from './client.mjs';

export async function runExperience(client, state, save) {
  if (!state.agentId) throw Error('Install the sample first');
  if (!state.experience) {
    const sessionId=crypto.randomUUID(),runId=crypto.randomUUID();
    await client.request('/api/assistant/sessions',{agentId:state.agentId},'POST',{'Idempotency-Key':sessionId});
    await client.request(`/api/assistant/sessions/${sessionId}`,{title:'制造经营体验｜报告、PPT与仪表盘'},'PATCH');
    state.experience={sessionId,runId,status:'created',boards:{},cards:{}};save();
  }
  const e=state.experience;
  if(e.status==='created') {
    await client.request(`/api/assistant/sessions/${e.sessionId}/runs`,{message:`请完成制造经营示例分析，产物保存 outputs/：
1. 使用 ontoplato-query 的 run-metric 实际运行以下已发布指标，先读取当前 revision，保存正式数据集。指标ID映射：${JSON.stringify(state.metrics)}。
2. 根据数据写 outputs/reports/manufacturing/report.md 并执行 work/report-review.json 自审。2026年1—11月有效订单口径，解释华东销售与毛利、供应商延期、库存初筛和未完成工单。保留虚构数据、快照2026-12-06、客户地区与工厂地区、12月排除、停机可能重叠等限制。
3. 按 ontoplato-report 生成同目录 report.pptx。白底深蓝标题蓝色强调线，Python标准库直接写OOXML，可编辑形状图表；不得安装pip或python-pptx。
4. 按 ontoplato-chart 从上述正式数据集生成三个图表：outputs/growth.chart.json（monthly_regions四地区月度订单净额折线图）；outputs/supply.chart.json（supplier平均延期天数横向柱图）；outputs/equipment.chart.json（alerts工厂高温告警柱图）。先读真实列名，保留原始指标来源，不重算业务指标。
只生成并交付这些文件和正式数据集，不创建仪表盘、不探测产物接口。安装器会在本次运行结束后读取平台登记的真实产物ID并保存仪表盘。不要执行维修动作、启用定时任务、发布应用。`},'POST',{'Idempotency-Key':e.runId});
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
    {key:'growth',name:'DEMO｜经营增长驾驶舱',dataset:'monthly_regions'},
    {key:'supply',name:'DEMO｜供应链与库存风险',dataset:'inventory'},
    {key:'equipment',name:'DEMO｜设备运维驾驶舱',dataset:'open_work'},
  ];
  e.boards??={};e.cards??={};
  for(const plan of plans){
    const chart=artifact(`/${plan.key}.chart.json`);
    const matching=datasets.filter(d=>d.metricId===state.metrics[plan.dataset]);
    if(!matching.length)throw Error(`No formal dataset for ${plan.dataset}`);
    const dataset=matching.at(-1).artifact;
    if(!e.boards[plan.key]){
      const matches=(await client.request('/api/dashboards')).filter(b=>b.name===plan.name);
      if(matches.length>1)throw Error(`Ambiguous dashboard: ${plan.name}`);
      if(matches.length){
        const board=await client.request('/api/dashboards/'+matches[0].id);
        if(board.groups.some(g=>(g.charts?.length??0)+(g.metrics?.length??0)+(g.tables?.length??0)>0))throw Error('Existing dashboard has content; inspect before adopting');
        const groupId=crypto.randomUUID();
        await client.request('/api/dashboards/modifyLayout',{id:board.id,groups:[{id:groupId,title:plan.name,charts:[],metrics:[],tables:[]}]});
        e.boards[plan.key]={id:board.id,groupId};
      }else{
        const created=await client.request('/api/dashboards/create-from-dataset',{sessionId:e.sessionId,datasetArtifactId:dataset.id,name:plan.name});
        e.boards[plan.key]={id:created.dashboardId??created.id,groupId:created.groupId};
        e.cards[plan.key+':table']=true;
      }
      save();
    }
    const target=e.boards[plan.key];
    if(!target.groupId){const d=await client.request('/api/dashboards/'+target.id);target.groupId=d.groups[0]?.id;if(!target.groupId)throw Error('Created dashboard has no group');save();}
    if(!e.cards[plan.key+':table']){
      await client.request('/api/dashboards/add-dataset',{sessionId:e.sessionId,datasetArtifactId:dataset.id,dashboardId:target.id,groupId:target.groupId});
      e.cards[plan.key+':table']=true;save();
    }
    if(!e.cards[plan.key+':chart']){
      await client.request('/api/dashboards/add-chart-file',{source:{sessionId:e.sessionId,runId:chart.runId??sourceRunId,artifactId:chart.id},target:{dashboardId:target.id,groupId:target.groupId}});
      e.cards[plan.key+':chart']=true;save();
    }
    const board=await client.request('/api/dashboards/'+target.id);
    const groups=board.groups.map(g=>({id:g.id,title:g.title,charts:g.charts.map(c=>({id:c.id,layout:{colSpan:24,rowSpan:1}})),metrics:g.metrics.map(c=>({id:c.id,layout:{colSpan:12,rowSpan:1}})),tables:(g.tables??[]).map(c=>({id:c.id,layout:{colSpan:24,rowSpan:1}}))}));
    await client.request('/api/dashboards/modifyLayout',{id:target.id,groups});
    for(const g of board.groups)for(const c of [...g.charts,...g.metrics,...(g.tables??[])])await client.request('/api/dashboards/query-card',{dashboardId:board.id,cardId:c.id});
  }
  e.status='verified';state.dashboards=plans.map(p=>({id:e.boards[p.key].id,name:p.name}));save();
  await client.request('/api/platform/home/favorites',{items:[{kind:'agent',id:state.agentId},{kind:'application',id:'dashboards'},{kind:'application',id:'app-builder'}]},'PUT');
  await client.request('/api/platform/home/dashboards',{ids:state.dashboards.map(b=>b.id)},'PUT');
  console.log('Verified real report/PPT artifacts and all saved dashboard cards.');
}
