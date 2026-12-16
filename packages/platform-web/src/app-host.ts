import type { AppExecutionContext } from "@ontomato/contracts/execution-context";
import { normalizeGatewayTimeoutErrorBody } from "@ontomato/contracts/error-body";
import {EXECUTION_CONTEXT_HEADER,previewExecutionContextHeader} from '@ontomato/contracts/execution-context';
import { defineComponent,ref,watch,h,type App } from "vue";
import { ElCheckbox } from "element-plus";
import { confirmDanger } from "@ontomato/platform-shell";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { HOME_PREFERENCES_CHANGED } from "./features/home/api";
import type { Router } from "vue-router";
import {
  APP_HOST_GLOBAL,
  type AppHost,
  type AppHostRequestInit,
  type AppHostCredential,
  type AppHostPreferences,
} from "@ontomato/contracts/app-host";
import type { PlatformPreferences } from "@ontomato/platform-admin";
import { workbenchAuth } from "@ontomato/platform-core/utils/auth";
import { readRuntimeConfig } from "./config";
import { ApiRequestError, fetchWorkbench, nodeApiRequest } from '@ontomato/platform-core';
import {invalidateProductData} from '@ontomato/contracts/product-invalidation';
import {installAppBridge} from './app-bridge';
import type {PanelObjectChange} from '@ontomato/panel-runtime';
import type {PanelCandidateOperationSource} from '@ontomato/contracts/panel-host';
import {panelHumanOperationDispatchResponseSchema,panelHumanOperationPreparationSchema,type PanelHumanOperationConfirmation,type PanelHumanOperationDispatchResponse,type PanelUseRef,type PanelOperationConfirmationResult} from '@ontomato/contracts/panel-agent';
import type {PanelOperationImpact} from '@ontomato/contracts/panel-operations';
import {panelUploadSize} from '@ontomato/contracts/panel-upload';
import {servePageComposerKey,type PageComposerExpand,type PageComposerRequest,type ServePageComposer} from '@ontomato/agent-shell-ui';
import { configurePlatformPanelRuntime } from "./panel-runtime-setup";

const executionBindings = new WeakMap<object, AppExecutionContext>();
const publishedFrames=new WeakMap<object,string>();
const executionListeners = new WeakMap<object, Set<(context: AppExecutionContext) => void>>();
let bridge:ReturnType<typeof installAppBridge>|undefined;
/**
 * Mounted after the shell installs its context, router and identity providers. The composers the shell draws register
 * here (`servePageComposerKey`), so a panel run in the platform document reaches the one on screen.
 */
export function installProductEmbedding(app:App){
  app.provide(servePageComposerKey,servePageComposer);
  const host=(window as Window & {[APP_HOST_GLOBAL]?:AppHost})[APP_HOST_GLOBAL];
  if(!host)return;
  // The bridge answers a frame as the application it was registered under: a published application's, or a panel
  // application's.
  bridge?.dispose();bridge=installAppBridge(app,host,source=>publishedFrames.get(source),()=>true);
}
function assertFrameBinding(previous: AppExecutionContext | undefined, next: AppExecutionContext) {
  if(previous && previous.kind!==next.kind)
    throw new Error("Reload the preview frame to change its execution context");
}
/** Register before the frame runs. Updating its ID requires a new frame. */
function registerFrame(source: object, context: AppExecutionContext) {
  assertFrameBinding(executionBindings.get(source),context);
  executionBindings.set(source, context);
  return {
    update(next: AppExecutionContext) {
      const previous=executionBindings.get(source);
      assertFrameBinding(previous,next);
      executionBindings.set(source,next);
      for(const listener of executionListeners.get(source) ?? []) listener(next);
    },
    // Keep the last binding until the Window is collected: detached frames must never become live.
    dispose() { executionListeners.delete(source); },
  };
}

export function registerBuildPreview(source: object, context: AppExecutionContext) {
  if(context.kind!=="preview") throw new Error("A preview requires a preview binding");
  return registerFrame(source,context);
}
/** Published application frames explicitly select live execution through this module. */
export function registerLiveFrame(source: object,applicationId?:string) {
  if(applicationId)publishedFrames.set(source,applicationId);
  const binding=registerFrame(source,{kind:"live"});
  return ()=>{bridge?.disposeFrame(source);publishedFrames.delete(source);binding.dispose();};
}

/** The composers shown now, in the order they were shown; the last one is the page's. */
const composers:PageComposerExpand[]=[];
/**
 * A composer the reader sees registers how it expands while it is shown, and calls the returned function when it goes.
 * The one shown last answers; once it goes, the one before it does again. The composer alone expands, selects among its
 * page's candidates and applies its declared click behavior.
 */
export const servePageComposer:ServePageComposer=expand=>{
  composers.push(expand);
  return ()=>{const index=composers.lastIndexOf(expand);if(index>=0)composers.splice(index,1);};
};
/**
 * Expands the page's composer, the one shown last, with a conversation entry a panel's member declares: a frame's once
 * this host has checked it against the record it read, a directly drawn panel's as the platform read it.
 */
export function expandDeclaredComposer(entry:PageComposerRequest){
  const expand=composers.at(-1);
  if(!expand)throw new Error('This page has no composer');
  return expand(entry);
}
/** Both mounts use Node's frozen confirmation and dispatch under the same placement. */
export async function confirmPanelIntent(
  scope:PanelUseRef | PanelCandidateOperationSource,intentId:string,changed?: (change:PanelObjectChange)=>void,admit?:(operationId:string)=>void,
  options?:{onConfirmed?:()=>void;skipDialog?:boolean;appendTo?:HTMLElement;beforeDispatch?:()=>Promise<void>|void;onDispatched?:(response:PanelHumanOperationDispatchResponse)=>void},
):Promise<PanelOperationConfirmationResult>{
  const candidate = "kind" in scope;
  const query = new URLSearchParams(candidate ? { source: JSON.stringify(scope) } : scope);
  const headers = candidate ? { [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader } : undefined;
  const read=await nodeApiRequest(`/api/panel-operation-intents/${encodeURIComponent(intentId)}?${query}`, { headers });
  const intent=await read.json();
  if(!read.ok)throw new Error(intent.error?.message??'Operation request unavailable');
  const {operationId,label,confirmation}=panelHumanOperationPreparationSchema.parse(intent);
  admit?.(operationId);
  // A skipped dialog leaves the owner's option at its starting value.
  const option=confirmation.kind==='impact'?confirmation.impact.option:undefined;
  const choice={option:option?.checked};
  if(!options?.skipDialog&&confirmation.kind!=='none'&&!await askPerson(label,confirmation,choice,options?.appendTo))return {decision:'cancel'};
  options?.onConfirmed?.();
  if (options?.beforeDispatch) await options.beforeDispatch();
  let response: PanelHumanOperationDispatchResponse;
  try {
    const sent=await nodeApiRequest(`/api/panel-operations/intents/${encodeURIComponent(intentId)}/dispatch`,{
      method:'POST', headers, body:JSON.stringify({...(candidate&&{source:scope}),...(option&&{option:choice.option})}),
    });
    const answer=await sent.json();
    if(!sent.ok)throw new Error(answer.error?.message??'Operation request failed');
    response=panelHumanOperationDispatchResponseSchema.parse(answer);
  } catch (error) {
    // A gateway timeout on the dispatch POST leaves delivery unknowable: the server may already have accepted
    // the write behind the proxy, so report the same `unknown` outcome contract instead of advising a retry.
    if (error instanceof ApiRequestError && error.status === 504) {
      const normalized = error.problem ? normalizeGatewayTimeoutErrorBody(error.problem) : null;
      const detail = normalized?.detail ?? "504 Gateway Timeout";
      const message = normalized?.correlationId ? `${detail}\ncorrelationId: ${normalized.correlationId}` : detail;
      response = { kind: "dispatched", intentId, outcome: { kind: "unknown", message } };
    } else {
      throw error;
    }
  }
  // The page hears the answer while it still shows what the write ran on, before the changes below reach it.
  options?.onDispatched?.(response);
  // What the owner reports changed reaches the page the way a conversation's change does: every shown object is read again.
  const outcome=response.kind==='dispatched'?response.outcome:null;
  const affected=outcome && 'affected' in outcome ? outcome.affected : undefined;
  if(affected){
    changed?.({target:null,affected});
    if(affected.objectTypes?.includes(APPLICATION)||affected.objects?.some(item=>item.objectType===APPLICATION)){
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
    }
  }
  return {decision:'confirm',response};
}

function confirmationObjectKey(item: PanelOperationImpact['objects'][number]): string {
  return `${item.target.objectType}\0${item.target.primaryKey}`;
}

/**
 * The platform's dialog naming what an operation acts on and what its owner said goes with it; true when confirmed. The
 * owner's one option is a checkbox whose state the dialog writes into `answer`.
 */
function askPerson(label:string,confirmation:Exclude<PanelHumanOperationConfirmation,{kind:'none'}>,answer:{option?:boolean},appendTo?:HTMLElement){
  const {t,locale}=workbenchI18n().global;
  // The owner's names are text: each is rendered as a text node, never as markup.
  const list=(objects:PanelOperationImpact['objects'])=>objects.length?[h('ul',objects.map(object=>h('li',object.label)))]:[];
  const names=({objects,total}:Pick<PanelOperationImpact,'objects'|'total'>)=>[
    h('ul',objects.map(object=>h('li',object.label))),
    h('p',t('platform.confirmOperationTotal',{total})),
  ];
  const impact=(value:PanelOperationImpact)=>[h('p',value.summary),...names(value)];
  // Staged files are named first, by name and size, so the reader sees what the call hands its owner.
  const files=confirmation.kind==='impact'&&confirmation.uploads?.length
    ?confirmation.uploads.map(upload=>h('p',t('platform.confirmUploadFile',{name:upload.name,size:panelUploadSize(upload.size,locale.value)}))):[];
  const option=confirmation.kind==='impact'&&confirmation.impact.option;
  const checkbox=option?[h(ConfirmationOption,{label:option.label,checked:option.checked,onChange:(checked:boolean)=>{answer.option=checked;}})]:[];
  let body;
  if(confirmation.kind==='impact'){
    body=[...files,...impact(confirmation.impact),...checkbox];
  }else{
    // Deduplicate target objects against impact objects so batch confirmations never repeat targets or totals.
    const seen=new Set(confirmation.targets.objects.map(confirmationObjectKey));
    const extraImpactObjects=confirmation.impact
      ?confirmation.impact.objects.filter(item=>{
        const key=confirmationObjectKey(item);
        if(seen.has(key))return false;
        seen.add(key);
        return true;
      })
      :[];
    const total=confirmation.impact
      ?Math.max(confirmation.targets.total+extraImpactObjects.length,confirmation.impact.total)
      :confirmation.targets.total;
    body=[
      ...list(confirmation.targets.objects),
      ...(confirmation.skippedSummary?[h('p',confirmation.skippedSummary)]:[]),
      ...(confirmation.impact?[
        ...(confirmation.impact.summary?[h('p',confirmation.impact.summary)]:[]),
        ...list(extraImpactObjects),
      ]:[]),
      h('p',t('platform.confirmOperationTotal',{total})),
    ];
  }
  const message=h('div',body);
  return confirmDanger(message,label,{
    confirmButtonText:label,
    cancelButtonText:t('common.cancel'),
    ...(appendTo?.isConnected?{appendTo}:{}),
  });
}
/** The owner's option in the confirmation dialog: a checkbox reporting each change. */
const ConfirmationOption=defineComponent({
  props:{label:{type:String,required:true},checked:{type:Boolean,required:true}},
  emits:{change:(checked:boolean)=>typeof checked==='boolean'},
  setup(props,{emit}){
    const checked=ref(props.checked);
    return ()=>h(ElCheckbox,{
      modelValue:checked.value,
      'onUpdate:modelValue':(value:string|number|boolean)=>{checked.value=value===true;emit('change',checked.value);},
    },()=>props.label);
  },
});
function executionContext(source: object) {
  const context=executionBindings.get(source);
  if(!context) throw Object.assign(new Error("Frame execution context is not registered"),{code:"APP_HOST_FRAME_UNREGISTERED"});
  return context;
}

/**
 * Installs the port for the apps this shell shows in a same-origin iframe. It hands over values and calls of this page
 * load, never its Vue state: an app runs its own Vue and SDK version. The credential and the auth failure handling are
 * the ones the edition already gives its Manager pages, so a changed identity rebuilds the page and its app frames.
 */
/** The platform's router, as its app host was installed with it: where a panel's own navigation goes at full page. */
let hostRouter: Router | null = null;
let hostPreferences: { theme: { value: string } } | null = null;
/** The reader's light or dark mode, as the platform shows it: what a theme's values are taken in. */
export function hostThemeMode(): "light" | "dark" {
  return hostPreferences?.theme.value === "dark" ? "dark" : "light";
}
export function platformRouter(): Router {
  if (!hostRouter) throw new Error("The platform's router comes with its app host, which is not installed");
  return hostRouter;
}
export function maybePlatformRouter(): Router | undefined {
  return hostRouter ?? undefined;
}

export function installAppHost(options: {
  credential: AppHostCredential | null;
  preferences: PlatformPreferences;
  router: Router;
  onAuthFailure(status: 401): void;
}) {
  const { preferences } = options;
  hostRouter = options.router;
  hostPreferences = preferences;
  configurePlatformPanelRuntime();
  const current = (): AppHostPreferences => ({ locale: preferences.locale.value, theme: preferences.theme.value });
  (window as Window & { [APP_HOST_GLOBAL]?: AppHost })[APP_HOST_GLOBAL] = {
    snapshot() {
      const user = workbenchAuth.getUserInfo();
      return {
        ...current(),
        apiBase: readRuntimeConfig().apiBase,
        user: user && { userId: user.userId, loginCode: user.loginCode, userName: user.userName, domainId: user.domainId },
      };
    },
    executionContext,
    async request(source,path,init,service){
      const execution=executionContext(source);
      if(!path.startsWith('/')||path.startsWith('//')||/[#\\]/.test(path)||!['','/data-query'].includes(service))throw new Error('Invalid SDK request target');
      const decoded=decodeURIComponent(path.split('?')[0]);
      if(decoded.includes('\\')||decoded.split('/').some(segment=>segment==='.'||segment==='..'))throw new Error('Invalid SDK request target');
      const method=(init.method??'GET').toUpperCase();
      const allowed=service==='/data-query'?['/metricView/queryById','/metricView/execute','/action/form','/action/execute']:[];
      if(service==='/data-query'&&!allowed.includes(path))throw new Error('Use a declared SDK capability');
      const declared=['/business-definitions','/business-definition-triggers','/assistant'].some(prefix=>path===prefix||path.startsWith(prefix+'/')||path.startsWith(prefix+'?'));
      if(service===''&&!declared)throw new Error('Use a declared SDK product operation');
      if(!['GET','POST','PUT','DELETE'].includes(method))throw new Error('Unsupported SDK request method');
      const headers=new Headers(init.headers);
      headers.delete(EXECUTION_CONTEXT_HEADER);headers.delete('tk');headers.delete('authorization');headers.delete('x-api-key');
      // A multipart body's Content-Type carries its boundary: only the browser that writes the body may state it.
      if(init.body instanceof FormData)headers.delete('content-type');
      if(!options.credential)throw new Error('Platform credential unavailable');
      if(options.credential.type==='token')headers.set('tk',options.credential.token);
      if(options.credential.type==='apiKey')headers.set('x-api-key',options.credential.apiKey);
      // A preview marks every request it sends; each write entry refuses that identity itself. Reads and
      // building travel exactly as they do live because their owners do not admit writes by this header.
      if(execution.kind==='preview')headers.set(EXECUTION_CONTEXT_HEADER,previewExecutionContextHeader);
      return fetchWorkbench(readRuntimeConfig().apiBase,`${service}${path}`,{...init,headers,credentials:'omit'});
    },
    invalidateProductData(source,event){
      if(executionContext(source).kind!=='live'||!publishedFrames.has(source))throw new Error('Published application identity is required');
      if(typeof event.actionId!=='string'||!Array.isArray(event.objectTypes)||event.objectTypes.some(value=>typeof value!=='string'))throw new Error('Invalid Action invalidation event');
      invalidateProductData(event);
    },
    subscribeExecutionContext(source, listener) {
      executionContext(source);
      const listeners=executionListeners.get(source) ?? new Set();executionListeners.set(source,listeners);listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    credential: () => options.credential,
    subscribePreferences: (listener) => watch(current, (value) => listener(value)),
    navigate(path) {
      if (!path.startsWith("/") || path.startsWith("//")) throw new Error(`Not a platform route: ${path}`);
      void options.router.push(path);
    },
    onAuthFailure: options.onAuthFailure,
    setPageContext() {},
  };
}
