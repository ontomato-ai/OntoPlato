import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { withCompositionPaths } from './manual-composition.mjs'

// The design source is a build input only. Relative imports still resolve through
// the application's dependency graph and the panel's restricted API adapters.
export function manualSections({src,ui}) {
  const {parse,compileScript,compileTemplate}=ui('@vue/compiler-sfc')
  const path='views/project-workbench/manual-canvas/'
  const read=name=>{
    const source=readFileSync(resolve(src,name),'utf8').replaceAll('\r\n','\n')
    return name.startsWith(path) ? withCompositionPaths(name.slice(path.length),source) : source
  }
  const renders=new Map()
  const virtual=src+path+'ManualWorkspace.vue'
  const plugin={name:'gewu-manual-sections',enforce:'pre',
    resolveId(id){
      if(id==='gewu-manual-workspace')return virtual
      if(renders.has(id))return id
    },
    load(id){
      if(renders.has(id))return renders.get(id)
      if(id===virtual)return read(path+'ManualCanvasPage.vue')
      if(id===src+'utils/uuid.js')return read('utils/uuid.js')
      if(!id.includes('?') && id.startsWith(src+path) && existsSync(resolve(src,id.slice(src.length))))return read(id.slice(src.length))
    }
  }

  function split(code) {
    const descriptor=parse(code,{filename:virtual}).descriptor
    const {bindings}=compileScript(descriptor,{id:'manual-workspace'})
    const nodes=[]
    function visit(node){
      if(node.type===1)nodes.push(node)
      for(const child of node.children||[])visit(child)
    }
    visit(descriptor.template.ast)
    const imports=["import {defineComponent as defineSection,getCurrentInstance as sectionOwner} from 'vue'"]
    const parts=[]
    const edits=[]
    const sections={ManualHeader:'mcv-head',ManualSourceQueue:'mcv-queue',ManualModes:'mcv-modebar',ManualLineage:'mcv-canvas',ManualOntologyTree:'mcv-tree'}
    for(const [name,cls] of Object.entries(sections)){
      const matches=nodes.filter(n=>n.props.some(p=>p.name==='class'&&p.value?.content.split(/\s+/).includes(cls)))
      assert.equal(matches.length,1,'Expected one native '+cls)
      const node=matches[0]
      const id='gewu-native-'+name
      const render=compileTemplate({source:node.loc.source,id:name,filename:name+'.vue',compilerOptions:{bindingMetadata:bindings,hoistStatic:false}})
      assert(!render.errors.length,render.errors.join('\n'))
      const used=new Set(Array.from(render.code.matchAll(/\$setup(?:\.|\[")([\w$]+)/g),match=>match[1]))
      const vars=Object.keys(bindings).filter(k=>used.has(k)||node.loc.source.includes('ref="'+k+'"'))
      assert(vars.length>0,'No shared state for '+name)
      renders.set(id,render.code)
      imports.push('import { render as render'+name+' } from "'+id+'"')
      parts.push('const '+name+'=defineSection({name:"'+name+'",__scopeId:sectionOwner().type.__scopeId,setup:()=>({'+vars.join(',')+'}),render:render'+name+'})')
      edits.push({start:node.loc.start.offset,end:node.loc.end.offset,name})
    }
    for(const {start,end,name} of edits.sort((a,b)=>b.start-a.start))code=code.slice(0,start)+'<'+name+' />'+code.slice(end)
    const global=read('styles/global.css').match(/(?:^|\n)body\s*\{([^}]+)\}/)[1]
    const typography=global.split(';').filter(s=>/font-family:|line-height:|smoothing:/.test(s)).join(';')
    const border=read('styles/global.css').match(/--color-border:[^;]+;/)[0]
    const hostStyles='.mcv{'+border+typography+';box-sizing:border-box}.mcv *{box-sizing:border-box}.mcv-brand{line-height:normal}.mcv-row.is-field{padding-right:16px}.mcv-row.is-attr{padding-left:16px}.mcv-head-left{flex:1 1 auto;overflow-x:auto;scrollbar-width:thin}.mcv-head-left>*,.mcv-head-right,.mcv-btn{flex-shrink:0;white-space:nowrap}.mcv-head{overflow-x:auto}.mcv-card-title{grid-template-columns:minmax(0,1fr);line-height:normal}.mcv-port.is-left{cursor:crosshair}'
    return code.replace('</script>',imports.concat(parts).join('\n')+'\n</script>')+'\n<style scoped>'+hostStyles+'</style>'
  }
  return {plugin,split}
}