/**
 * Resolve a Markdown destination under the platform artifact contract. Relative
 * `outputs/...` paths and a root-relative `/outputs/...` link (which browsers or
 * Markdown renderers can emit) both resolve to the same session artifact; external
 * URLs, traversal and other absolute paths remain ordinary/invalid links.
 */
export function artifactPathFromHref(destination){
  let path=String(destination||'').trim();
  try{path=decodeURI(path)}catch{return null}
  if(path.startsWith('/outputs/'))path=path.slice(1);
  else if(path.startsWith('./'))path=path.slice(2);
  if(!path.startsWith('outputs/')||path.length==='outputs/'.length)return null;
  const segments=path.split('/');
  if(segments.some(segment=>segment===''||segment==='.'||segment==='..'))return null;
  return path;
}

export function artifactLinkTarget({href,sessionId,runId,title}={}){
  const raw=String(href||'').trim();
  const path=artifactPathFromHref(raw);
  if(!path){
    if(/^\/outputs\//.test(raw))return {error:'该产物链接格式无效，请让助手重新生成 outputs/ 相对路径'};
    return null;
  }
  const targetSession=String(sessionId||'').trim();
  const targetRun=String(runId||'').trim();
  if(!targetSession||!targetRun)return {error:'无法确认该产物所属的会话运行，请刷新会话后重试'};
  const label=String(title||'').trim().slice(0,200)||path.split('/').at(-1)||path;
  return {target:{sessionId:targetSession,runId:targetRun,path,title:label}};
}

export function artifactPreviewFailure(code){
  return code==='artifact_missing'
    ?'该产物不存在或已失效，未跳转页面'
    :'当前账号无权查看该产物或产物暂不可用，未跳转页面';
}
