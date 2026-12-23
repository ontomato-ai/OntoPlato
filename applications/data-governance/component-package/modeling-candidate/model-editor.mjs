import {computed,ref,nextTick} from 'vue';
import {graphSnapshot} from './graph-data.mjs';

export function modelSnapshot(nodes,edges,attributes){
  const raw=graphSnapshot(nodes,edges);
  const empty=[nodes,edges].every(r=>r.status==='empty'||(r.status==='ready'&&Array.isArray(r.value)))&&(nodes.status==='empty'||!nodes.value.length);
  if(raw.message&&!empty)return {...raw,classes:[],relationships:[],domains:[],blocked:true};
  const fieldsReady=attributes.status==='empty'||(attributes.status==='ready'&&Array.isArray(attributes.value));
  const map=new Map();
  for(const a of attributes.status==='ready'&&fieldsReady?attributes.value:[]){
    const f=a.fields||{}; if(!f.className||!f.name)continue;
    if(!map.has(f.className))map.set(f.className,[]);
    map.get(f.className).push({...f,key:a.primaryKey,alias:a.label||f.name,isKey:a.outputs?.isPrimaryKey===true||String(f.primaryKey)==='true'});
  }
  const classes=(raw.classes||[]).map(c=>({...c,attributes:map.get(c.class_name)||[]}));
  const relationships=(raw.relationships||[]).map(e=>({...e,edge_name:e.relationship_key,edge_alias:e.showName||e.relation_name||e.relationship_key}));
  return {classes,relationships,domains:raw.domains||[],fieldsReady,message:raw.message};
}
export function resourceList(graph){
  if(graph.blocked)return [];
  const row=(kind,id,label,type,className,focus,record)=>({key:kind+':'+id,id,label,title:label,type,focus,record,ref:{className:'platform:'+className,primaryKey:id}});
  const all=graph.classes.flatMap(c=>[row('node',c.class_name,c.class_alias,'ontology_object','ObjectType',c.class_name,c),...c.attributes.map(a=>row('attr',a.key,c.class_alias+'.'+a.alias,'ontology_attribute','Attribute',c.class_name,a))]);
  for(const e of graph.relationships)all.push(row('edge',e.relationship_key,e.edge_alias,'ontology_relationship','Relationship',null,e));
  const counts=new Map();for(const x of all)counts.set(x.label,(counts.get(x.label)||0)+1);
  for(const x of all)if(counts.get(x.label)>1)x.title=x.label=x.label+'（'+(x.type==='ontology_attribute'?x.focus+'.'+x.record.name:x.id)+'）';
  return all;
}
export function mentions(text,resources){
  const found=new Set(),list=[...resources].sort((a,b)=>b.label.length-a.label.length);
  for(let i=text.indexOf('@');i>=0;i=text.indexOf('@',i+1)){
    const match=list.find(r=>text.startsWith(r.label,i+1)&&/^[\s，。！？：；、,.!?;:()（）@]?$/.test(text.charAt(i+1+r.label.length)));
    if(match){found.add(match);i+=match.label.length}
  }
  return [...found];
}
export function manualProjection(g, sourceTables = [], rules = []){
  const domains=g.domains.map(d=>({...d,key:d.id}));
  if(g.classes.some(c=>!c.domain))domains.push({key:'__unassigned__',name:'未分组'});
  const tables=sourceTables.map(table=>({
    id:'t:'+table.key,key:table.key,name:table.tableName,alias:table.tableAlias||table.tableName,
    datasourceId:String(table.datasourceId),datasourceName:table.datasourceName||'',domainKey:'ds:'+table.datasourceId,
  }));
  for(const table of sourceTables){
    const key='ds:'+table.datasourceId;
    if(!domains.some(domain=>domain.key===key))domains.push({key,name:table.datasourceName||('数据来源 '+table.datasourceId),color:'#94a3b8'});
  }
  const tableLookup=new Map(sourceTables.map(table=>[`${String(table.datasourceId)}::${String(table.tableName).toLowerCase()}`,table]));
  const counts=new Map(),tableTargets=new Map(),objectTables=new Map();
  for(const rule of rules){if(!rule||rule.removed||rule.mode==='field_ignore')continue;for(const source of rule.sources||[]){const table=tableLookup.get(`${String(source.datasourceId)}::${String(source.tableName||'').toLowerCase()}`);if(!table)continue;for(const target of rule.targets||[]){if(!g.classes.some(c=>c.class_name===target.className))continue;const key=`${table.key}\x1f${target.className}`;counts.set(key,(counts.get(key)||0)+1);if(!tableTargets.has(table.key))tableTargets.set(table.key,new Set());tableTargets.get(table.key).add(target.className);if(!objectTables.has(target.className))objectTables.set(target.className,new Set());objectTables.get(target.className).add(table.key)}}}
  const edges=[];for(const [key,weight] of counts){const [tableKey,className]=key.split('\x1f');const table=sourceTables.find(row=>row.key===tableKey);if(!table)continue;edges.push({from:'t:'+table.key,to:'o:'+className,weight,kind:'ok',draft:false,semantic:objectTables.get(className)?.size>1?'merge':tableTargets.get(table.key)?.size>1?'split':''})}
  return {domains,tables,edges,objects:g.classes.map(c=>({id:'o:'+c.class_name,className:c.class_name,name:c.class_name,alias:c.class_alias,domainKey:c.domain||'__unassigned__',attrs:g.fieldsReady?c.attributes.length:undefined,modes:[]})),relations:g.relationships.map(e=>({...e,key:e.relationship_key,name:e.edge_alias,from:'o:'+e.from_class,to:'o:'+e.to_class}))};
}
const kinds={node:['对象','ObjectType'],attr:['属性','Attribute'],edge:['关系','Relationship']};
const defaults={node:{className:'',primaryKeyName:'id',showName:'',classDesc:''},attr:{className:'',name:'',showName:'',type:'',attrDesc:'',enable:true,businessKey:false,primaryKey:false},edge:{relationship:'',fromclass:'',toclass:'',fromField:'',toField:'',desc:''}};
const fields={node:['showName','classDesc'],attr:['type','showName','attrDesc','enable','businessKey','primaryKey'],edge:['fromField','toField','desc']};
const label={className:'对象标识',primaryKeyName:'主键字段',showName:'显示名称',classDesc:'对象说明',name:'属性标识',type:'属性类型',attrDesc:'属性说明',enable:'启用',businessKey:'业务键',primaryKey:'主键',relationship:'关系标识',fromclass:'起点对象',toclass:'终点对象',fromField:'起点属性',toField:'终点属性',desc:'关系说明'};
export function checkedValues(kind,v,g,original){
  if(g.blocked||!Object.hasOwn(defaults,kind))throw Error('当前模型不可用');
  const out={};
  for(const key of original?fields[kind]:Object.keys(defaults[kind])){
    if(typeof defaults[kind][key]==='boolean'){out[key]=Boolean(v[key]);continue}
    out[key]=String(v[key]??'').trim();
    if(!out[key]&&!['desc','attrDesc','classDesc','showName'].includes(key))throw Error('请填写'+label[key]);
  }
  if(!original&&kind==='node'&&g.classes.some(c=>c.class_name===out.className))throw Error('对象标识已存在');
  if(kind==='attr'){
    const owner=g.classes.find(c=>c.class_name===v.className);
    if(!owner||!g.fieldsReady)throw Error('无法确认所属对象和属性');
    if(!original&&owner.attributes.some(a=>a.name===out.name))throw Error('该对象下的属性标识已存在');
  }
  if(kind==='edge'){
    if(!original&&g.relationships.some(r=>r.relationship_key===out.relationship))throw Error('关系标识已存在');
    for(const side of ['from','to'])if(!g.fieldsReady||!g.classes.find(c=>c.class_name===v[side+'class'])?.attributes.some(a=>a.name===out[side+'Field']&&String(a.enable)!=='false'))throw Error('请重新选择可见且已启用的关联字段');
  }
  return out;
}
export function createModelEditor({graph,member,host,targets,focus,notice,refresh}){
  const form=ref(null),saving=ref(false),opening=ref(false),error=ref('');
  const options=computed(()=>graph.value.classes.map(c=>({label:c.class_alias+' · '+c.class_name,value:c.class_name})));
  function attrs(id){return (graph.value.classes.find(c=>c.class_name===id)?.attributes||[]).filter(a=>String(a.enable)!=='false').map(a=>({label:a.alias+' · '+a.name,value:a.name}))}
  async function open(kind,seed={},original=null){
    if(opening.value||saving.value||form.value||graph.value.blocked)return;
    opening.value=true;error.value='';notice.value='';
    try{
      const name=(original?'edit':'new')+kinds[kind][1];
      const objectType='platform:'+kinds[kind][1];
      const refTarget=original?{className:objectType,primaryKey:original.id}:null;
      if(original){
        if(!await targets[kind].set(refTarget))throw Error('无法选择编辑目标');
        await nextTick();if(targets[kind].value.value?.primaryKey!==original.id)throw Error('编辑目标已变化');
      }
      const result=await member.data.read(name+'Form',{},original?{[kind+'Target']:refTarget}:{});
      if(result.status!=='ready'||!result.value?.values)throw Error(result.status==='forbidden'?'当前账号没有建模权限':'平台表单暂不可用，请刷新后重试');
      const spec=result.value;
      const values={...defaults[kind],...spec.values,...seed};
      if(original){const r=original.record;
        if(kind==='attr')values.className=r.className;
        if(kind==='edge'){values.fromclass=r.from_class;values.toclass=r.to_class}
      }
      const typeField=spec.fields?.find?.(f=>f.path==='/type');
      const types=(typeField?.control?.options||typeField?.options||[]).map(x=>typeof x==='string'?{label:x,value:x}:x);
      form.value={kind,name,objectType,original,values,types,title:(original?'编辑':'新建')+kinds[kind][0],keys:(original?fields[kind]:Object.keys(defaults[kind])).filter(key=>label[key])};
    }catch(e){notice.value=e.message}finally{opening.value=false}
  }
  function change(key,value){const v=form.value.values;v[key]=value;if(key==='fromclass'||key==='toclass')v[key.slice(0,-5)+'Field']=''}
  async function save(){
    if(!form.value||saving.value)return;
    const {kind,original,name,objectType,values:v}=form.value;
    saving.value=true;error.value='';let sent=false;
    try{
      if(original&&(!resourceList(graph.value).some(r=>r.key===original.key)||targets[kind].value.value?.primaryKey!==original.id))throw Error('目标已变化，请刷新后重新选择');
      const values=checkedValues(kind,v,graph.value,original);
      const target=original?{kind:'object',objectType,primaryKey:original.id}:{kind:'draft'};
      const input=original?{values,submittedFields:Object.keys(values).map(k=>'/'+k)}:{values};
      const receipt=await host.instance.writeOperation(name,{call:{target,input}});
      if(receipt?.decision==='cancel')return;
      const outcome=receipt?.response?.outcome;
      if(outcome?.kind!=='success')throw Error(outcome?.errors?.map(x=>x.message).join('；')||outcome?.message||receipt?.response?.message||'平台未确认写入，请先刷新核实');
      sent=true;form.value=null;
      const key=original?.id||outcome.created?.primaryKey||(kind==='node'?v.className:kind==='edge'?v.relationship:JSON.stringify([v.className,v.name]));
      await refresh();await nextTick();
      const item=resourceList(graph.value).find(r=>r.key===kind+':'+key);
      if(!item||!Object.keys(values).every(k=>{
        if(['primaryKey','businessKey','enable'].includes(k))return true;
        const actual=k==='showName'&&kind==='attr'?item.record.alias:k==='relationship'?item.id:k==='className'&&kind==='node'?item.id:item.record[k];
        return String(actual??'')===String(values[k]);
      }))throw Error('回读内容未匹配');
      await focus(item);notice.value='已保存并回读：'+item.label;
    }catch(e){if(sent)notice.value='平台已接收，尚未确认最新模型，请刷新核对，避免重复提交';else error.value=e.message}
    finally{saving.value=false}
  }
  return {form,saving,opening,error,open,save,attrs,options,change,label};
}
