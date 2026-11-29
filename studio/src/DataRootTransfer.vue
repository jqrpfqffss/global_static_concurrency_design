<script setup lang="ts">
import { onMounted,onUnmounted,ref,watch } from 'vue'
import { api } from './api'
import DirectoryBrowser from './DirectoryBrowser.vue'
const props=defineProps<{currentRoot:string,workspace:string,legacySource:string,busy:boolean}>()
const emit=defineEmits<{activate:[path:string]}>()
const source=ref(props.legacySource||''),target=ref(props.workspace+'/data-roots/legacy'),restore=ref(Boolean(props.legacySource)),closed=ref(false),plan=ref<any>(null),job=ref<any>(null),history=ref<any[]>([]),working=ref(false),error=ref(''),browser=ref<'source'|'target'|null>(null)
let timer:any=null,alive=true
const readingRecord=ref(false)
let unreadableReads=0
const names:Record<string,string>={UNREADABLE:'复制记录无法读取',RUNNING:'准备复制',COPYING:'复制并校验文件',VALIDATING:'校验数据库与人工历史',PUBLISHING:'发布已校验副本',COMPLETE:'复制完成',FAILED:'失败，原数据保留',INTERRUPTED:'已中断，可重新校验后恢复'}
function state(value:string){return names[value]||'未识别状态：'+value}
function active(value:any){return value&&['RUNNING','COPYING','VALIDATING','PUBLISHING'].includes(value.state)}
function bytes(value:number){return new Intl.NumberFormat('zh-CN').format(value||0)+' 字节'}
async function read(){history.value=(await api('/data-transfers')).items;if(!job.value&&history.value.length)job.value=history.value[0]}
async function check(){working.value=true;error.value='';plan.value=null;try{plan.value=await api('/data-transfers/preview','POST',{source:restore.value?source.value:props.currentRoot,target:target.value,closed:closed.value})}catch(e:any){error.value=e.message}finally{working.value=false}}
async function start(){if(!plan.value)return;working.value=true;error.value='';try{const value=await api('/data-transfers','POST',{source:plan.value.source,target:plan.value.target,revision:plan.value.revision,closed:closed.value});job.value=await api('/data-transfers/'+value.id);plan.value=null}catch(e:any){error.value=e.message}finally{working.value=false}}
async function resume(value:any){working.value=true;error.value='';try{const result=await api('/data-transfers/'+encodeURIComponent(value.id)+'/resume','POST',{closed:closed.value});job.value=await api('/data-transfers/'+result.id)}catch(e:any){error.value=e.message}finally{working.value=false}}
async function refreshRecord(){
  const id=job.value?.id
  if(!id||readingRecord.value)return
  readingRecord.value=true
  try{
    const record=await api('/data-transfers/'+encodeURIComponent(id))
    if(!alive||job.value?.id!==id)return
    unreadableReads=record.state==='UNREADABLE'?unreadableReads+1:0
    job.value=record
    error.value=''
    if(!active(record)&&record.state!=='UNREADABLE')await read()
  }catch(e:any){
    if(alive&&job.value?.id===id){
      if(job.value.state==='UNREADABLE')unreadableReads++
      error.value=e.message
    }
  }finally{readingRecord.value=false}
}
async function poll(){
  if(!alive)return
  try{
    if(active(job.value)||(job.value?.state==='UNREADABLE'&&unreadableReads<3))await refreshRecord()
  }finally{if(alive)timer=setTimeout(poll,800)}
}
watch(()=>job.value?.id,()=>{unreadableReads=0})
watch([source,target,restore,closed],()=>{plan.value=null})
onMounted(async()=>{try{await read()}catch(e:any){error.value=e.message}void poll()})
onUnmounted(()=>{alive=false;if(timer)clearTimeout(timer)})
</script>
<template>
 <section class="panel root-transfer" aria-label="整套数据复制与恢复">
  <h2>整套数据复制与恢复</h2>
  <p>复制并校验工程、扫描、复核、人工记录和暂停任务，原目录保留。</p>
  <label class="restore-option"><input type="checkbox" v-model="restore" :disabled="working||busy||active(job)">从旧 Studio 数据目录迁移</label>
  <template v-if="restore"><label>旧数据目录<input v-model="source" :disabled="working||busy||active(job)"></label><button :disabled="working||busy||active(job)" @click="browser='source'">浏览来源目录</button>
   <label class="restore-option"><input type="checkbox" v-model="closed" :disabled="working||busy||active(job)">旧 Studio、扫描和复核写入进程均已退出</label></template>
  <p v-else class="identity">来源：{{currentRoot}}</p>
  <label>workspace/data-roots 下的目标空目录<input v-model="target" :disabled="working||busy||active(job)"></label>
  <div class="actions"><button :disabled="working||busy||active(job)" @click="browser='target'">浏览复制目标</button><button :disabled="working||busy||active(job)||!target" @click="check">检查整套复制计划</button></div>
  <div v-if="plan" class="banner"><p class="identity">{{plan.source}} → {{plan.target}}</p><p>文件 {{plan.files}} 个 · {{bytes(plan.bytes)}}。{{plan.retention}}</p><p>{{plan.activation}}</p><button class="primary" :disabled="working||busy||active(job)" @click="start">开始完整复制并校验</button></div>
  <p v-if="working" role="status">正在核对整套复制操作…</p>
  <section v-if="job" class="banner" aria-live="polite"><h3>{{state(job.state)}}</h3><p class="identity">{{job.source}} → {{job.target}}</p>
   <p v-if="job.total_files!==undefined">已校验 {{job.copied_files}} / {{job.total_files}} 个文件 · {{bytes(job.copied_bytes)}} / {{bytes(job.total_bytes)}}；恢复复用 {{job.reused_files||0}} 个。</p>
   <p v-if="job.state==='VALIDATING'">正在校验完整数据库、人工历史和活动配置路径；所需时间未知。</p>
   <template v-if="job.state==='COMPLETE'"><p>文件摘要、数据库和归档已校验，副本已发布。</p>
    <p>旧副本仍占用空间。核对新目录中的历史后，可在文件资源管理器中手动清理已验证的旧目录 {{job.result?.verified_source || job.source}}（已复制文件的逻辑容量 {{bytes(job.result?.verified_source_bytes || job.total_bytes)}}）。</p>
    <button :disabled="working||busy" @click="emit('activate',job.target)">选择新副本作为启动数据目录</button>
   </template>
   <p v-if="job.error" role="alert">{{job.error}}</p>
   <button v-if="job.state==='UNREADABLE'" :disabled="working||busy||readingRecord" @click="refreshRecord">重新读取复制记录</button>
   <button v-if="['FAILED','INTERRUPTED','PUBLISHING'].includes(job.state)&&job.journal" :disabled="working||busy" @click="resume(job)">重新校验并恢复复制</button>
  </section>
  <p v-if="error" class="banner error" role="alert">整套复制未完成：{{error}}</p>
  <details v-if="history.length"><summary>复制与恢复历史（{{history.length}} 项）</summary><article v-for="item in history" :key="item.id"><p>{{item.started}} · {{state(item.state)}}</p><p class="identity">{{item.source}} → {{item.target}}</p><button @click="job=item" :disabled="active(job)||working">查看此操作</button></article></details>
  <DirectoryBrowser v-if="browser" :title="browser==='source'?'选择完整Studio来源目录':'选择复制目标空目录'" purpose="data" :start="browser==='source'?source:target||currentRoot" @selected="value=>{if(browser==='source')source=value.path;else target=value.path;browser=null}" @close="browser=null"/>
 </section>
</template>
<style scoped>
.root-transfer{margin-top:16px}.root-transfer .identity{overflow-wrap:anywhere}.restore-option{display:flex;gap:8px;align-items:center}.restore-option input{width:20px;height:20px;flex-shrink:0}.root-transfer article{padding:8px 0;border-top:1px solid #d9e1ed}
</style>
