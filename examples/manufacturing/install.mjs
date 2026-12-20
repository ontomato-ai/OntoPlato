import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { spawnSync } from 'node:child_process';
import { Client, waitFor } from './lib/client.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const read = file => JSON.parse(fs.readFileSync(path.join(root, file), 'utf8'));
const { values: args } = parseArgs({ options: {
  url: { type: 'string' }, state: { type: 'string' }, 'create-domain': { type: 'boolean' },
  'db-container': { type: 'string' }, 'db-host': { type: 'string', default: 'postgres' },
  'approve-knowledge': { type: 'boolean' }, verify: { type: 'boolean' }, experience: { type: 'boolean' },
  help: { type: 'boolean' }, 'prepare-only': { type: 'boolean' },
} });
if (args.help) {
  console.log('node examples/manufacturing/install.mjs --url URL --state OUTSIDE_REPO/state.json --create-domain --db-container NAME [--approve-knowledge]\nRepeat without --create-domain to resume. Add --verify for read-only verification or --experience to generate real reports and pin them to personal boards with the configured model. Credentials: ONTOMATO_USERNAME / ONTOMATO_PASSWORD, or ONTOMATO_TK / ONTOMATO_API_KEY for an existing empty domain.');
  process.exit(0);
}
if (!args.url || !args.state) throw Error('--url and --state are required');
const statePath = path.resolve(args.state);
const candidateRepository = path.resolve(root, '../..');
const repository = fs.existsSync(path.join(candidateRepository, 'pnpm-workspace.yaml')) ? candidateRepository : root;
if (statePath === repository || statePath.startsWith(repository + path.sep)) throw Error('Keep private installation state outside the repository');
fs.mkdirSync(path.dirname(statePath), { recursive: true, mode: 0o700 });
const lock = statePath + '.lock';
const lockFd = fs.openSync(lock, 'wx', 0o600);
process.on('exit', () => { try { fs.unlinkSync(lock); } catch {} });
let state = fs.existsSync(statePath) ? JSON.parse(fs.readFileSync(statePath, 'utf8')) : { version: 1, url: args.url, metrics: {}, actions: {}, stages: {} };
if (state.url !== args.url || state.version !== 1) throw Error('State belongs to another URL or package version');
const save = () => { fs.writeFileSync(statePath + '.tmp', JSON.stringify(state, null, 2), { mode: 0o600 }); fs.renameSync(statePath + '.tmp', statePath); fs.chmodSync(statePath, 0o600); };
const client = new Client(args.url, process.env.ONTOMATO_API_KEY ? { 'X-API-Key': process.env.ONTOMATO_API_KEY } : { tk: process.env.ONTOMATO_TK ?? '' });
function command(program, argv, input) {
  const r = spawnSync(program, argv, { input, encoding: 'utf8', maxBuffer: 24 * 1024 * 1024 });
  if (r.error || r.status !== 0) throw Error(`${program} failed (exit ${r.status}); check local database/tool availability`);
  return r.stdout;
}
const stamp = crypto.createHash('sha256').update(statePath).digest('hex').slice(0,12);
const output = path.join(path.dirname(statePath), 'manufacturing-data');
const stage = async (key, run) => { if (state.stages[key]) return; console.log(`Installing ${key}…`); await run(); state.stages[key] = true; save(); };
function explanationReady(value) {
  if(value.explanationStatus==='failed')throw Error('Function explanation failed; inspect the function in the capability editor');
  return value.explanationStatus==='ready';
}
async function verify() {
  const schema = await client.api('/admin/getSchema');
  if ((schema.classDefs ?? []).length !== 11 || Object.keys(schema.relationshipDefs ?? {}).length !== 14) throw Error('Ontology counts do not match the sample');
  const totals = await client.api('/metricView/execute', { id: state.metrics.overview, param: {} });
  const row = totals[0];
  if (!row || Number(row.order_count) !== 2035 || Math.abs(Number(row.order_amount)-382568129.8)>0.01 || Math.abs(Number(row.gross_profit)-122784267.37)>0.01) throw Error('Business totals do not match the fixed sample');
  for (const [key, count] of [['inventory',29],['open_work',13],['region_pivot',11],['region_margin',4],['monthly_regions',44]]) {
    const rows = await client.api('/metricView/execute', { id: state.metrics[key], param: {} });
    if (rows.length !== count) throw Error(`${key}: expected ${count} rows, found ${rows.length}`);
  }
  for (const id of Object.values(state.actions)) {
    const action = await client.api('/action/queryById', { id });
    if (action.status !== 'PUBLISHED' || action.approvalMode !== 'human' || !action.frozenWriteClasses?.includes('work_order')) throw Error('Action publication boundary differs from the sample');
  }
  for(const id of state.schedules??[]) {
    const task=await client.api('/platform/triggers/'+id);
    if(task.enabled!==false)throw Error('Sample schedules must remain paused during verification');
  }
  const knowledge=await client.api('/admin/getBussinessKnowledge',{});
  for(const item of read('assets/knowledge.json'))if(!knowledge[`${item.id}-${stamp}`])throw Error('Sample knowledge is missing');
  state.verifiedAt = new Date().toISOString(); save();
  console.log('Verified: 11 classes, 14 relationships, 2,035 valid orders, 29 inventory risks, 13 open work orders.');
}
try {
  if (state.admin && state.domainId) await client.login(state.admin.username, state.admin.password, state.domainId);
  else if (process.env.ONTOMATO_USERNAME && process.env.ONTOMATO_PASSWORD) await client.login(process.env.ONTOMATO_USERNAME, process.env.ONTOMATO_PASSWORD);
  if (args['create-domain'] && !state.domainId) {
    // Record generated identity before creating, so ambiguous outcomes cannot create another domain.
    state.admin ??= { username: `sample_${stamp}`, password: crypto.randomBytes(24).toString('base64url') };
    state.domainName = `Manufacturing Sample ${stamp}`; save();
    const existing = await client.api('/domain/list', {});
    if (existing.some(d => d.domainName === state.domainName)) throw Error('A matching domain exists; inspect it before adopting it');
    const domain = await client.api('/domain/create', { domainName: state.domainName, domainDesc: 'Fictional manufacturing sample. Safe to remove as a whole.', adminLoginCode: state.admin.username, adminPassword: await client.encrypt(state.admin.password) });
    state.domainId = domain.id; save();
    await client.login(state.admin.username, state.admin.password, state.domainId);
  }
  if (!state.domainId) {
    const meta = await client.api('/domain-config/metadata'); state.domainId = meta.domainId; save();
  }
  if (args.verify) { await verify(); process.exitCode = 0; }
  else if (args.experience) {
    await verify();
    const { runExperience } = await import('./lib/experience.mjs');
    await runExperience(client, state, save);
  } else {
    await stage('empty-domain', async () => {
      const schema = await client.api('/admin/getSchema');
      const metrics = await client.api('/metricView/queryList', {});
      const actions = await client.api('/action/queryList', {});
      const { boards } = await client.request('/api/platform/home/boards');
      if ((schema.classDefs ?? schema.classList ?? []).length || metrics.length || actions.length || boards.length) throw Error('Install only into an empty, dedicated domain');
    });
    command('python3', [path.join(root, 'generate.py'), '--output', output]);
    await stage('database', async () => {
      if (!args['db-container'] || !/^[a-zA-Z0-9_.-]+$/.test(args['db-container']) || !/^[a-zA-Z0-9_.-]+(?::\d+)?$/.test(args['db-host'])) throw Error('Provide a database container name and host reachable from Data Engine');
      state.database ??= { name: `sample_${stamp}`, user: `sample_${stamp}`, password: crypto.randomBytes(24).toString('base64url') }; save();
      const d=state.database;
      const psql = (database, sql) => command('docker',['exec','-i',args['db-container'],'sh','-c',`exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d ${database}`],sql);
      const exists=psql('postgres',`SELECT datname FROM pg_database WHERE datname='${d.name}';`);
      if (exists.includes(d.name)) throw Error('Sample database already exists after an incomplete install; inspect it before retrying');
      psql('postgres',`CREATE ROLE ${d.user} LOGIN PASSWORD '${d.password}';\nCREATE DATABASE ${d.name} OWNER ${d.user};\n`);
      psql(d.name,fs.readFileSync(path.join(output,'dataset.sql'),'utf8')+`\nGRANT ALL ON ALL TABLES IN SCHEMA public TO ${d.user};\n`);
      const config={type:'postgresql',url:`jdbc:postgresql://${args['db-host']}:5432/${d.name}?currentSchema=public`,user:d.user,password:d.password};
      await client.api('/businessConfig/testDataAdapter',config); await client.api('/businessConfig/useDataAdapter',config);
    });
    await stage('ontology',async()=>{await client.api('/admin/setSchema',JSON.parse(fs.readFileSync(path.join(output,'ontomap.json'),'utf8')));});
    if (args['prepare-only']) { console.log('Data and ontology prepared. Configure Models in this sample domain, then rerun without --prepare-only.'); process.exit(0); }
    for(const [key,definition] of Object.entries(read('assets/metrics.json'))) {
      await stage(`metric:${key}`,async()=>{
        const existing=(await client.api('/metricView/queryList',{})).filter(x=>x.name===definition.name);
        if(existing.length>1)throw Error(`Ambiguous metric ${key}`);
        const metric=existing[0] ? await client.api('/metricView/queryById',{id:existing[0].id}) : await client.api('/metricView/save',definition);
        state.metrics[key]=metric.id;save();
        await client.api('/function/reExplain',{ids:[metric.function.id],missingOnly:false});
        await waitFor(()=>client.api('/function/queryById',{id:metric.function.id}),explanationReady,`metric ${key}`);
        await client.api('/metricView/setStatus',{ids:[metric.id],status:'PUBLISHED',publicationAccess:{kind:'domain'}});
        const actual=await client.api('/metricView/queryById',{id:metric.id});if(actual.status!=='PUBLISHED')throw Error(`Publication refused: ${key}`);
      });
    }
    for(const [key,definition] of Object.entries(read('assets/actions.json'))) {
      await stage(`action:${key}`,async()=>{
        const existing=(await client.api('/action/queryList',{})).filter(x=>x.name===definition.name);
        if(existing.length>1)throw Error(`Ambiguous action ${key}`);
        const a=existing[0] ? await client.api('/action/queryById',{id:existing[0].id}) : await client.api('/action/save',definition);
        state.actions[key]=a.id;save();
        await client.api('/function/reExplain',{ids:[a.function.id],missingOnly:false});
        await waitFor(()=>client.api('/function/queryById',{id:a.function.id}),explanationReady,`action ${key}`);
        const rows=JSON.parse(fs.readFileSync(path.join(output,'data.json'),'utf8')).work_order;
        const row=rows.find(r=>key==='start_work'?r.status==='Awaiting Assignment':r.status!=='Completed'&&r.priority==='P2');
        const sample={objDatas:[{className:'work_order',rows:[row]}],relDatas:[],vectorDatas:[]};
        const test=async data=>client.api('/action/trial',{id:a.id,sample:data,parameters:{work_order_id:row.id}});
        if(!(await test(sample)).passed)throw Error('Positive sandbox trial failed');
        if((await test({...sample,objDatas:[{className:'work_order',rows:[{...row,status:'Completed'}]}]})).passed)throw Error('Negative sandbox trial unexpectedly passed');
        if(!(await test(sample)).passed)throw Error('Final sandbox trial failed');
        await client.api('/action/setStatus',{ids:[a.id],status:'PUBLISHED',publicationAccess:{kind:'domain'}});
      });
    }
    await stage('knowledge',async()=>{
      const items=read('assets/knowledge.json').map(item=>({...item,id:`${item.id}-${stamp}`})); const base='/ontology/ai/knowledge-governance';
      const w=await client.request('/api/data-query'+base+'/skill-runs',{message:JSON.stringify(items)},'POST',{'Idempotency-Key':crypto.randomUUID()});
      const act=(name,body)=>client.request(`/api/data-query${base}/${w.id}/runs/${w.runId}/actions/${name}`,body,'POST',{'X-Ontomato-Session-Id':w.sessionId,'X-Ontomato-Run-Id':w.runId});
      try {const source=await act('read_input',{});await act('import_knowledge',{items:items.map(x=>({...x,sourceIds:[source.sourceId]}))});}
      finally {await client.request(`/api/data-query${base}/${w.id}/skill-runs/${w.runId}/close`,{},'POST');}
    });
    if(args['approve-knowledge']) await stage('knowledge-approved',async()=>{for(const item of read('assets/knowledge.json'))await client.api('/admin/editBussinessKnowledge',{knowledgeID:`${item.id}-${stamp}`,status:1});});
    await stage('agent',async()=>{
      const defs=await client.request('/api/assistant/agent-definitions');
      const list=Array.isArray(defs)?defs:defs.agents??defs.items??[];
      const found=list.find(a=>a.name==='Manufacturing Demo Assistant');
      if(found){state.agentId=found.id;return;}
      const agent=await client.request('/api/assistant/agent-definitions',{name:'Manufacturing Demo Assistant',description:'Explore queries, analysis, presentations, charts for personal boards, and controlled maintenance actions.',icon:null,enabled:true,systemPrompt:'You are the Manufacturing Demo Assistant. All data is fictional, as of 2026-12-06. This year means 2026; use January-November for full-month comparisons. Reuse published DEMO metrics first. Follow business knowledge and skills, distinguish customer region from plant region, and do not describe inventory demand gaps as confirmed stockouts. Do not execute write actions unless the user requests them. Respond in English.',modelSelection:{modelId:null},skills:['ontoplato-analyst','ontoplato-query','ontoplato-report','ontoplato-chart'].map(name=>({namespace:{kind:'provider',provider:'platform'},name,...(name==='ontoplato-analyst'?{preload:true}:{})})),classNames:[],enabledMcpServiceIds:[],delegationTargets:null,sortOrder:3,executionUserId:null,publicationAccess:{kind:'domain'}},'POST',{'Idempotency-Key':crypto.randomUUID()});state.agentId=agent.id;
    });
    await stage('schedules',async()=>{
      state.schedules??=[];state.scheduleKeys??={};save();
      for(const [title,instruction] of [
        ['Inventory Risk Review','Which products have low stock? Show the top five and retain the inventory screening caveats.'],
        ['Maintenance Work Order Review','Which maintenance work orders remain open? Summarize by plant and explain priorities.'],
        ['Weekly Operations Review','Summarize sales and gross margin for January-November 2026 and identify regions requiring attention.'],
      ]) {
        state.scheduleKeys[title]??=crypto.randomUUID();save();
        const form=await client.api('/platform/triggers/applications/agents/form',{values:{agentId:state.agentId,instruction:instruction+' Use the fictional 2026-12-06 snapshot. Do not execute write actions.'},changedField:null,taskId:null,timeZone:'UTC'});
        if(!form.submittable)throw Error('Schedule form is not submittable');
        const task=await client.request('/api/data-query/platform/triggers?enabled=false',{title:'DEMO | '+title,description:'Fixed fictional snapshot; run manually for the demo. Paused by default.',targetKind:'application',appId:'agents',formRevision:form.formRevision,content:form.values,frequency:{kind:'weekly',weekday:1,time:'09:00'},timeZone:'UTC',notifyEmail:null},'POST',{'Idempotency-Key':state.scheduleKeys[title]});
        if(!state.schedules.includes(task.id))state.schedules.push(task.id);save();
      }
    });
    await verify();
    console.log(`Installed. Open ${args.url}/#/home in the new sample domain. Private credentials and receipt: ${statePath}`);
  }
} finally { fs.closeSync(lockFd); fs.unlinkSync(lock); }
