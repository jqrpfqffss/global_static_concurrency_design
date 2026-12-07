<script setup lang="ts">
import {personalLocal,personalSession} from "./personalStorage"
import { computed, provide, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, ApiError, label, field, connectionState } from './api'
import TeamCenter from './TeamCenter.vue'
import ExcelExport from './ExcelExport.vue'
import AdvancedFilters from './AdvancedFilters.vue'
import {operationId,copyText} from './personalStorage'
import ExportProgress from './ExportProgress.vue'
import { startExport } from './exportJobs'
import ImportProgress from './ImportProgress.vue'
import { startImport, importPending } from './importJobs'
import EvidenceNode from './EvidenceNode.vue'
import CallTree from './CallTree.vue'
import CleanupCenter from './CleanupCenter.vue'
import SourceViewer from './SourceViewer.vue'
import FindingCard from './FindingCard.vue'
import TaskCenter from './TaskCenter.vue'
import ReviewCenter from './ReviewCenter.vue'
import SymbolAI from './SymbolAI.vue'
import MigrationCenter from './MigrationCenter.vue'
import MulticoreCenter from './MulticoreCenter.vue'
import LegacyArchive from './LegacyArchive.vue'
import CoverageCenter from './CoverageCenter.vue'
import GitVersions from './GitVersions.vue'
import ContextEditor from './ContextEditor.vue'
import DirectoryBrowser from './DirectoryBrowser.vue'
import WorkspaceDialog from './WorkspaceDialog.vue'
import BuildPreflight from './BuildPreflight.vue'
import { createTask, taskCreationPending } from './taskLaunch'
import ProfileOptions from './ProfileOptions.vue'
import FileExclusions from './FileExclusions.vue'
import ReviewMaterials from './ReviewMaterials.vue'
import ScanIdentity from './ScanIdentity.vue'
import ScanDiff from './ScanDiff.vue'
import DiffObject from './DiffObject.vue'
import {objectEvents} from './diffPresentation'
import HistoryCenter from './HistoryCenter.vue'
import DataRootSettings from './DataRootSettings.vue'
import StorageUsage from './StorageUsage.vue'
import EvidenceIdentity from './EvidenceIdentity.vue'
import { ReviewDrafts } from './reviewDrafts'
import { rememberStoredScan, restoreStoredScan } from './storedScan'
import { createFilterUpdates } from './filterUpdates'
const navigation = [ ['team','团队服务'], ['overview','项目概览'], ['projects','工程配置'], ['tasks','扫描任务'], ['variables','变量与风险'], ['coverage','覆盖与诊断'], ['opencode','OpenCode 复核'], ['reviews','人工确认'], ['history','历史与对比'], ['sharing','数据与共享'] ]
const route = ref(location.hash.slice(2) || 'overview'), compact = ref(false)
const bootstrap = ref<any>(null), scans = ref<any[]>([]), scan = ref(''), summary = ref<any>(null)
const error = ref(''), notice = ref(''), busy = ref(false), loading = ref(false)
const errorAlert=ref<HTMLElement|null>(null)
const summaryError = ref(''), invalidScan = ref(false)
const priorityRevision = ref(''), listRevision = ref(''), detailRevision = ref('')
const priorityError = ref(''), listError = ref(''), detailError = ref('')
const appliedListKey = ref(''), pollCycle = ref(0)
provide('workspace-error',error)
const archiveCompression=ref('deflate')
const multicoreRef=ref<InstanceType<typeof MulticoreCenter>|null>(null)
const items = ref<any[]>([]), total = ref(0), offset = ref(0), search = ref(''), classification = ref(''), humanFilter = ref(''), selected = ref<any>(null)
const defaultFilters=():Record<string,string>=>({handling_status:'',file:'',function:'',context:'',coverage:'',ai_state:'',current_result:'',diff:'',symbol_id:'',sort:'priority',order:'asc'})
const extra=ref<Record<string,string>>(defaultFilters())
const advanced=ref<Record<string,string[]>>({}), exportSelection=ref<any[]>([])
const exportQuery=computed(()=>({search:search.value,classification:classification.value,human_decision:humanFilter.value,review_scope:listScope(),...extra.value,filters:advanced.value}))
const admin=computed(()=>bootstrap.value?.person?.role==='admin')
function updateTeam(team:any){
  if(!bootstrap.value||team.instance_id!==bootstrap.value.team.instance_id)return
  bootstrap.value.team={...bootstrap.value.team,...team}
  document.title=team.name+' · '+bootstrap.value.person.name+' · ECRA'
}
async function syncTeam(){try{updateTeam(await api('/team'))}catch{/* api retains the connection status; drafts stay untouched. */}}
const visibleNavigation=computed(()=>navigation.filter(([id])=>admin.value||['team','overview','variables','reviews','coverage','history'].includes(id)))
const conflictLatest=ref<any>(null),pendingOperation=ref<any>(null)
function acceptLatest(){if(editing&&conflictLatest.value){editing.heads=headsKey(conflictLatest.value);human.value={...human.value,...conflictLatest.value};conflictLatest.value=null;draftWarning.value='已采用最新记录，草稿仍未提交。';drafts.update(editing.scan,editing.symbol,{comment:comment.value,handling:handling.value,fingerprint:editing.fingerprint,heads:editing.heads},editing.savedHandling)}}
async function discardDraft(){if(editing)drafts.remove(editing.scan,editing.symbol);conflictLatest.value=null;await loadSelection(selected.value)}
const human = ref<any>(null), reviewer = ref(personalLocal.getItem('ecra-reviewer') || ''), comment = ref(''), handling = ref('TODO')
const drafts=new ReviewDrafts(), draftCount=ref(drafts.size), draftWarning=ref('')
let editing:{scan:string,symbol:string,fingerprint:string,heads:string,savedHandling:string}|null=null
let selectionGeneration=0
const headsKey=(value:any)=>JSON.stringify((value.heads||[]).map((e:any)=>e.event_id).sort())
watch([comment,handling],()=>{
  if(!editing)return
  drafts.update(editing.scan,editing.symbol,{comment:comment.value,handling:handling.value,fingerprint:editing.fingerprint,heads:editing.heads},editing.savedHandling)
  draftCount.value=drafts.size
},{flush:'sync'})
function leavingWithDrafts(event:BeforeUnloadEvent){if(drafts.size){event.preventDefault();event.returnValue=''}}
const accesses = ref<any>(null), findings = ref<any>(null), staticFields = ref<any[]>([]), storage = ref<any>(null), fromCoverage=ref(false)
const accessPageRequest = ref<symbol | null>(null)
const accessPageError = ref('')
const sourceLocation=ref<any>(null), split=ref(Number(personalLocal.getItem('ecra-split'))||38)
function resizeSplit(event:PointerEvent){const el=event.currentTarget as HTMLElement;if(event.type==='pointerdown')el.setPointerCapture(event.pointerId);if(event.buttons===1){const rect=el.parentElement!.getBoundingClientRect();split.value=Math.max(30,Math.min(46,100*(event.clientX-rect.left)/rect.width));personalLocal.setItem('ecra-split',String(split.value))}}
function splitKey(event:KeyboardEvent){if(['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();split.value=Math.max(30,Math.min(46,split.value+(event.key==='ArrowLeft'?-1:1)));personalLocal.setItem('ecra-split',String(split.value))}}
function openSource(location:any){sourceLocation.value=location;detailTab.value='source'}
const detailTab=ref('access'), sourceRef=ref<any>(null), priorityItems=ref<any[]>([])
const apiScan = computed(() => `/scans/${encodeURIComponent(scan.value)}`)
function evidenceScan(item: any) { return item?.evidence_side === 'baseline' ? scan.value+'~base' : scan.value }
const detailScan = computed(() => evidenceScan(selected.value))
const detailApi = computed(() => `/scans/${encodeURIComponent(detailScan.value)}`)
const results = computed(() => summary.value?.diff_results || summary.value)
const currentScan = computed(() => scans.value.find(x => x.scan_id === scan.value))
const scanReady = computed(() => !!scan.value && summary.value?.binding?.scan_id === scan.value)
function requireScanReady(){if(!scanReady.value||summary.value.legacy_degraded)throw Error('当前结果尚未成功读取，无法查看变量或保存确认。请重试读取，或从历史与对比选择有效结果。')}
const isWorkbench = computed(() => route.value === 'variables' || route.value === 'reviews')
const reviewExpanded=ref(false)
const evidenceHints:Record<string,string>={protection_details:'核对关中断、锁和保护范围是否覆盖冲突访问。',protections:'已恢复的保护措施；是否有效须看作用范围。',concurrency_relations:'哪些入口可能交错执行，以及成立条件。',blocking_evidence:'这些条件阻止工具证明安全，需要优先核实。',unknowns:'当前分析缺少的事实；未知不能当作无风险。',initialization:'区分启动期初始化与运行期共享访问。',nvic:'核对中断优先级、分组和屏蔽状态。',multi_field_coherence:'多个字段是否必须作为整体保持一致。'}
const usefulEvidence=computed(()=>staticFields.value.filter(item=>(item.kind==='object'||item.kind==='list')&&item.total!==0&&evidenceHints[item.key]))
const filtersOpen=ref(false),focusEvidence=ref(false),sharingTab=ref('exchange'),rangeTab=ref('directories')
const workbenchElement=ref<HTMLElement|null>(null),minimumPaneHeight=ref(600)
let paneObserver:ResizeObserver|null=null
watch([selected,workbenchElement,reviewExpanded],async()=>{
  paneObserver?.disconnect();await nextTick()
  const panel=workbenchElement.value?.querySelector('.detail-panel')
  if(!panel||!selected.value){minimumPaneHeight.value=600;return}
  const fixed=Array.from(panel.querySelectorAll<HTMLElement>(':scope > .detail-summary,:scope > .detail-tabs,:scope > .review-controls'))
  // Leave room for the signature buttons on laptop windows while the form is
  // open. The evidence pane still grows with the available window height.
  const measure=()=>{minimumPaneHeight.value=Math.ceil((reviewExpanded.value?160:302)+fixed.reduce((sum,element)=>sum+element.getBoundingClientRect().height,0))}
  paneObserver=new ResizeObserver(measure);fixed.forEach(element=>paneObserver!.observe(element));measure()
},{flush:'post'})
onUnmounted(()=>paneObserver?.disconnect())
const filterDescription=computed(()=>[listScope()==='pending'?'仅待人工确认':'',classification.value&&label(classification.value),humanFilter.value&&label(humanFilter.value),...Object.entries(extra.value).filter(([key,value])=>value&&!['sort','order','symbol_id'].includes(key)).map(([key,value])=>({file:'文件',function:'函数',context:'上下文',coverage:'覆盖',ai_state:'OpenCode',current_result:'当前结论',handling_status:'处理',diff:'Diff'}[key]||key)+'：'+(['file','function','context'].includes(key)?value:key==='diff'?({changes:'差异变量'}[value]||value):label(value)))].filter(Boolean).join(' · ')||'全部对象')
const rowKey=(item:any)=>`${item.evidence_side || 'current'}:${item.symbol_id}`
function translationUnitHint(item:any){
  const explicit=typeof item.translation_unit==='string'?item.translation_unit:''
  // Internal-linkage IDs have the extractor's explicit tu::<path>::c:<USR> prefix.
  // Do not infer TU ownership from a variable name or an opaque future identity.
  const unit=explicit||(/^((?:local::)?tu::)(.+?)::c:/.exec(item.symbol_id||'')?.[2]||'')
  const normalize=(value:string)=>value.replace(/\\/g,'/').replace(/^\.\//,'')
  return unit&&item.definition_file&&normalize(unit)!==normalize(item.definition_file)?unit:''
}
const selectedIndex=computed(()=>selected.value ? items.value.findIndex(item=>rowKey(item)===rowKey(selected.value)) : -1)
const selectionAnchor=ref<{scan:string,row:string,query:string,position:number}|null>(null)
function listIdentity(){return JSON.stringify([search.value,classification.value,humanFilter.value,listScope(),extra.value,advanced.value])}
function rememberSelectionPosition(item:any){
  const row=rowKey(item),index=items.value.findIndex(value=>rowKey(value)===row)
  if(index>=0)selectionAnchor.value={scan:scan.value,row,query:listIdentity(),position:offset.value+index}
}
function navigationTarget(direction:number){
  const index=selectedIndex.value,anchor=selectionAnchor.value
  const retained=index<0&&anchor&&anchor.scan===scan.value&&anchor.row===(selected.value&&rowKey(selected.value))&&anchor.query===listIdentity()
  // A removed queue item leaves a gap: its successor now occupies that position.
  const target=index>=0?offset.value+index+direction:retained?anchor.position+(direction<0?-1:0):offset.value+(direction<0?-1:0)
  return target>=0&&target<total.value?target:null
}
async function adjacent(direction:number){await run(async()=>{
  const target=navigationTarget(direction);if(target===null)return
  const nextOffset=Math.floor(target/50)*50
  if(nextOffset!==offset.value){offset.value=nextOffset;await loadList();if(!listAligned.value)return}
  const item=items.value[target-offset.value];if(item)await loadSelection(item)
})}
async function clearFilters(){advanced.value={};search.value='';classification.value='';humanFilter.value='';extra.value=defaultFilters();await filter()}
function returnList(){selectionGeneration++;detailRevision.value='';detailError.value='';editing=null;selected.value=null;selectionAnchor.value=null;human.value=null;focusEvidence.value=false}
const pending = computed(() => results.value?.pending_count || 0)
const confirmation=(item:any)=>label(item.confirmation_state||item.human?.decision||'PENDING')
const resultOrigin=(item:any)=>({OPENCODE:'OpenCode',STATIC:'静态证据',MIXED:'静态与OpenCode'}[String(item.result_source)]||'归档证据')
function listScope(){return route.value==='reviews'?(['CONFIRMED_RISK','CONFIRMED_SAFE','CONFLICT'].includes(humanFilter.value)?'all':'pending'):'all'}
const wizardStep = ref(1), projectName = ref(''), projectRoot = ref(''), projectCore=ref(''), buildMode = ref('cmake'), toolchain = ref(''), target = ref(''), variant = ref('Debug')
const include = ref(''), exclude = ref(''), baseRef = ref(''), currentRef = ref('HEAD'), yaml = ref(''), profileCheck = ref<any>(null), profileList = ref<any[]>([]), profileId = ref(''), profileRevision = ref('')
const includeUncommitted=ref(false)
const savedYaml=ref(''),profileError=ref(''),taskFocus=ref(personalSession.getItem('ecra-task-focus')||'')
const requestedTask=ref('')
const materialsRef=ref<InstanceType<typeof ReviewMaterials>|null>(null)
const configInventory=ref<any[]>([])
const optionSpecs=ref<any[]>([]),options=ref<Record<string,any>>({}),optionErrors=ref<Record<string,string>>({})
function optionValidity(value:{path:string,message:string}){optionErrors.value[value.path]=value.message}
function assertOptions(){const value=Object.values(optionErrors.value).find(Boolean);if(value)throw Error(value)}
const formSnapshot=ref<Record<string,any>|null>(null),yamlBackup=ref<any>(null)
const initialContexts=()=>[{origin_id:null as string|null,id:'main',kind:'MAIN',functions:['main']}]
const contextRows=ref(initialContexts()),contextsEditable=ref(true),contextsReason=ref(''),systemHeaders=ref('on')
const directoryMode=ref<''|'project'|'include'|'exclude'|'database'|'toolchain'|'exclude-file'>('')
function excludedFilesSelected(values:{path:string,relative:string|null}[]){
 const existing=options.value['analysis.exclude_files'];if(existing!==null&&existing!==undefined&&(!Array.isArray(existing)||existing.some(x=>typeof x!=='string'))){error.value='请先修复排除文件列表的格式。';return}
 const files=[...(existing||[])];for(const value of values){if(!value.relative)continue;const relative=value.relative.replace(/\\/g,'/');if(!files.some((path:string)=>path.replace(/\\/g,'/')===relative))files.push(relative)}
 options.value={...options.value,'analysis.exclude_files':files};directoryMode.value='';notice.value='已加入文件排除；保存配置并开始新扫描后生效。'
}
function directorySelected(value:{path:string,relative:string|null}){
  if(directoryMode.value==='project')projectRoot.value=value.path
  else if(directoryMode.value==='database')target.value=value.path
  else if(directoryMode.value==='toolchain')toolchain.value=value.path
  else{
    const target=directoryMode.value==='include'?include:exclude,entry=value.relative||'.',lines=directoryLines(target.value)
    if(!lines.includes(entry))target.value=[...lines,entry].join('\n')
    notice.value='已选择相对工程目录 '+entry+'；仅在下一步同步、检查并保存后生效。'
  }
  directoryMode.value=''
}
const editedProfile=computed(()=>profileList.value.find(p=>p.id===profileId.value&&p.revision===profileRevision.value))
const savedProfileReady=computed(()=>!!editedProfile.value&&savedYaml.value===yaml.value)
const isSample=computed(()=>summary.value?.binding?.profile_id==='builtin-stm32-demo'||currentScan.value?.profile_id==='builtin-stm32-demo')
async function openSample(){const origin=route.value;await run(async()=>{const result=await api('/sample/open','POST',{});scan.value=result.scan_id;await refresh();if(route.value===origin)go('overview');notice.value='已打开内置教学示例；内容来自真实扫描归档，保留未知与覆盖缺口。'})}
async function openScan(id:string){const origin=route.value;await run(async()=>{scan.value=id;await refresh();if(route.value===origin)go('overview')})}
function newProject(){newProfile();go('projects')}
const repeatProfile=computed(()=>currentScan.value?.mode==='LOCAL_SNAPSHOT'?profileList.value.find(p=>p.project_id===summary.value?.binding.project_id&&p.id===summary.value?.binding.profile_id):null)
function rememberTask(id:string){taskFocus.value=id;personalSession.setItem('ecra-task-focus',id)}
function openTasks(id?:string){if(id){rememberTask(id);requestedTask.value=id}go('tasks')}
async function loadProfiles(){if(!admin.value)return;try{profileList.value=(await api('/profiles')).items;profileError.value=''}catch(e:any){profileList.value=[];profileError.value='本机配置读取失败：'+e.message}}
async function submitScan(profile:any){
  if(!profile)throw Error('没有可启动的已保存配置；请检查并保存当前配置。')
  const task=await createTask(profile,'scan',{preset:'auto'})
  openTasks(task.id)
}
async function launchProfile(profile:any){if(!busy.value&&!taskCreationPending.value)await run(()=>submitScan(profile))}
function go(path: string) { location.hash = '/' + path; route.value = path; compact.value = false; error.value = ''; notice.value = '' }
function hashed() { route.value = location.hash.slice(2) || 'overview' }
async function copyName() { if (selected.value) await copyText(selected.value.name) }
async function revealActionError(){
  await nextTick()
  // WorkspaceDialog already presents this shared error outside its scroll body.
  // Keep focus inside an open modal; background refresh errors also stay passive.
  if(!error.value||document.querySelector('dialog[open]'))return
  errorAlert.value?.scrollIntoView({block:'nearest'})
  errorAlert.value?.focus({preventScroll:true})
}
async function run(task: () => Promise<any>) {
  if (busy.value) { error.value = '上一项操作仍在进行，请等待完成后重试。'; await revealActionError(); return }
  busy.value = true; error.value = ''; notice.value = ''
  try { return await task() } catch (e: any) { if (notice.value.startsWith('正在')) notice.value = ''; error.value = e.message; await revealActionError() } finally { busy.value = false }
}
async function readPage(task: () => Promise<any>) { const startedRoute=route.value; try { await task() } catch (e: any) { if(!busy.value && !error.value && route.value===startedRoute) error.value='页面信息读取失败：'+e.message } }
let refreshGeneration=0, projectionGeneration=0, listRequest=0, catalogPending=false
let restoreInitialSelection = true
async function refresh() {
  const mine=++refreshGeneration, id=scan.value
  let result
  try{result=await api('/scans')}
  catch(e:any){
    if(mine===refreshGeneration&&id===scan.value){
      catalogPending=true;summaryError.value='批次清单更新失败，待同步。'+e.message
    }
    return
  }
  if(mine!==refreshGeneration||id!==scan.value)return
  catalogPending=false;scans.value=result.items
  if (restoreInitialSelection && bootstrap.value) {
    restoreInitialSelection = false
    if (!scan.value) scan.value = restoreStoredScan(personalLocal, bootstrap.value, scans.value)
  }
  if (!scan.value) scan.value=scans.value.find(x=>x.state!=='FAILED'&&x.can_open!==false)?.scan_id||''
  if(scan.value)await updateProjection(true)
  else summaryError.value=''
  await loadProfiles()
}
function listKey(){return JSON.stringify([scan.value,listIdentity(),offset.value])}
const listMatches=computed(()=>appliedListKey.value===listKey())
const listAligned=computed(()=>listMatches.value&&listRevision.value===summary.value?.result_revision)
type ReviewLocation = {symbol_id?:string, evidence_side?:string}
let pendingList:{request:number,key:string,revision:string,focus:string,promise:Promise<void>}|null=null
async function loadList(location?:ReviewLocation) {
  requireScanReady()
  extra.value.diff = summary.value.diff ? 'changes' : ''
  const key=listKey(), expected=summary.value.result_revision
  const focus=location?.symbol_id?JSON.stringify([location.symbol_id,location.evidence_side||'current']):''
  if(pendingList?.request===listRequest && pendingList.key===key && pendingList.revision===expected &&
      (!focus || pendingList.focus===focus))return pendingList.promise
  const request=++listRequest
  const pending={request,key,revision:expected,focus,promise:readList(request,key,apiScan.value,expected,location)}
  pendingList=pending
  try{await pending.promise}finally{if(pendingList===pending)pendingList=null}
}
async function readList(mine:number,key:string,base:string,expected:string,location?:ReviewLocation) {
  const current=()=>mine===listRequest&&key===listKey()&&summary.value?.result_revision===expected
  loading.value=true
  listError.value=''
  try {
    const params=new URLSearchParams({search:search.value,classification:classification.value,human_decision:humanFilter.value,offset:String(offset.value),limit:'50',...extra.value,review_scope:listScope()})
    if(location?.symbol_id){params.set('focus_symbol',location.symbol_id);params.set('focus_side',location.evidence_side||'current')}
    const fetchList=()=>api(base+'/symbols/query','POST',{query:exportQuery.value,offset:Number(params.get('offset')),limit:50,focus_symbol:location?.symbol_id||'',focus_side:location?.evidence_side||'current'})
    let value=await fetchList()
    if(!current())return
    const last=value.total?Math.floor((value.total-1)/50)*50:0
    if(offset.value>last){
      params.set('offset',String(last))
      value=await fetchList()
      if(!current())return
    }
    if(value.result_revision!==expected){
      listError.value='列表待同步：读取期间结果已更新。'
      return
    }
    offset.value=value.offset
    appliedListKey.value=listKey();listRevision.value=value.result_revision
    items.value=value.items;total.value=value.total
    if(selected.value)rememberSelectionPosition(selected.value)
  } catch(e:any) {
    if(current())listError.value='变量列表更新失败，待同步。'+e.message
  } finally { if(mine===listRequest)loading.value=false }
}
async function rememberList(){
  if(!listAligned.value)return
  personalLocal.setItem('ecra-filters-'+scan.value,JSON.stringify({search:search.value,classification:classification.value,human:humanFilter.value,extra:extra.value,advanced:advanced.value}))
  await api(apiScan.value+'/position','PUT',{symbol_id:selected.value?.symbol_id||'',evidence_side:selected.value?.evidence_side||'current',search:search.value,classification:classification.value,human_filter:humanFilter.value,offset:offset.value,extra:extra.value})
}
function restoreFilters(id:string){
  advanced.value={};try{exportSelection.value=JSON.parse(personalLocal.getItem('excel-selection:'+id)||'[]')}catch{exportSelection.value=[]}
  search.value='';classification.value='';humanFilter.value='';extra.value=defaultFilters()
  try{const state=JSON.parse(personalLocal.getItem('ecra-filters-'+id)||'null');if(state){search.value=state.search||'';classification.value=state.classification||'';humanFilter.value=state.human||'';extra.value={...defaultFilters(),...state.extra};advanced.value=state.advanced||{}}}catch{}
}
const textFilterUpdates=createFilterUpdates(()=>{void filter()})
function submitTextFilter(event:KeyboardEvent){if(event.isComposing)return;event.preventDefault();void filter()}
function closeFilters(){textFilterUpdates.flush();filtersOpen.value=false}
watch([route,scan],()=>textFilterUpdates.cancel(),{flush:'sync'})
onUnmounted(()=>textFilterUpdates.cancel())
async function filter() { textFilterUpdates.cancel();await run(async () => { offset.value = 0; await loadList(); await rememberList() }) }
async function searchList(){extra.value.symbol_id='';await filter()}
async function openCoverageSymbol(id:string){
  await run(async()=>{
    requireScanReady()
    const item=await api(apiScan.value+'/symbol?symbol_id='+encodeURIComponent(id))
    search.value='';classification.value='';humanFilter.value='';extra.value={...defaultFilters(),symbol_id:id};offset.value=0
    fromCoverage.value=true;go('variables');await loadList();await loadSelection(item)
  })
}
async function openHistorySymbol(id:string,symbol:string){
  await run(async()=>{
    scan.value=id;await refresh()
    if(summary.value?.binding?.scan_id!==id)throw Error('所选历史归档已不可用，请返回历史重新查询。')
    const item=await api(apiScan.value+'/symbol?symbol_id='+encodeURIComponent(symbol))
    search.value='';classification.value='';humanFilter.value='';extra.value={...defaultFilters(),symbol_id:symbol};offset.value=0
    fromCoverage.value=false;go('variables');await loadList();await loadSelection(item)
  })
}
async function openDiffObject(change:any) {
  await run(async()=>{
    const id=evidenceScan(change)
    const item=await api(`/scans/${encodeURIComponent(id)}/symbol?symbol_id=${encodeURIComponent(change.symbol_id)}&diff=${encodeURIComponent(change.scope==='all'?'all_sides':change.scope||'selected')}`)
    go('variables'); await loadSelection(item)
  })
}
async function select(item: any) {
  await run(() => loadSelection(item))
}
async function openOverviewEvidence(item: any) {
  await readPage(async () => {
    requireScanReady()
    go('variables')
    await loadSelection(item)
  })
}
async function loadSelection(item: any, remember=true) {
    requireScanReady()
    const generation=++selectionGeneration,id=scan.value,subject=evidenceScan(item),base=`/scans/${encodeURIComponent(subject)}`,symbol=encodeURIComponent(item.symbol_id)
    const sameSelection=selected.value&&rowKey(selected.value)===rowKey(item)&&detailScan.value===subject
    rememberSelectionPosition(item)
    detailRevision.value='';detailError.value=''
    conflictLatest.value=null;pendingOperation.value=JSON.parse(personalSession.getItem('review-operation:'+subject+':'+item.symbol_id)||'null');editing=null;selected.value=item;human.value=null;comment.value='';handling.value='TODO';draftWarning.value=''
    staticFields.value=[];findings.value=null;sourceRef.value=null
    if (!sameSelection) {
      accessPageRequest.value=null
      accessPageError.value=''
      accesses.value=null
    }
    // Only a different object starts at its default tab/location. Re-reading a
    // saved or externally updated object must preserve the user's evidence view.
    if(!sameSelection){sourceLocation.value={file:item.definition_file||'',line:item.definition_line||1};detailTab.value=item.ai_answer_count?'ai':'access'}
    // A click on an aligned list identifies its row before the detail reads
    // finish. Navigating to the review queue can clear that list in the meantime.
    const saveFromList = remember && listAligned.value
    const [loaded] = await Promise.all([readEvidence(), saveFromList ? rememberList() : undefined])
    if (loaded && remember && !saveFromList) await rememberList()

    async function readEvidence() {
      try {
        const [review,fields,access,found,source]=await Promise.all([
          api(base+'/human?symbol_id='+symbol),api(base+'/nodes/'+item.node+'?limit=200'),
          accesses.value ?? api(base+'/records/accesses?symbol_id='+symbol),api(base+'/records/findings?dataset=report&symbol_id='+symbol),
          api(base+'/source?file='+encodeURIComponent(item.definition_file||''))])
        if(generation!==selectionGeneration||scan.value!==id||detailScan.value!==subject||selected.value?.symbol_id!==item.symbol_id)return false
        human.value=review;staticFields.value=fields.items;accesses.value??=access;findings.value=found;sourceRef.value=source
        const draft=drafts.get(subject,item.symbol_id),heads=headsKey(review)
        comment.value=draft?.comment||'';handling.value=draft?.handling||review.handling_status
        if(draft&&(draft.fingerprint!==review.fingerprint||draft.heads!==heads))draftWarning.value='草稿对应的证据或人工记录已变化。文字已保留，请重新核对后再确认。'
        editing={scan:subject,symbol:item.symbol_id,fingerprint:draft?draft.fingerprint:review.fingerprint,
                 heads:draft?draft.heads:heads,savedHandling:review.handling_status}
        return true
      } catch(e:any) {
        if(generation===selectionGeneration)detailError.value='选中对象证据更新失败，待同步。'+e.message
        return false
      }
    }
}
async function loadNextAccessPage() {
  const page=accesses.value, subject=detailScan.value, symbol=selected.value?.symbol_id
  if (!symbol || page?.next_offset == null || accessPageRequest.value) return
  const request=Symbol()
  accessPageRequest.value=request
  accessPageError.value=''
  const current=()=>accessPageRequest.value===request && accesses.value===page &&
    detailScan.value===subject && selected.value?.symbol_id===symbol
  try {
    const next=await api('/scans/'+encodeURIComponent(subject)+'/records/accesses?symbol_id='+
      encodeURIComponent(symbol)+'&offset='+page.next_offset)
    if (current()) accesses.value={...next,items:[...page.items,...next.items]}
  } catch (error:any) {
    if (current()) accessPageError.value='从第 '+(page.next_offset+1)+' 条访问记录开始读取失败。'+error.message
  } finally {
    if (accessPageRequest.value===request) accessPageRequest.value=null
  }
}
async function saveDecision(decision: string, undo = false) {
  await run(async () => {
    requireScanReady()
    if(!human.value||!editing||editing.scan!==detailScan.value||editing.symbol!==selected.value?.symbol_id)throw Error('当前对象证据尚未读完，请重新选择对象后再确认。')
    const submittedComment=comment.value,submittedScan=scan.value,subject=detailScan.value,submittedSymbol=selected.value.symbol_id,base=detailApi.value
    const sameSubject=()=>scan.value===submittedScan&&detailScan.value===subject&&selected.value?.symbol_id===submittedSymbol
    const operationKey='review-operation:'+subject+':'+submittedSymbol
    const payload=pendingOperation.value||{operation_id:operationId(),symbol_id:submittedSymbol,fingerprint:editing.fingerprint,
      decision,handling_status:handling.value,comment:submittedComment,expected_heads:JSON.parse(editing.heads),resolve:human.value.conflict,undo}
    pendingOperation.value=payload;personalSession.setItem(operationKey,JSON.stringify(payload))
    let result
    try {result=await api(base+'/human','POST',payload)} catch(e:any) {
      if(e instanceof ApiError&&e.status<500&&e.code!=='DATABASE_BUSY'){
        pendingOperation.value=null;personalSession.removeItem(operationKey)
        if(e.code==='REVIEW_CONFLICT'){conflictLatest.value=e.detail.latest;draftWarning.value='同一变量已被他人确认。你的输入已保留，请核对最新记录后选择重新提交或放弃。'}
      } else {draftWarning.value='正在核对保存结果：响应尚未确认。草稿与原操作 ID 已保留，点击“核对保存结果”安全重试。'}
      throw e
    }
    pendingOperation.value=null;personalSession.removeItem(operationKey)
    if (!result.saved) throw new Error('确认尚未提交')
    drafts.remove(subject,submittedSymbol);draftCount.value=drafts.size
    if(sameSubject()){editing=null;human.value=null;comment.value='';draftWarning.value=''}
    notice.value='已保存，静态分类保持独立。'
    personalLocal.setItem('ecra-reviewer', reviewer.value)
    if(scan.value===submittedScan)await updateProjection(true)
  })
}
async function continueReview(historyId?:unknown) {
  await run(async()=>{
    if(typeof historyId==='string'){scan.value=historyId;await refresh();if(scan.value!==historyId||summary.value?.binding?.scan_id!==historyId)throw Error('所选历史归档已不可用；请返回历史重新查询。')}
    requireScanReady()
    go('reviews');search.value='';classification.value='';humanFilter.value='';extra.value=defaultFilters();offset.value=0
    const id=scan.value,position=await api(apiScan.value+'/position')
    if(scan.value!==id||route.value!=='reviews')return
    await loadList(position)
    if(scan.value!==id||route.value!=='reviews')return
    if(!listAligned.value)throw Error(listError.value||'待办列表在定位期间已更新，请再次继续上次位置。')
    const item=items.value.find(x=>x.symbol_id===position?.symbol_id&&x.evidence_side===(position?.evidence_side||'current'))||items.value[0]
    if(item)await loadSelection(item);else returnList()
  })
}
async function drillResult(result:string,manual=false){
  search.value='';classification.value='';humanFilter.value='';extra.value={...defaultFilters(),current_result:result};offset.value=0;returnList();go(manual?'reviews':'variables')
  await run(async()=>{await loadList();await rememberList()})
}
async function showDiffImpacts(){
  await run(async()=>{
    search.value='';classification.value='';humanFilter.value='';extra.value=defaultFilters();offset.value=0
    returnList();go('variables');await loadList();await rememberList()
  })
}
async function showHumanRecords(state:string){
  go('variables');await nextTick();search.value='';classification.value='';humanFilter.value=state;extra.value=defaultFilters();offset.value=0;returnList();await filter()
}
async function drill(state:string,humanState=''){search.value='';extra.value=defaultFilters();classification.value=state;humanFilter.value=humanState;offset.value=0;go(humanState?'reviews':'variables');await run(async()=>{await loadList();await rememberList()})}
async function page(delta: number) { offset.value = Math.max(0, offset.value + delta * 50); await run(async()=>{await loadList();await rememberList()}) }
async function importFile(event: Event, delta = false) {
  const input = event.target as HTMLInputElement, file = input.files?.[0]
  if (!file) return
  await startImport(file, delta ? scan.value : undefined)
  input.value = ''
}
async function imported(result: any) {
  await readPage(async () => {
    scans.value = (await api('/scans')).items
    if (result?.scan_id === scan.value) await syncProjection(true)
  })
}
async function exportFile(kind: string) {
  await run(async () => { await startExport(scan.value, kind, archiveCompression.value); notice.value = '已启动后台导出，可在导出进度中查看阶段和下载结果。' })
}
function buildYaml() {
  const q = (s: string) => JSON.stringify(s)
  yaml.value = `# 高级字段可在下方完整编辑\nversion: 1\nproject:\n  name: ${q(projectName.value)}\n  root: ${q(projectRoot.value)}\n${projectCore.value?'  core: '+q(projectCore.value)+'\n':''}analysis:\n  output: {location: user}\n  include_dirs: ${JSON.stringify(directoryLines(include.value))}\n  exclude_dirs: ${JSON.stringify(directoryLines(exclude.value))}\n`
  if (buildMode.value === 'cmake') yaml.value += `  cmake:\n    generator: Ninja\n    build: true\n    build_type: ${q(variant.value)}\n${toolchain.value ? '    toolchain_file: '+q(toolchain.value)+'\n' : ''}${target.value ? '    target: '+q(target.value)+'\n' : ''}`
  else yaml.value += `  compile_database: ${q(target.value || 'compile_commands.json')}\n`
  if(systemHeaders.value!=='default')yaml.value+=`  auto_system_includes: ${systemHeaders.value==='on'}\n`
  if (baseRef.value||includeUncommitted.value) yaml.value += `  git_diff:\n    enabled: ${Boolean(baseRef.value)}\n${baseRef.value?'    base_ref: '+q(baseRef.value)+'\n':''}    current_ref: ${q(currentRef.value)}\n    include_uncommitted: ${includeUncommitted.value}\n`
  yaml.value += `contexts: ${JSON.stringify(contextRows.value.map(({id,kind,functions})=>({id,kind,functions})))}\nreview:\n  enabled: false\n`
}
function directoryLines(value:string){return value.split(/\r?\n/).filter(line=>line.length>0)}
function currentForm(){return {project_name:projectName.value,project_root:projectRoot.value,project_core:projectCore.value,build_mode:buildMode.value,target:target.value,toolchain:toolchain.value,variant:variant.value,include_dirs:directoryLines(include.value),exclude_dirs:directoryLines(exclude.value),base_ref:baseRef.value,current_ref:currentRef.value,include_uncommitted:includeUncommitted.value,contexts:contextRows.value.map(row=>({...row,functions:[...row.functions]})),system_headers:systemHeaders.value,options:options.value}}
function changeBuildMode(){target.value=''}
async function previousStep(){if(wizardStep.value!==4){wizardStep.value--;return}await run(async()=>{
  const raw=yaml.value,state=await api('/profiles/form','POST',{yaml:raw})
  if(yaml.value!==raw)throw Error('配置已变化，请重新返回表单。')
  if(!state.editable)throw Error(state.reason)
  configInventory.value=state.inventory;const f=state.form;projectName.value=f.project_name;projectRoot.value=f.project_root;projectCore.value=f.project_core;buildMode.value=f.build_mode;target.value=f.target;toolchain.value=f.toolchain;variant.value=f.variant;include.value=f.include_dirs.join('\n');exclude.value=f.exclude_dirs.join('\n');baseRef.value=f.base_ref;currentRef.value=f.current_ref
  includeUncommitted.value=f.include_uncommitted
  contextRows.value=f.contexts;contextsEditable.value=state.contexts_editable;contextsReason.value=state.contexts_reason;systemHeaders.value=f.system_headers;options.value=f.options;optionErrors.value={}
  formSnapshot.value=f;wizardStep.value=3
})}
async function nextStep(){if(wizardStep.value<3){wizardStep.value++;return}await run(async()=>{
  assertOptions()
  if(!yaml.value){buildYaml();const values=Object.fromEntries(Object.entries(options.value).filter(([path,value])=>value!==null&&value!==undefined&&(buildMode.value==='cmake'||!path.startsWith('analysis.cmake.'))));if(Object.keys(values).length)yaml.value=(await api('/profiles/form-merge','POST',{yaml:yaml.value,changes:{options:values}})).yaml;formSnapshot.value=currentForm()}
  else{
    if(!formSnapshot.value)throw Error('请先从高级YAML返回，读取当前表单值。')
    const form=currentForm(),changes:Record<string,any>={}
    for(const [key,value] of Object.entries(form))if(JSON.stringify(value)!==JSON.stringify(formSnapshot.value[key]))changes[key]=value
    if(changes.options){changes.options=Object.fromEntries(Object.entries(form.options).filter(([path,value])=>JSON.stringify(value??null)!==JSON.stringify(formSnapshot.value!.options?.[path]??null)&&(form.build_mode==='cmake'||!path.startsWith('analysis.cmake.'))));if(!Object.keys(changes.options).length)delete changes.options}
    if(changes.build_mode){changes.target=form.target;if(form.build_mode==='cmake'){changes.toolchain=form.toolchain;changes.variant=form.variant}}
    if(form.build_mode==='database'){delete changes.toolchain;delete changes.variant}
    const raw=yaml.value,result=await api('/profiles/form-merge','POST',{yaml:raw,changes})
    if(yaml.value!==raw)throw Error('配置已变化；同步结果未应用，请重试。')
    if(result.backup)yamlBackup.value=result.backup
    yaml.value=result.yaml;formSnapshot.value=form
    notice.value=result.build_mode_changed?'已同步并切换构建方式；旧构建分支已保存到原文备份，可恢复后重新检查。':result.changed_paths.length?'已同步所改字段；完整原文备份可恢复。':'表单未修改，完整原文保持一致。'
  }
  configInventory.value=(await api('/profiles/form','POST',{yaml:yaml.value})).inventory;profileCheck.value=null;wizardStep.value=4
})}
async function restoreYaml(){await run(async()=>{const identity=yamlBackup.value.id,result=await api('/profiles/drafts/'+encodeURIComponent(identity));yaml.value=result.yaml;formSnapshot.value=null;profileCheck.value=null;wizardStep.value=4;notice.value='已恢复同步前完整原文；请重新检查并保存。'})}
async function checkProfileYaml(raw:string){
  const checked=await api('/profiles/check','POST',{yaml:raw})
  if(yaml.value!==raw)throw Error('配置已变化，请重新检查。')
  profileCheck.value=checked
  return checked
}
async function checkProfile(){await run(()=>checkProfileYaml(yaml.value))}
async function persistProfile(raw:string,checked:any){
  const anotherProject=editedProfile.value&&editedProfile.value.project_id!==checked.project_id
  const saved=await api('/profiles','POST',{
    yaml:raw,id:anotherProject?undefined:profileId.value||undefined,revision:anotherProject?undefined:profileRevision.value||undefined
  })
  profileId.value=saved.id;profileRevision.value=saved.revision;savedYaml.value=raw
  await loadProfiles()
  notice.value=anotherProject?'已另存此工程配置；原工程配置仍保留。':'配置已保存。可直接开始扫描，也可单独检查真实构建。'
  return saved
}
async function saveProfile(){await run(async()=>{
  if(!profileCheck.value)throw Error('请重新检查当前配置。')
  await persistProfile(yaml.value,profileCheck.value)
})}
async function openProfile(profile: any) { if(busy.value)return;profileId.value = profile.id; profileRevision.value = profile.revision; yaml.value = profile.yaml;savedYaml.value=profile.yaml;formSnapshot.value=null;yamlBackup.value=null;wizardStep.value = 4; profileCheck.value = null;error.value='';notice.value='';try{configInventory.value=(await api('/profiles/form','POST',{yaml:profile.yaml})).inventory}catch(e:any){error.value=e.message} }
function newProfile(){if(!busy.value)resetProfile()}
function resetProfile(){profileId.value='';profileRevision.value='';savedYaml.value='';yaml.value='';profileCheck.value=null;formSnapshot.value=null;yamlBackup.value=null;options.value={};optionErrors.value={};projectName.value='';projectRoot.value='';projectCore.value='';buildMode.value='cmake';target.value='';toolchain.value='';variant.value='Debug';include.value='';exclude.value='';baseRef.value='';currentRef.value='HEAD';includeUncommitted.value=false;contextRows.value=initialContexts();contextsEditable.value=true;contextsReason.value='';systemHeaders.value='on';wizardStep.value=1;notice.value='';error.value=''}
watch(yaml,()=>{profileCheck.value=null;savedYaml.value=''},{flush:'sync'})
async function importProfile(event:Event){const input=event.target as HTMLInputElement,file=input.files?.[0];if(!file)return;await run(async()=>{if(file.size>4*1024**2)throw Error('配置文件不能超过4MiB');const raw=await file.text();const state=await api('/profiles/form','POST',{yaml:raw});resetProfile();configInventory.value=state.inventory;yaml.value=raw;wizardStep.value=4;notice.value='已载入完整配置原文；可返回表单逐项调整，再检查并开始扫描。'});input.value=''}
async function configureMaterials(){await materialsRef.value?.show()}

async function prepareAndLaunch(){
  if(busy.value||taskCreationPending.value)return
  await run(async()=>{
    const raw=yaml.value
    const checked=await checkProfileYaml(raw)
    const profile=savedProfileReady.value?editedProfile.value:await persistProfile(raw,checked)
    if(yaml.value!==raw||profile.project_id!==checked.project_id)throw Error('配置已变化，请重新检查并启动。')
    await submitScan(profile)
  })
}
function keydown(event: KeyboardEvent) { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f' && isWorkbench.value) { event.preventDefault(); document.getElementById('variable-search')?.focus() } if (event.key === 'Escape' && !document.querySelector('dialog[open]')) { if (compact.value) compact.value = false; else returnList() } }
function invalidateResult(message=''){
  projectionPolling=null;projectionRefreshQueued=false;projectionGeneration++;listRequest++;loading.value=false
  summaryError.value=message;invalidScan.value=!!message;summary.value=null
  items.value=[];total.value=0;priorityItems.value=[];returnList()
  appliedListKey.value='';listRevision.value='';priorityRevision.value='';priorityError.value='';listError.value=''
}
watch(scan, () => {
  invalidateResult()
  if (bootstrap.value) rememberStoredScan(personalLocal, bootstrap.value, scan.value)
  fromCoverage.value=false;offset.value=0
  restoreFilters(scan.value)
},{flush:'sync'})
async function syncPriorities(base:string, revision:string, current:()=>boolean){
  try{
    const value=await api(base+'/symbols?limit=5&review_scope=pending'+(summary.value.diff?'&diff=changes':''))
    if(!current())return
    if(value.result_revision!==revision){priorityError.value='优先处理项待同步。';return}
    priorityItems.value=value.items;priorityRevision.value=revision;priorityError.value=''
  }catch(e:any){if(current())priorityError.value='优先处理项更新失败，待同步。'+e.message}
}
async function syncDetail(revision:string, active:()=>boolean){
  const item=selected.value, base=detailApi.value
  if(!human.value){
    await loadSelection(item,false)
    if(!active()||!human.value||!selected.value||rowKey(selected.value)!==rowKey(item))return
  }
  const generation=selectionGeneration
  const current=()=>active()&&generation===selectionGeneration
  const query='?symbol_id='+encodeURIComponent(item.symbol_id)
  try{
    const meta=await api(base+'/symbol'+query)
    if(!current())return
    if(meta.result_revision!==revision){detailError.value='选中对象待同步。';return}
    // Refresh history and status together. A draft keeps its original submission heads.
    if(headsKey(meta.human)!==headsKey(human.value)||meta.human.decision!==human.value.decision||
       meta.human.handling_status!==human.value.handling_status||JSON.stringify(meta.human.inherited_sources)!==JSON.stringify(human.value.inherited_sources)){
      const review=await api(base+'/human'+query)
      if(!current())return
      if(review.result_revision!==revision){detailError.value='人工记录待同步。';return}
      if(drafts.get(detailScan.value,item.symbol_id)){
        if(!pendingOperation.value){conflictLatest.value=review;draftWarning.value='人工记录已在其它窗口变化。当前草稿和原提交依据已保留，请核对最新记录。'}
      }else{
        editing=null;handling.value=review.handling_status
        editing={scan:detailScan.value,symbol:item.symbol_id,fingerprint:review.fingerprint,heads:headsKey(review),savedHandling:review.handling_status}
      }
      human.value=review
    }
    if(drafts.get(detailScan.value,item.symbol_id)&&["current_result","result_source","ai_answer_count"].some(k=>meta[k]!==item[k]))draftWarning.value="此变量的归档分析依据已更新；草稿保留，请核对最新分析后确认。"
    selected.value={...item,...meta};detailRevision.value=revision;detailError.value=''
  }catch(e:any){if(current())detailError.value='选中对象更新失败，待同步。'+e.message}
}
async function updateProjection(force:boolean){
  const generation=++projectionGeneration, id=scan.value, base=apiScan.value
  const current=()=>generation===projectionGeneration&&id===scan.value
  let readSummary=force||!scanReady.value
  try{
    if(!readSummary){
      const head=await api(base+'/result-revision')
      if(!current())return
      readSummary=head.result_revision!==summary.value.result_revision
    }
    if(readSummary){
      const value=await api(base+'/summary')
      if(!current())return
      if(value.binding?.scan_id!==id||!value.result_counts||!value.result_revision){
        invalidateResult('结果身份或版本无效，请核对归档和后台版本。');return
      }
      summary.value=value
    }
    summaryError.value='';invalidScan.value=false
  }catch(e:any){
    if(!current())return
    if(e instanceof ApiError&&['SCAN_MISSING','INVALID_SCAN'].includes(e.code||'')){invalidateResult(e.message);return}
    summaryError.value='汇总更新失败，待同步。'+e.message
    // A failed forced read must also retry if the watermark stays unchanged.
    if(!scanReady.value)return
  }
  if(!scanReady.value||summary.value.legacy_degraded)return
  const revision=summary.value.result_revision
  const jobs:Promise<void>[]=[]
  if(route.value==='overview'&&(force||priorityError.value||priorityRevision.value!==revision))
    jobs.push(syncPriorities(base,revision,current))
  if(isWorkbench.value){
    if(force||listError.value||!listAligned.value)jobs.push(loadList())
    if(selected.value&&(force||detailError.value||detailRevision.value!==revision))jobs.push(syncDetail(revision,current))
  }
  await Promise.all(jobs)
}
let projectionPolling:symbol|null=null,projectionRefreshQueued=false,projectionTimer:ReturnType<typeof setInterval>|undefined,teamTimer:ReturnType<typeof setInterval>|undefined
async function syncProjection(force=false){
  if(!catalogPending&&(!scan.value||invalidScan.value||summary.value?.legacy_degraded))return
  if(projectionPolling||busy.value){if(force)projectionRefreshQueued=true;return}
  force=force||projectionRefreshQueued||!!summaryError.value;projectionRefreshQueued=false
  if(!force&&!catalogPending&&scanReady.value&&!isWorkbench.value&&route.value!=='overview')return
  const ticket=Symbol()
  projectionPolling=ticket;pollCycle.value++
  try{
    if(catalogPending)await refresh()
    else await updateProjection(force)
  }finally{
    if(projectionPolling===ticket){
      projectionPolling=null
      if(projectionRefreshQueued&&!busy.value)queueMicrotask(()=>void syncProjection())
    }
  }
}
function visible(){if(!document.hidden){void syncProjection(true);void syncTeam()}}
function resultChanged(id?:string){
  if(!scan.value&&id)void readPage(refresh)
  else if(!id||id===scan.value)void readPage(()=>syncProjection(true))
}
watch(route,(value,previous)=>{
  if(value==='reviews'&&previous!=='reviews'){search.value='';classification.value='';humanFilter.value='';extra.value=defaultFilters();offset.value=0;listRequest++;loading.value=false;appliedListKey.value='';listRevision.value='';listError.value='';items.value=[];total.value=0;returnList()}
  if(value!=='tasks')requestedTask.value=''
  if(scan.value&&['overview','variables','reviews','opencode'].includes(route.value))readPage(()=>syncProjection(true))
  if(admin.value&&(route.value==='sharing'||route.value==='settings'))readPage(async()=>{storage.value=await api('/storage')})
  if(admin.value&&route.value==='projects')readPage(async()=>{profileList.value=(await api('/profiles')).items})
})

onMounted(async () => { document.addEventListener('visibilitychange',visible);window.addEventListener('beforeunload',leavingWithDrafts); window.addEventListener('hashchange', hashed); window.addEventListener('keydown', keydown); restoreFilters(scan.value); await run(async () => { bootstrap.value = await api('/bootstrap');document.title=bootstrap.value.team.name+' · '+bootstrap.value.person.name+' · ECRA';reviewer.value=bootstrap.value.person.name;if(admin.value)optionSpecs.value=(await api('/profiles/options')).items; await refresh() });projectionTimer=setInterval(()=>{if(!document.hidden)readPage(()=>syncProjection())},2000);teamTimer=setInterval(()=>{if(!document.hidden)void syncTeam()},10000) })
onUnmounted(() => { document.removeEventListener('visibilitychange',visible);if(projectionTimer)clearInterval(projectionTimer);if(teamTimer)clearInterval(teamTimer);window.removeEventListener('beforeunload',leavingWithDrafts); window.removeEventListener('hashchange', hashed); window.removeEventListener('keydown', keydown) })
</script>

<template>
  <div class="shell">
    <aside id="studio-sidebar" :class="{ expanded: compact }"><div class="brand">ECRA <span>Studio</span></div><p class="brand-note">并发风险分析工作台</p>
      <nav aria-label="主导航"><a v-for="[id,title] in visibleNavigation" :key="id" :href="'#/'+id" :aria-current="route===id ? 'page' : undefined" @click="go(id)">{{ title }}</a></nav>
      <div class="sidebar-bottom"><a v-if="admin" href="#/settings" @click="go('settings')">设置与验收状态</a><small>本地数据 · 中文<br>开发预览 · 发布门禁未通过</small></div>
    </aside>
    <div class="main-shell"><header><button class="menu" :aria-label="compact?'收起导航':'展开导航'" :aria-expanded="compact" aria-controls="studio-sidebar" @click="compact=!compact">☰</button><span class="team-context">{{bootstrap?.team.name}} · {{bootstrap?.person.name}} · {{connectionState}}</span><label class="scan-picker">工程／批次<select :value="scan" @change="openScan(($event.target as HTMLSelectElement).value)"><option v-for="s in scans.filter(r=>r.can_open!==false)" :value="s.scan_id">{{s.project_id||'工程'}} · {{s.scan_id}}</option></select></label><ScanIdentity :key="scan" :scan="scan" :binding="summary?.binding?.scan_id===scan?summary.binding:null" :identity="summary?.binding?.scan_id===scan?summary.identity:null" :mode="currentScan?.mode||''" :unavailable="!scanReady&&!!summaryError" /></header>
      <main :class="{'workbench-main':isWorkbench&&scanReady&&!summary?.legacy_degraded,'records-main':['coverage','history','opencode'].includes(route),'task-main':route==='tasks'}"><p v-if="bootstrap?.preference_warning" role="alert" class="banner warning">{{bootstrap.preference_warning}}</p><div v-if="isSample && ['overview','variables','coverage','opencode','reviews','sharing'].includes(route)" class="banner warning" role="note">{{bootstrap?.sample?.notice||'教学示例 · 真实扫描归档 · 非用户工程；未链接固件，无硬件验证。'}}</div><div v-if="error" ref="errorAlert" class="banner error" role="alert" tabindex="-1">{{ error }}</div><p v-if="summaryError" class="banner warning" role="alert">{{summaryError}}</p><div v-if="notice" class="banner" role="status">{{ notice }}</div><p v-if="busy" class="activity" role="status">正在提交或读取，请稍候…</p><p v-if="summary?.evidence_notice" class="banner warning" role="note">派生结果证据模式：{{summary.evidence_notice}}</p><div v-if="summary?.legacy_warning" class="banner warning" role="note">旧归档证据模式：{{summary.legacy_warning}} <button @click="go('sharing')">查看旧文件与复核历史</button></div>
        <TeamCenter v-if="route==='team'" @changed="updateTeam"/><template v-else-if="route==='overview'">
          <div class="page-heading"><div><h1>{{ summary?.legacy_degraded?'查看未验证的旧原件':scan ? '先处理需要核实的变量' : '开始使用 ECRA Studio' }}</h1><p>{{ scan ? '静态、AI 与人工结论分别保留；归档不能替代当前源码核对。' : '选择工程配置，或导入同事发来的完整结果包。' }}</p></div><button v-if="scanReady&&!summary?.legacy_degraded" class="primary" :disabled="busy" @click="pending?continueReview():summary?.diff?showDiffImpacts():drillResult('')">{{pending?'继续人工确认':summary?.diff?'查看差异变量':'查看全部变量'}}</button></div>
          <section v-if="scan&&!scanReady" class="panel" role="status"><h2>{{summaryError?'当前结果未能读取':'正在读取结果'}}</h2><p>批次 {{scan}}。结果读取成功后才能查看变量和人工确认；已有数据和草稿保留。</p><p v-if="summaryError">{{summaryError}}</p><div class="actions"><button :disabled="busy" @click="run(refresh)">重试读取</button><button :disabled="busy" @click="go('history')">选择其他历史结果</button></div></section><section v-else-if="summary?.legacy_degraded" class="panel"><h2>未恢复可信静态证据，零可核验对象不等于零风险</h2><p>本归档只保存原有文件，不能生成变量安全结论、当前人工确认或重新复核。缺少内容不会从当前固件补造。</p><LegacyArchive :scan="scan" :degraded="true" /></section><template v-else-if="summary"><div class="banner warning">{{ label(summary.binding.state) }} · 原源码未重新验证。存在未知或待复核项时，不能形成全工程安全结论。</div>
            <ScanDiff v-if="summary.diff" :key="scan" :scan="scan" :diff="summary.diff" :busy="busy" @impacts="showDiffImpacts" @select="openDiffObject"/>
            <div class="cards"><button :disabled="busy" @click="drillResult('RISK')"><span>风险 / 疑似</span><strong class="SUSPECT">{{(results.result_counts.CONFIRMED||0)+(results.result_counts.LIKELY||0)}}</strong><small>确认 {{results.result_counts.CONFIRMED||0}} · 疑似 {{results.result_counts.LIKELY||0}}</small></button><button :disabled="busy" @click="drillResult('UNKNOWN')"><span>无法判断</span><strong>{{results.result_counts.UNKNOWN||0}}</strong></button><button :disabled="busy" @click="drillResult('SAFE')"><span>安全（静态 / OpenCode）</span><strong class="SAFE_PROVEN">{{results.result_counts.SAFE||0}}</strong><small>OpenCode {{results.safe_sources.OPENCODE||0}} · 静态 {{results.safe_sources.STATIC||0}}<template v-if="results.safe_sources.MIXED"> · 联合证据 {{results.safe_sources.MIXED}}</template></small></button><button :disabled="busy" @click="drillResult('',true)"><span>人工待确认</span><strong>{{pending}}</strong></button></div>
            <p class="muted">当前结论综合最新静态与 OpenCode 证据；安全/误报不进入人工待办。原始静态分类和人工签署记录分别保留。</p><p v-if="results.derived_static_classification_count" class="banner" role="note">此归档有 {{results.derived_static_classification_count}} 项未记录容器分类，已按保存的对象类型单列，不重复进入人工待办；请在成员变量中核对风险，既有人工记录保留。</p><p v-if="results.raw_human_counts.CONFIRMED_RISK||results.raw_human_counts.CONFLICT" class="banner warning">另有独立人工记录：<button v-if="results.raw_human_counts.CONFIRMED_RISK" @click="showHumanRecords('CONFIRMED_RISK')">人工确认有风险 {{results.raw_human_counts.CONFIRMED_RISK}}</button> <button v-if="results.raw_human_counts.CONFLICT" @click="showHumanRecords('CONFLICT')">人工记录冲突 {{results.raw_human_counts.CONFLICT}}</button>。请核对原签署依据；OpenCode 不会撤销人工记录。</p>
            <div class="overview-columns"><section class="panel"><h2>按优先级查看与处理</h2><p v-if="priorityError||priorityRevision!==summary.result_revision" role="status">{{priorityError||'优先处理项待同步…'}}</p><p v-else-if="!priorityItems.length">当前没有待人工确认的变量。</p><div v-for="item in priorityItems" :key="rowKey(item)" class="todo"><div><strong>{{ item.name }}</strong><p><span v-if="item.evidence_side==='baseline'" class="tag">{{objectEvents[item.diff_change?.object_event] || '基准侧证据'}}</span> <span class="tag">{{label(item.current_result)}}</span> <small>{{resultOrigin(item)}}</small> {{ item.definition_file }}:{{ item.definition_line }}</p></div><button @click="openOverviewEvidence(item)">查看证据</button></div><p class="muted">{{ summary.counting_basis }}</p></section><section class="panel"><h2>覆盖与未完成任务</h2><p>{{summary.diff?'差异变量':'本轮静态清单'}} {{ results.total }} 项</p><p v-if="pending">当前仍有 {{pending}} 个变量需要人工核实。</p><p v-else>当前没有待人工确认的变量。安全项已退出待办，覆盖边界仍需查看。</p><button @click="go('coverage')">查看覆盖缺口</button><h3>{{results.derived_static_classification_count?'静态分类与归档容器汇总（复核前）':'原始静态分类（复核前，独立保留）'}}</h3><p v-for="(count,state) in results.static_counts" :key="state">{{ label(String(state)) }}：{{ count }}</p></section></div>
            <section class="panel"><h2>最近扫描与下一步</h2><p>当前归档 {{ scan }} · {{ currentScan?.profile_id }}</p><template v-if="repeatProfile"><p>按当前已保存配置启动新扫描：{{repeatProfile.id}} · 版本 {{repeatProfile.revision.slice(0,12)}}。扫描会重新核对真实输入，旧归档仍可打开。</p><button :disabled="busy||taskCreationPending" @click="launchProfile(repeatProfile)">按此配置重新扫描</button><p class="muted">使用自动预算；需要调整时进入扫描任务中心。</p></template><p v-else class="muted">{{profileError||'当前归档没有对应的本机已保存配置；可继续查看与确认，接入真实工程配置后才能启动扫描。'}}</p><p>查看证据 → 人工确认 → 选择范围、字段和明细 → 导出 Excel</p><button v-if="admin&&bootstrap?.sample?.available" :disabled="busy" @click="openSample">打开示例</button></section>
          </template><section v-else-if="!admin" class="panel empty"><h2>等待团队归档</h2><p>当前团队还没有扫描结果，请联系主机管理员扫描或导入。稍后刷新本页即可查看。</p><button @click="run(refresh)">刷新团队结果</button></section><section v-else class="panel empty"><h2>选择开始方式</h2><p>新建工程后按四步确认真实构建；也可导入历史结果，或先从真实教学归档熟悉证据与人工确认。</p><div class="actions"><button class="primary" :disabled="busy" @click="newProject">新建工程</button><button :disabled="busy" @click="go('sharing')">导入历史结果</button><button v-if="admin&&bootstrap?.sample?.available" :disabled="busy" @click="openSample">打开示例</button></div><p class="muted" v-if="bootstrap?.sample?.available">{{bootstrap.sample.notice}}</p><p v-else class="muted">内置示例暂不可用：{{bootstrap?.sample?.reason||'正在读取程序资产…'}}</p></section>
        </template>
        <template v-else-if="route==='projects'">
          <div class="page-heading"><div><h1>接入工程 · 确认真实构建与范围</h1><p>配置保存在独立数据根。可逐项填写，也可导入已有 YAML 后调整。</p></div><button :disabled="busy" @click="newProfile">新建工程配置</button></div>
          <label class="profile-import">从现有 YAML 导入<input type="file" accept=".yaml,.yml" :disabled="busy" @change="importProfile"></label><p class="muted">已有 semantics.yaml 时选它；不会自动覆盖工具的原配置文件。</p><div class="steps"><span v-for="(text,index) in ['选择工程','确认构建','分析范围','检查与保存']" :class="{current: wizardStep===index+1}">{{ index+1 }} {{ text }}</span></div>
          <div class="overview-columns project-config"><section class="panel wizard-panel"><h2>第 {{ wizardStep }} 步</h2><fieldset class="wizard-fields" :disabled="busy"><div class="wizard-content">
            <template v-if="wizardStep===1"><label>工程名称<input v-model="projectName" placeholder="例如：电机控制 CM7"></label><label>固件目录（绝对路径）<input v-model="projectRoot" placeholder="D:/Firmware/MotorControl"></label><button type="button" @click="directoryMode='project'">选择固件目录</button><p class="muted">工程名称便于区分历史；固件目录选择包含工程构建文件的根目录。相对配置路径以此目录为准。</p><ProfileOptions v-model="options" :specs="optionSpecs" :groups="['工程']" :build-mode="buildMode" @validity="optionValidity"/></template>
            <template v-if="wizardStep===2"><label>核心标识<input v-model="projectCore" aria-label="核心标识" placeholder="保留默认，或填写工程实际核心标识"></label><p class="muted">对应既有project.core语义；真实CPU、宏与编译参数仍以实际构建为准。留空保持引擎默认，不修改旧配置。</p><label>真实构建方式<select v-model="buildMode" aria-label="真实构建方式" @change="changeBuildMode"><option value="cmake">CMake（外置构建）</option><option value="database">已有 compile_commands.json</option></select></label><label>{{ buildMode==='cmake' ? '目标名称' : '编译数据库路径' }}<input v-model="target"></label><button v-if="buildMode==='database'" type="button" @click="directoryMode='database'">选择编译数据库文件</button><p class="muted">可填写 CMake 逻辑目标名。单核固件使用 Ninja 或 MinGW Makefiles 时，留空会自动选择唯一符合条件的固件目标。无法确定目标时，预检查会列出原因并停止构建。变量排查范围在纳入与排除中另设。数据库模式请填写已生成的 compile_commands.json。</p><label v-if="buildMode==='cmake'">Toolchain 文件<input v-model="toolchain"></label><button v-if="buildMode==='cmake'" type="button" @click="directoryMode='toolchain'">选择 Toolchain 文件</button><p v-if="buildMode==='cmake'" class="muted">Toolchain填写真实交叉编译文件；工程已自行设置时可留空。</p><label v-if="buildMode==='cmake'">构建变体<input v-model="variant"></label><p v-else>宏、编译变体与工具链以真实编译数据库中的参数为准。</p><label>编译器标准头文件<select v-model="systemHeaders" aria-label="编译器标准头文件"><option value="default">按引擎默认（CMake 开启 / 数据库关闭）</option><option value="on">明确开启 · 从实际编译器探测</option><option value="off">明确关闭 · 使用已有参数</option></select></label><p class="muted">开启会调用真实编译器探测标准头文件目录；编译器缺失会明确失败。保持默认不会补写旧配置字段。</p><ProfileOptions v-if="buildMode==='cmake'" v-model="options" :specs="optionSpecs" :groups="['构建细节']" :build-mode="buildMode" @validity="optionValidity"/></template>
            <template v-if="wizardStep===3"><div class="section-tabs" role="tablist" aria-label="分析范围分组"><button v-for="[id,title] in [['directories','纳入与排除'],['contexts','执行入口'],['git','版本对比'],['analysis','解析与范围细节'],['review','OpenCode复核'],['semantics','扩展语义']]" type="button" role="tab" :aria-selected="rangeTab===id" @click="rangeTab=id">{{title}}</button></div><div v-show="rangeTab==='directories'"><label>变量定义纳入目录（每行一个，空表示全部）<textarea v-model="include" rows="3"></textarea></label><button type="button" :disabled="!projectRoot" @click="directoryMode='include'">从目录树纳入</button><label>排除变量清单目录（每行一个，仍参与调用恢复）<textarea v-model="exclude" rows="3"></textarea></label><button type="button" :disabled="!projectRoot" @click="directoryMode='exclude'">从目录树排除</button><p class="muted">目录树选择使用相对工程路径，“.”表示全部目录；排除仅影响变量清单，仍参与调用恢复。</p><FileExclusions :model-value="options['analysis.exclude_files']" :can-browse="!!projectRoot" @update:model-value="value=>options={...options,'analysis.exclude_files':value}" @browse="directoryMode='exclude-file'"/></div><div v-show="rangeTab==='analysis'"><ProfileOptions v-model="options" :specs="optionSpecs" :groups="['排查选项']" :build-mode="buildMode" @validity="optionValidity"/></div><div v-show="rangeTab==='review'"><ProfileOptions v-model="options" :specs="optionSpecs" :groups="['OpenCode']" :build-mode="buildMode" @validity="optionValidity"/><p class="muted">案例库和当前工程背景也是复核输入；可随时编辑 config 原文件，不需要先保存扫描配置。</p><button type="button" :disabled="busy" @click="configureMaterials">直接编辑案例库与工程背景</button></div><div v-show="rangeTab==='semantics'"><ProfileOptions v-model="options" :specs="optionSpecs" :groups="['扩展语义']" :build-mode="buildMode" @validity="optionValidity"/></div><div v-show="rangeTab==='contexts'"><ContextEditor v-model="contextRows" :editable="contextsEditable" :reason="contextsReason"/></div><div v-show="rangeTab==='git'"><GitVersions :build-mode="buildMode" :project-root="projectRoot" v-model:base-ref="baseRef" v-model:current-ref="currentRef" v-model:include-uncommitted="includeUncommitted"/><p>目录中的逗号与空格按原文保留。版本预览不能替代启动时的真实编译输入核对。</p></div></template>
            <template v-if="wizardStep===4"><h3>确认配置后检查并保存</h3><p>{{editedProfile?.name||projectName||'当前配置'}} · {{profileId||'新配置'}}</p><p class="muted">点击“开始此配置扫描”将依次检查、保存和验证真实构建；通过后自动扫描。可先返回上一步逐项调整。</p><details class="advanced-yaml"><summary>高级完整 YAML · 查看或编辑原文</summary><label>高级完整 YAML<textarea v-model="yaml" rows="9" spellcheck="false" @input="profileCheck=null"></textarea></label></details><details v-if="configInventory.length" class="configuration-inventory"><summary>核对全部已有配置项 · {{configInventory.length}} 项</summary><table><thead><tr><th>配置项</th><th>编辑位置 / 用途</th></tr></thead><tbody><tr v-for="item in configInventory" :key="item.path"><td>{{item.path}}</td><td>{{item.location}} · {{item.hint}}</td></tr></tbody></table></details><button :disabled="busy" @click="checkProfile">检查配置与工具路径</button><details v-if="profileCheck" class="profile-check" :open="profileCheck.checks.some((item:any)=>!item.available)"><summary>配置路径已检查 · 工具可用 {{profileCheck.checks.filter((item:any)=>item.available).length}} / {{profileCheck.checks.length}} · 展开详情</summary><p>工程：{{ profileCheck.project_root }}</p><p>独立数据：{{ profileCheck.data_root }}</p><p v-for="item in profileCheck.checks">{{ item.tool }}：{{ item.available ? '路径可用' : '缺失' }} · {{ item.path }} {{ item.repair }}</p><div class="banner warning">{{ profileCheck.note }}</div></details></template>
            <div v-if="yamlBackup && wizardStep===4" class="banner" role="note"><p>同步前原文已备份 · {{yamlBackup.bytes}} 字节 · {{yamlBackup.id.slice(0,12)}}</p><button @click="restoreYaml">恢复同步前原文</button></div>
            </div><div class="wizard-actions"><button v-if="wizardStep>1" @click="previousStep">上一步</button><button v-if="wizardStep<4" class="primary" @click="nextStep">下一步</button><button v-else :class="{primary:!savedProfileReady}" :disabled="!profileCheck || busy" @click="saveProfile">保存独立配置</button><button v-if="wizardStep===4" class="primary" :disabled="busy||taskCreationPending||!yaml.trim()" @click="prepareAndLaunch">开始此配置扫描</button></div></fieldset>
          </section><section class="panel"><h2>构建与执行边界</h2><p>真实宏和目标必须来自实际编译命令，工程名称和芯片标签不替代编译参数。</p><p>开始扫描会先检查并保存，再验证真实构建。也可在此单独检查，查看目标、宏和逐文件编译参数。</p><BuildPreflight :profile="savedProfileReady?editedProfile:null" :disabled="busy" @tasks="openTasks" /><ReviewMaterials ref="materialsRef"/><button @click="go('tasks')">进入扫描任务中心</button><p v-if="profileError" class="banner error" role="alert">{{profileError}}</p><h3>已保存配置</h3><button v-for="profile in profileList" class="profile" :disabled="busy" @click="openProfile(profile)">{{ profile.name || profile.id }} · 打开完整 YAML</button></section></div>
        </template>
        <template v-else-if="scan&&!scanReady&&['variables','coverage','opencode','reviews'].includes(route)"><section class="panel" role="status"><h2>{{summaryError?'当前结果未能读取':'正在读取结果'}}</h2><p>批次 {{scan}}。结果读取成功后才能查看变量和人工确认；已有数据和草稿保留。</p><p v-if="summaryError">{{summaryError}}</p><div class="actions"><button :disabled="busy" @click="run(refresh)">重试读取</button><button :disabled="busy" @click="go('history')">选择其他历史结果</button></div></section></template><template v-else-if="summary?.legacy_degraded&&['variables','coverage','opencode','reviews'].includes(route)"><h1>未恢复可信静态证据</h1><p>当前仅查看未验证原件；不能人工确认或重新复核，也不能从零对象推断安全。</p><LegacyArchive :scan="scan" :degraded="true" /></template>
        <template v-else-if="isWorkbench">
          <div class="page-heading"><div><h1>{{ route==='reviews' ? '人工确认工作台' : '变量与风险' }}</h1></div><div v-if="route==='reviews' && results" class="human-counts"><span>待人工 {{results.pending_count||0}}</span><span>无需人工 {{results.human_counts.NOT_REQUIRED||0}}</span></div><button v-if="route==='reviews' && scan" :disabled="busy" @click="continueReview">继续上次位置</button></div>
          <ScanDiff v-if="summary?.diff" :key="scan" :scan="scan" :diff="summary.diff" :busy="busy" compact @impacts="showDiffImpacts" @select="openDiffObject"/>
          <WorkspaceDialog v-if="filtersOpen" title="筛选变量与风险" @close="closeFilters"><AdvancedFilters v-model="advanced" @change="filter"/><div class="filter-grid"><label>当前分析结论<select aria-label="当前分析结论" v-model="extra.current_result" :disabled="busy" @change="filter"><option value="">全部当前结论</option><option v-for="state in ['CONFIRMED','LIKELY','UNKNOWN','SAFE','SHARED_NO_REVIEW','CONTAINER','OUT_OF_BUILD','NON_STORAGE','INVENTORY']" :value="state">{{label(state)}}</option></select></label><label>原始静态分类<select aria-label="静态分类" :disabled="busy" v-model="classification" @change="filter"><option value="">全部静态分类</option><option v-for="state in ['SUSPECT','UNKNOWN','SAFE_PROVEN','SHARED_NO_REVIEW','CONTAINER','OUT_OF_BUILD','NON_STORAGE']" :value="state">{{ label(state) }}</option></select></label><label>人工状态<select aria-label="人工状态" :disabled="busy" v-model="humanFilter" @change="filter"><option value="">全部人工状态</option><option v-for="state in ['PENDING','CONFIRMED_RISK','CONFIRMED_SAFE','NEED_MORE_EVIDENCE','RECHECK_REQUIRED','CONFLICT']" :value="state">{{ label(state) }}</option></select></label><label>定义文件包含<input v-model="extra.file" :disabled="busy" @input="textFilterUpdates.schedule" @compositionstart="textFilterUpdates.cancel" @keydown.enter="submitTextFilter"></label><label>访问函数身份包含<input v-model="extra.function" :disabled="busy" @input="textFilterUpdates.schedule" @compositionstart="textFilterUpdates.cancel" @keydown.enter="submitTextFilter"></label><label>执行上下文 / IRQ 身份<input v-model="extra.context" :disabled="busy" @input="textFilterUpdates.schedule" @compositionstart="textFilterUpdates.cancel" @keydown.enter="submitTextFilter" placeholder="例如 main、usart；精确身份"></label><label>AI 复核状态<select aria-label="AI 复核状态" v-model="extra.ai_state" :disabled="busy" @change="filter"><option value="">全部 AI 状态</option><option v-for="state in ['PENDING','DONE','TECH_FAILED','CONFIRMED','LIKELY','REVIEWED_SAFE','FALSE_POSITIVE','NEED_MORE_CONTEXT','NOT_QUEUED']" :value="state">{{label(state)}}</option></select></label><label>风险处理状态<select aria-label="风险处理状态" v-model="extra.handling_status" :disabled="busy" @change="filter"><option value="">全部处理状态</option><option v-for="state in ['TODO','FIXING','TO_VERIFY','CLOSED','ACCEPTED_RISK','CONFLICT']" :value="state">{{label(state)}}</option></select></label><label>对象覆盖状态<select aria-label="对象覆盖状态" v-model="extra.coverage" :disabled="busy" @change="filter"><option value="">全部覆盖状态</option><option v-for="state in ['COMPLETE','PARTIAL','FAILED','UNKNOWN']" :value="state">{{label(state)}}</option></select></label><label>列表排序<select aria-label="列表排序" v-model="extra.sort" :disabled="busy" @change="filter"><option value="priority">风险优先</option><option value="name">变量名称（字典序）</option><option value="definition">定义位置</option><option value="review_priority">待办优先级</option></select></label><label>排序方向<select aria-label="排序方向" v-model="extra.order" :disabled="busy" @change="filter"><option value="asc">升序</option><option value="desc">降序</option></select></label></div><template #footer><span>{{listAligned?'匹配 '+total+' 项':'列表待同步'}} · 修改条件后自动查询</span><div class="actions"><button :disabled="busy" @click="clearFilters">清空筛选</button><button class="primary" @click="closeFilters">查看结果</button></div></template></WorkspaceDialog>
          <ExcelExport v-if="scanReady" :key="scan" v-model="exportSelection" :scan="scan" :project="summary?.identity?.project_name||summary?.binding?.project_id" :query="exportQuery" :items="items" :total="total"/><div v-if="scanReady" ref="workbenchElement" class="workbench" :class="{'has-selection':!!selected,'focus-detail':focusEvidence&&!!selected}" :style="{'--list-width':split+'%','--workbench-min-height':minimumPaneHeight+'px'}"><section class="list-panel panel"><button v-if="fromCoverage" :disabled="busy" @click="go('coverage')">返回覆盖诊断</button><p v-if="extra.symbol_id" class="identity">精确定位：{{extra.symbol_id}} <button :disabled="busy" @click="extra.symbol_id='';filter()">清除精确定位</button></p><div class="list-filters"><form @submit.prevent="searchList"><label for="variable-search" class="sr-only">查找变量、文件或规范身份</label><input id="variable-search" v-model="search" :disabled="busy" placeholder="变量 / 文件 / symbol_id"><button :disabled="busy">搜索</button><button type="button" @click="filtersOpen=true">筛选</button></form><div class="filter-summary"><span :title="filterDescription">{{filterDescription}}</span><button :disabled="busy" @click="clearFilters">清空</button></div></div><p v-if="listError" class="banner warning" role="alert">{{listError}}</p><div class="symbol-list"><div v-for="item in (listMatches?items:[])" :key="rowKey(item)" class="selectable-symbol"><input type="checkbox" :aria-label="'勾选 '+item.name+' '+item.symbol_id+' '+item.evidence_side" :checked="exportSelection.some(r=>rowKey(r)===rowKey(item))" @change="exportSelection=($event.target as HTMLInputElement).checked?[...exportSelection,{symbol_id:item.symbol_id,evidence_side:item.evidence_side||'current'}]:exportSelection.filter(r=>rowKey(r)!==rowKey(item))"><button :class="{selected:selected&&rowKey(selected)===rowKey(item)}" class="symbol" :disabled="busy" @click="select(item)"><strong>{{ item.name }}</strong><div><span v-if="item.evidence_side==='baseline'" class="tag">{{objectEvents[item.diff_change?.object_event] || '基准侧证据'}}</span><span class="tag" :class="item.current_result">{{label(item.current_result)}}</span><span class="tag" :class="item.confirmation_state">{{confirmation(item)}}</span><small>{{resultOrigin(item)}}<span v-if="item.human.decision!=='PENDING'"> · 人工记录：{{label(item.human.decision)}}</span></small></div><small>{{ item.definition_file ? item.definition_file+':'+(item.definition_line||'?') : '定义位置未记录' }}</small><small v-if="translationUnitHint(item)" class="translation-unit" :title="translationUnitHint(item)">编译单元：{{translationUnitHint(item)}}</small></button></div><p v-if="listAligned && !listError && !loading && !items.length">{{summary?.diff&&results.total===0 ? '本次没有可列出的差异变量。' : '没有匹配对象，请调整筛选。'}}</p></div><div class="page-controls"><span role="status">{{loading?'读取中…':!listAligned?'列表待同步…':`匹配 ${total} 项 · ${total?offset+1:0}–${Math.min(offset+50,total)}`}}</span><button :disabled="!listAligned || offset===0 || busy" @click="page(-1)">上一页</button><button :disabled="!listAligned || offset+50>=total || busy" @click="page(1)">下一页</button></div>
          </section><div class="splitter" role="separator" aria-label="调整列表与证据宽度" aria-orientation="vertical" tabindex="0" :aria-valuenow="Math.round(split)" aria-valuemin="30" aria-valuemax="46" @pointerdown="resizeSplit" @pointermove="resizeSplit" @keydown="splitKey"></div><section class="detail-panel panel" :key="selected ? rowKey(selected) : ''"><template v-if="selected"><div class="detail-summary"><p v-if="detailError||detailRevision!==summary.result_revision" role="status" class="muted">{{detailError||'详情待同步…'}}</p><div class="detail-heading"><h2 :title="selected.name">{{ selected.name }}</h2><div class="actions"><button class="pane-toggle" @click="returnList">返回列表</button><button :disabled="busy||navigationTarget(-1)===null" @click="adjacent(-1)">上一项</button><button :disabled="busy||navigationTarget(1)===null" @click="adjacent(1)">下一项</button><button @click="focusEvidence=!focusEvidence">{{focusEvidence?'恢复双栏':'专注阅读'}}</button><button @click="copyName">复制全名</button></div></div><p v-if="translationUnitHint(selected)" class="identity" :title="translationUnitHint(selected)">编译单元：{{translationUnitHint(selected)}}</p><details class="object-identity"><summary>定义位置与完整身份</summary><p>{{selected.definition_file}}:{{selected.definition_line}}</p><p class="identity">{{selected.symbol_id}}</p></details><p class="conclusion">{{selected.evidence_side==='baseline'?'基准侧分析':'当前分析'}}：{{label(selected.current_result)}}（{{resultOrigin(selected)}}）；{{confirmation(selected)}}。<small><template v-if="selected.static_classification_derived">归档未记录本项静态分类；按已保存的对象类型显示容器汇总</template><template v-else>原始静态：{{label(selected.static_classification)}}</template>；人工记录：{{human?.decision==='PENDING'?'尚无人工记录':label(human?.decision||'PENDING')}}。归档证据不代表目标板实测。</small></p>
            <DiffObject v-if="selected.diff_change" :scan="scan" :change="selected.diff_change"/></div><div class="detail-tabs" role="tablist" aria-label="证据分组"><button v-for="[id,title] in [['ai','OpenCode结论'],['access','时序与访问'],['relations','调用与保护'],['source','归档源码'],['history','人工历史']]" role="tab" :aria-selected="detailTab===id" @click="detailTab=id">{{ title }}</button></div>
            <div class="detail-evidence"><button v-if="selected.ai_answer_count&&detailTab!=='ai'" @click="detailTab='ai'">查看最新OpenCode结论</button><p v-if="!selected.requires_human_review" class="banner">该对象无需人工确认，已从人工待办中排除；原始证据与人工记录仍可查看。</p><SymbolAI v-if="detailTab==='ai'" :scan="detailScan" :symbol="selected.symbol_id" :revision="summary.result_revision" :poll-cycle="pollCycle" @source="openSource"/>
            <section v-show="detailTab==='access'" class="detail-group"><h3>潜在并发与判定条件</h3><p>展开静态理由查看成立前提；证据不足时保持未知。推断时序不是硬件采集。</p><FindingCard v-for="record in findings?.items" :key="record.node" :scan="detailScan" :node="record.node" :summary="record.summary" @source="openSource"/><p v-if="findings?.total===0">本对象没有独立finding；请核对变量覆盖状态。</p>
            <h3>访问证据 · {{accesses?'共 '+accesses.total+' 项':'待同步'}}</h3><article v-for="record in accesses?.items" :key="record.ordinal" class="access-row"><strong>{{ label(record.summary.access_kind || '') }} · {{ record.summary.file }}:{{ record.summary.line }}</strong><p><EvidenceIdentity :scan="detailScan" kind="function" :id="record.summary.function_id"/> · {{ record.summary.expression || record.summary.source_text }}</p><button @click="openSource({file:record.summary.file,line:record.summary.line||1})">定位此访问代码</button><EvidenceNode :scan="detailScan" :node="record.node" :title="'完整访问 #'+(record.ordinal+1)"/></article><p v-if="accessPageError" role="alert">{{accessPageError}}</p><button v-if="accesses?.next_offset != null" :disabled="accessPageRequest !== null" @click="loadNextAccessPage">{{accessPageRequest ? '正在读取访问…' : accessPageError ? '重试读取访问' : '继续读取访问'}}</button></section>
            <section v-show="detailTab==='relations'" class="detail-group"><h3>需要核对的调用与保护</h3><p class="muted">先核对谁访问、能否交错、保护是否覆盖；点击需要的部分查看。</p><details class="evidence-section"><summary>追溯调用入口 · 谁调用了这些访问函数</summary><CallTree :key="selected.symbol_id" :scan="detailScan" :symbol="selected.symbol_id"/></details><div v-for="item in usefulEvidence" :key="item.id" class="evidence-section"><p class="muted">{{evidenceHints[item.key]}}</p><EvidenceNode :scan="detailScan" :node="item.id" :title="field(item.key)"/></div><details class="advanced-evidence"><summary>更多技术证据与原始字段</summary><p class="muted">包含完整调用、别名、存储身份、空集合及未来字段；日常可先看判定理由与访问代码。</p><EvidenceNode :scan="detailScan" :node="selected.node" title="完整规范对象"/></details></section>
            <section v-if="detailTab==='source' && sourceLocation" class="detail-group"><SourceViewer :scan="detailScan" :file="sourceLocation.file" :line="sourceLocation.line"/></section>
            <section v-show="detailTab==='history'" class="detail-group"><h3>不可变确认历史 · {{human?human.history.length+' 个本轮事件':'待同步'}}</h3><section v-if="human?.prior_reviews?.length" class="banner warning"><h4>{{ human?.inherited ? '完整输入与事实未变，沿用原人工确认' : human?.conflict ? '来源确认存在冲突，请显式解决' : '旧扫描确认保留为历史，当前证据须重新确认' }}</h4><details v-for="prior in human.prior_reviews"><summary>旧扫描 {{prior.binding.scan_id}} · {{prior.events.length}} 个原始事件</summary><article v-for="event in prior.events" class="history-event"><strong>{{label(event.decision)}}</strong><p>{{event.reviewer}} · {{event.timestamp}} · {{event.device}}</p><p>{{event.comment}}</p><small>旧证据指纹 {{event.fingerprint}}</small></article></details></section><article v-for="event in human?.history" class="history-event"><strong>{{ label(event.decision) }} · {{ label(event.handling_status) }}</strong><p>{{ event.reviewer }} · {{ event.timestamp }} · {{ event.device }}</p><p>{{ event.comment }}</p><small>{{ event.event_id }}</small></article></section>
            </div>
            <section class="review-controls"><p v-if="!selected.requires_human_review&&['CONFIRMED_RISK','CONFLICT','RECHECK_REQUIRED'].includes(selected.human_record_decision)" class="banner warning" role="alert">当前分析无需人工确认，但原人工记录为 {{label(selected.human_record_decision)}}；记录仍然有效保留，请查看人工历史，必要时填写依据后更正。</p><p v-if="!reviewExpanded&&draftWarning" class="banner warning" role="alert">{{draftWarning}}</p><p v-if="!reviewExpanded&&human?.conflict" class="banner error" role="alert">人工确认存在冲突，请展开填写区并核对人工历史。</p><div class="review-toggle"><button type="button" :aria-expanded="reviewExpanded" @click="reviewExpanded=!reviewExpanded">{{reviewExpanded?'收起填写区':selected.requires_human_review?'填写人工确认':'人工记录（无需确认）'}}</button><span class="review-subject" aria-label="当前确认对象"><strong>{{summary?.identity?.project_name||'工程名称未记录'}} · {{selected.name}}</strong><span>{{selected.definition_file||'定义位置未记录'}}{{selected.definition_line?':'+selected.definition_line:''}} · 人工：{{confirmation(selected)}}</span><span v-if="translationUnitHint(selected)" :title="translationUnitHint(selected)">编译单元：{{translationUnitHint(selected)}}</span><span v-if="comment.trim()">当前对象有未提交依据</span></span></div><div v-show="reviewExpanded" class="review-content"><p v-if="draftCount" class="muted" role="status">本标签页 {{draftCount}} 份未提交草稿已保留；刷新可恢复，尚未提交。</p><p v-if="draftWarning" class="banner warning" role="alert">{{draftWarning}}</p><p v-if="!human" role="status">当前对象证据待同步，读取成功后可填写确认。</p><details v-if="human?.inherited" class="review-extra"><summary>已沿用原确认 · 展开来源</summary><p><strong>沿用：{{ label(human.decision) }}</strong><span v-for="origin in human.inherited_sources" :key="origin.event_id"> · {{ origin.reviewer }} · {{ origin.timestamp }} · 原扫描 {{ origin.scan_id }}</span>。可查看“人工历史”中的原依据，或填写理由撤销。</p></details><div v-if="human?.conflict" class="banner error">离线并行确认冲突：先核对“人工历史”，填写依据后显式合并全部分支。</div><div v-if="conflictLatest" class="banner warning"><h4>最新已提交记录</h4><p v-for="e in conflictLatest.heads">{{e.reviewer}} · {{e.timestamp}} · {{label(e.decision)}}<br>{{e.comment}}</p><p>我的待提交内容：{{comment}}</p><button @click="acceptLatest">已核对最新记录，保留草稿继续提交</button><button @click="run(discardDraft)">放弃我的草稿</button></div><div v-if="pendingOperation" role="status">保存结果待核对，原操作已保留。<button :disabled="busy" @click="saveDecision(pendingOperation.decision,pendingOperation.undo)">核对保存结果</button></div><div class="review-fields"><label>确认者<input aria-label="确认者" title="当前个人会话；由服务端记录" readonly v-model="reviewer" :disabled="busy || !human || !!pendingOperation" placeholder="姓名或团队声明"></label><label>独立处理状态（不改变静态 / AI）<select v-model="handling" :disabled="busy || !human || !!pendingOperation" aria-label="独立处理状态"><option v-for="state in ['TODO','FIXING','TO_VERIFY','CLOSED','ACCEPTED_RISK']" :value="state">{{ label(state) }}</option></select></label></div><label>依据 / 修改或撤销理由<textarea v-model="comment" :disabled="busy || !human || !!pendingOperation" rows="3" :placeholder="human?.conflict ? '合并冲突必须填写核对依据或证据引用' : '确认无风险必须填写依据或证据引用'"></textarea></label></div><div v-show="reviewExpanded" class="decision-actions"><button :disabled="busy || !human || !!pendingOperation || !!conflictLatest || !reviewer.trim() || (human?.conflict && !comment.trim())" @click="saveDecision('CONFIRMED_RISK')">{{human?.conflict ? '合并冲突并确认有风险' : '确认有风险'}}</button><button :disabled="busy || !human || !!pendingOperation || !!conflictLatest || !reviewer.trim() || !comment.trim()" @click="saveDecision('CONFIRMED_SAFE')">{{human?.conflict ? '合并冲突并确认无风险' : '确认无风险'}}</button><button :disabled="busy || !human || !!pendingOperation || !!conflictLatest || !reviewer.trim() || (human?.conflict && !comment.trim())" @click="saveDecision('NEED_MORE_EVIDENCE')">{{human?.conflict ? '合并冲突并保留待核实' : '暂无法确认'}}</button><button :disabled="busy || !human || !!pendingOperation || !!conflictLatest || !comment.trim() || (!human?.heads?.length && !human?.inherited) || human?.conflict" @click="saveDecision('PENDING', true)">撤销上次确认</button></div></section>
          </template><div v-else class="empty"><h2>选择左侧对象查看完整证据</h2><p>支持同名static的独立身份。Ctrl+F查找，Esc返回列表。</p><p v-if="draftCount" role="status">本窗口保留 {{draftCount}} 份未提交草稿，重新选择对应对象可继续填写。刷新后可在本标签页恢复。</p></div></section></div><section v-else-if="scan" role="status">当前批次等待读取。</section><section v-else class="panel empty">尚无结果包。请先从“数据与共享”导入。</section>
        </template>
        <template v-else-if="route==='coverage'"><CoverageCenter v-if="scan&&summary" :key="scan" :scan="scan" :roots="summary.roots" @symbol="openCoverageSymbol"/><p v-else>{{scan?'正在读取当前归档；若读取失败，请查看上方诊断。':'尚无可查看的归档。'}}</p></template>
        <template v-else-if="route==='history'"><HistoryCenter :can-manage="admin" v-if="bootstrap" :data-root="bootstrap.data_root" :busy="busy" @open="openScan" @continue="continueReview" @symbol="openHistorySymbol" /></template>
        <template v-else-if="route==='sharing'"><div class="page-heading"><div><h1>数据与共享</h1><p>完整包可在无原固件的电脑查看归档并继续确认。导出可能含敏感代码与备注，请按团队规则分享。</p></div><button :disabled="busy" @click="sharingTab='multicore';multicoreRef?.open()">合并已有多核结果</button></div><div class="section-tabs" role="tablist" aria-label="数据与共享分组"><button v-for="[id,title] in [['exchange','结果交接'],['migration','旧结果迁移'],['storage','空间与清理'],['multicore','多核合并']]" role="tab" :aria-selected="sharingTab===id" @click="sharingTab=id;if(id==='multicore')multicoreRef?.open()">{{title}}</button></div><div v-show="sharingTab==='exchange'" class="overview-columns"><section class="panel"><h2>导入完整结果</h2><p>校验ZIP路径、数据库结构、全部证据哈希与人工历史后原子发布；失败保留已有数据。</p><label>选择 .ecra-report<input type="file" accept=".ecra-report" :disabled="busy||importPending" @change="importFile($event)"></label><template v-if="scan"><h3>合并人工确认增量</h3><label>选择 .ecra-review-delta<input type="file" accept=".ecra-review-delta" :disabled="busy||importPending" @change="importFile($event,true)"></label><p>重复导入去重；并行决定保留双方事件，进入显式冲突。</p></template></section><section class="panel"><h2>导出当前归档</h2><p>{{ scan || '尚未选择归档' }}</p><template v-if="scan"><label>完整包压缩<select aria-label="完整包压缩" v-model="archiveCompression" :disabled="busy"><option value="compact">省空间（压缩较慢）</option><option value="deflate">快速（文件较大）</option></select></label><p class="muted">两种方式均包含相同的完整证据和人工记录；人工确认增量不受此选项影响。</p></template><div v-if="scan" class="actions"><button :disabled="busy" @click="exportFile('full')">导出标准完整包</button><button :disabled="busy" @click="exportFile('delta')">导出人工确认增量</button></div></section></div><div v-show="sharingTab==='multicore'"><MulticoreCenter ref="multicoreRef" :scans="scans" :busy="busy" @tasks="openTasks"/></div><div v-show="sharingTab==='migration'"><MigrationCenter @completed="readPage(async()=>{storage=await api('/storage');scans=(await api('/scans')).items})" @open="openScan" /><LegacyArchive v-if="summary?.legacy_warning" :key="scan" :scan="scan" :degraded="summary.legacy_degraded" @evidence="go('coverage')" /></div><div v-show="sharingTab==='storage'"><section class="panel"><h3>真实数据占用</h3><p class="muted">采样时间 {{storage?.sampled_at || '尚未读取'}}</p><button :disabled="busy" @click="run(async()=>{storage=await api('/storage')})">更新空间占用</button><StorageUsage :storage="storage"/></section><CleanupCenter /></div></template>
        <template v-else-if="route==='tasks'"><TaskCenter :focus-task="requestedTask" :last-task="taskFocus" :launch-disabled="busy" @focus="rememberTask" @open="openScan" @results-changed="resultChanged" /></template>
        <template v-else-if="route==='opencode'"><ReviewCenter v-if="scan&&summary" :key="scan" :scan="scan" :project-id="summary.binding.project_id" :profile-id="summary.binding.profile_id" :can-review="summary.can_review" @tasks="openTasks"/><section v-else class="panel"><h1>OpenCode 复核</h1><p>{{scan?'等待读取当前批次。':'先打开已保存的真实扫描或结果包。案例库与工程背景可以提前编辑。'}}</p><ReviewMaterials/></section></template>
        <template v-else><h1>设置与验收状态</h1><p v-if="bootstrap?.preference_warning" role="alert" class="banner warning">{{bootstrap.preference_warning}}</p><DataRootSettings :busy="busy"/><section class="panel"><h2>明确的能力边界</h2><p v-for="item in bootstrap?.limits">{{ item }}</p><p>大型整轮 Diff/恢复、32GB 真机、干净离线电脑和人工 UAT 仍待验；其他 G2 工程按获准范围待验，不宣称完整发布。</p></section></template>
        <div v-show="route==='sharing'" class="sharing-progress">
          <ImportProgress v-if="admin" :busy="busy" @completed="imported" @open="openScan" @continue="continueReview" />
          <ExportProgress v-if="admin" />
        </div>
      </main>
    </div>
    <DirectoryBrowser v-if="directoryMode" :multiple="directoryMode==='exclude-file'" :kind="directoryMode==='exclude-file'?'project_file':directoryMode==='database'?'compile_database':directoryMode==='toolchain'?'toolchain':undefined" :title="directoryMode==='exclude-file'?'选择要排除变量的文件':directoryMode==='database'?'选择编译数据库文件':directoryMode==='toolchain'?'选择 Toolchain 文件':directoryMode==='project'?'选择固件目录':directoryMode==='include'?'选择变量纳入目录':'选择变量排除目录'" :start="projectRoot" :root="['include','exclude','exclude-file'].includes(directoryMode)?projectRoot:undefined" @selected="directorySelected" @selected-files="excludedFilesSelected" @close="directoryMode=''"/>
  </div>
</template>
