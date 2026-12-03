<script setup lang="ts">
import {computed,ref,onMounted,onUnmounted,watch} from 'vue'
import {api,ApiError,download,label} from './api'
import {operationId,personalLocal,personalSession} from './personalStorage'
import WorkspaceDialog from './WorkspaceDialog.vue'
const props=defineProps<{scan:string,query:any,items:any[],total:number,project:string}>()
const chosen=defineModel<any[]>({required:true})
const opened=ref(false),scope=ref('filtered'),fields=ref<string[]>([]),details=ref<string[]>([]),options=ref<any>(null),preview=ref<any>(null),jobs=ref<any[]>([]),error=ref(''),message=ref(''),busy=ref(false),outside=ref(0),presetName=ref('我的预设'),presets=ref<Record<string,any>>({})
const groups=computed(()=>[...new Set<string>((options.value?.fields||[]).map((f:any)=>f.group))])
const key=(r:any)=>JSON.stringify([r.symbol_id,r.evidence_side||'current'])
const identity=(r:any)=>({symbol_id:r.symbol_id,evidence_side:r.evidence_side||'current'})
const config=()=>({scope:scope.value,query:props.query,selected:chosen.value,fields:fields.value,details:details.value})
async function run(fn:()=>Promise<void>){error.value='';busy.value=true;try{await fn()}catch(e:any){error.value=e.message}finally{busy.value=false}}
async function matching(){let offset=0;const result:any[]=[];while(true){const page=await api('/scans/'+encodeURIComponent(props.scan)+'/symbols/query','POST',{query:props.query,offset,limit:200,identities_only:true});result.push(...page.items.map(identity));if(page.next_offset===null)return result;offset=page.next_offset}}
function page(){const map=new Map(chosen.value.map(r=>[key(r),r]));for(const r of props.items)map.set(key(r),identity(r));chosen.value=[...map.values()]}
async function all(){chosen.value=await matching();outside.value=0}
async function check(remove=false){if(!chosen.value.length){outside.value=0;return}const current=new Set((await matching()).map(key));outside.value=chosen.value.filter(r=>!current.has(key(r))).length;if(remove){chosen.value=chosen.value.filter(r=>current.has(key(r)));outside.value=0}}
function move(index:number,step:number){const next=[...fields.value];[next[index],next[index+step]]=[next[index+step],next[index]];fields.value=next}
async function poll(){jobs.value=(await api('/excel-jobs')).items}
async function open(){opened.value=true;await inspect()}
async function inspect(){const frozen=config(),signature=JSON.stringify(frozen);const value=await api('/scans/'+encodeURIComponent(props.scan)+'/excel/preview','POST',frozen);if(signature===JSON.stringify(config()))preview.value=value}
async function create(){
 const pendingKey='excel-request:'+props.scan
 const old=JSON.parse(personalSession.getItem(pendingKey)||'null')
 if(old)message.value='正在核对上次导出请求，按上次已发送的范围和字段查询结果；完成后可再生成新的配置。'
 const payload=old||{operation_id:operationId(),spec:config()}
 personalSession.setItem(pendingKey,JSON.stringify(payload))
 let job
 try {job=await api('/scans/'+encodeURIComponent(props.scan)+'/excel/jobs','POST',payload)} catch(e) {
  // A definitive rejection did not accept this operation. Let the user correct
  // the selection; only an unknown outcome must keep the exact request for retry.
  if(e instanceof ApiError&&e.status>=400&&e.status<500&&e.code!=='DATABASE_BUSY'){
   personalSession.removeItem(pendingKey);message.value='请求未被接受，请调整导出范围或字段后重新生成。'
  } else {message.value='正在核对上次导出请求：原范围、字段和操作 ID 已保留，请再次点击生成以查询结果。'}
  throw e
 }
 personalSession.removeItem(pendingKey);jobs.value=[job,...jobs.value.filter(r=>r.id!==job.id)]
 await api('/personal/excel','PUT',{fields:fields.value,details:details.value,presets:presets.value})
 message.value='任务已接收；生成后点击下载。数量和版本以任务快照回执为准。'
}
function toggle(id:string){fields.value=fields.value.includes(id)?fields.value.filter(f=>f!==id):[...fields.value,id]}
let timer:ReturnType<typeof setInterval>|undefined
let inspectTimer:ReturnType<typeof setTimeout>|undefined
watch(()=>JSON.stringify(props.query),()=>{void run(()=>check());preview.value=null})
watch(chosen,()=>{personalLocal.setItem('excel-selection:'+props.scan,JSON.stringify(chosen.value));void check().catch(()=>{})},{deep:true})
watch([scope,fields,details],()=>{preview.value=null;if(inspectTimer)clearTimeout(inspectTimer);if(opened.value)inspectTimer=setTimeout(()=>void run(inspect),400)},{deep:true})
onMounted(()=>run(async()=>{
 options.value=await api('/scans/'+encodeURIComponent(props.scan)+'/excel/options')
 const saved=await api('/personal/excel');fields.value=saved?.fields||options.value.defaults;details.value=saved?.details||[];presets.value=saved?.presets||{}
 await poll();timer=setInterval(()=>void poll().catch(()=>{}),1500);await check()
}))
onUnmounted(()=>{if(timer)clearInterval(timer);if(inspectTimer)clearTimeout(inspectTimer)})
</script>
<template><section class="excel-bar"><div class="actions"><button :disabled="busy" @click="page">勾选当前页</button><button :disabled="busy" @click="run(all)">勾选全部匹配 {{total}} 项</button><button :disabled="busy||!chosen.length" @click="chosen=[];outside=0">清空勾选</button><span>已勾选 {{chosen.length}} 项</span><button class="primary" :disabled="busy||!options" @click="run(open)">导出 Excel</button></div><p v-if="outside">筛选外保留 {{outside}} 项 <button @click="run(()=>check(true))">移除筛选外对象</button></p><p v-if="error" class="banner error" role="alert">{{error}}</p>
<WorkspaceDialog v-if="opened" title="选择 Excel 导出内容" :error="error" @close="opened=false"><p><strong>{{project}}</strong> · 批次 {{scan}}</p><label>导出范围<select v-model="scope"><option value="filtered">当前筛选的全部匹配结果（{{total}} 项）</option><option value="selected">已勾选变量（{{chosen.length}} 项）</option><option value="all">当前批次全部变量（含本差异扫描的当前／基准侧对象）</option></select></label><p>同一对象在总览中只有一行。对象 ID 和证据侧自动保留，用于各明细表关联。</p>
<p>当前字段：{{fields.map(id=>options.fields.find((f:any)=>f.id===id)?.label).join("、")}}</p><details><summary>选择字段（{{fields.length}} 列）</summary><div class="actions"><button @click="fields=[...options.defaults]">恢复默认</button><button @click="fields=options.fields.map((f:any)=>f.id)">完整信息</button><button @click="fields=options.fields.filter((f:any)=>['定位信息','人工确认','追溯信息'].includes(f.group)).map((f:any)=>f.id)">人工复核</button></div><div class="filter-grid"><fieldset v-for="group in groups"><legend>{{group}}</legend><label v-for="f in options.fields.filter((f:any)=>f.group===group)" class="check-label" :title="f.description"><input type="checkbox" :checked="fields.includes(f.id)" @change="toggle(f.id)">{{f.label}}</label></fieldset></div><details><summary>调整列顺序</summary><div v-for="(f,i) in fields" class="actions"><span>{{i+1}}. {{options.fields.find((r:any)=>r.id===f)?.label}}</span><button :disabled="i===0" @click="move(i,-1)">上移</button><button :disabled="i===fields.length-1" @click="move(i,1)">下移</button></div></details></details>
<fieldset><legend>工作表</legend><p>固定：导出说明与汇总、变量总览</p><label v-for="(title,key) in options.details" class="check-label"><input type="checkbox" v-model="details" :value="key">{{title}}</label><p>超过单元格长度的正文自动进入“长正文”，保留全部段落。</p></fieldset>
<details><summary>我的导出预设</summary><div class="actions"><label>预设名称<input v-model="presetName"></label><button @click="run(async()=>{presets[presetName]={fields:[...fields],details:[...details]};await api('/personal/excel','PUT',{fields,details,presets});message='已保存个人预设'})">保存预设</button><button v-for="(p,name) in presets" @click="fields=[...p.fields];details=[...p.details]">{{name}}</button></div></details>
<section><h3>样例预览</h3><button :disabled="busy" @click="run(inspect)">更新预览</button><template v-if="preview"><p>预计 {{preview.count}} 个变量 · 结果版本 {{preview.result_revision}}</p><table><thead><tr><th>变量</th><th>定义文件</th><th>证据侧</th><th>页面结论</th></tr></thead><tbody><tr v-for="r in preview.examples"><td>{{r.name}}</td><td>{{r.definition_file}}</td><td>{{r.evidence_side==='baseline'?'基准':'当前'}}</td><td>{{label(r.current_result)}}</td></tr></tbody></table></template></section><p role="status">{{message}}</p><template #footer><span>正式生成固定已提交数据快照；他人继续确认不会改变本文件。</span><button class="primary" :disabled="busy||!fields.length" @click="run(create)">生成并准备下载</button></template></WorkspaceDialog>
<details v-if="jobs.length"><summary>Excel 导出任务 · {{jobs.length}} 个</summary><article v-for="job in jobs" :key="job.id"><strong>{{job.creator}} · {{job.scan_id}} · {{({QUEUED:'排队中',RUNNING:'生成中',CANCELLING:'取消中',COMPLETE:'已完成',CANCELLED:'已取消',FAILED:'失败',INTERRUPTED:'服务中断'} as Record<string,string>)[job.state]||job.state}}</strong><p>{{job.message}} {{job.completed||0}} 项 · {{job.error||''}}</p><p v-if="job.receipt">实际 {{job.receipt.count}} 项 · 快照 {{job.receipt.result_revision}} · {{job.snapshot_at}}</p><div class="actions"><button v-if="['QUEUED','RUNNING','CANCELLING'].includes(job.state)" @click="run(async()=>{await api('/excel-jobs/'+job.id+'/cancel','POST');await poll()})">取消此任务</button><button v-if="job.state==='COMPLETE'" @click="run(()=>download(job.result.download,job.result.filename))">下载／重新下载</button></div></article></details></section></template>
