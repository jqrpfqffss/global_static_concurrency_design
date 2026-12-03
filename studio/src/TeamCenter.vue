<script setup lang="ts">
import {ref,onMounted} from 'vue'
import {api} from './api'
import {copyText} from './personalStorage'
const team=ref<any>(null),people=ref<any[]>([]),name=ref(''),invite=ref(''),host=ref(''),message=ref(''),error=ref('')
const emit=defineEmits<{changed:[team:any]}>()
async function run(fn:()=>Promise<void>){error.value='';try{await fn()}catch(e:any){error.value=e.message}}
async function load(){team.value=await api('/team');host.value=team.value.addresses[0]||team.value.local_address;if(team.value.person.role==='admin')people.value=(await api('/team/people')).items}
async function add(){const p=await api('/team/people','POST',{name:name.value});invite.value=host.value+'/#session='+p.token;name.value='';await load()}
async function save(){const result=await api('/team','PUT',team.value);message.value=result.message;emit('changed',result)}
onMounted(()=>run(load))
</script>
<template><section class="panel"><h1>团队服务</h1><p v-if="error" class="banner error" role="alert">{{error}}</p><template v-if="team"><p>● 服务运行中 · {{team.serving_mode==='team'?'团队共享':'本机使用'}} · 端口 {{team.actual_port}} · {{team.name}}</p><p>当前人员：{{team.person.name}}（{{team.person.role==='admin'?'管理员':'复核成员'}}）</p><template v-if="team.person.role==='admin'">
<div class="filter-grid"><label>使用方式<select v-model="team.mode"><option value="local">本机使用</option><option value="team">团队共享</option></select></label><label>团队显示名称<input v-model="team.name"></label><label>首选端口（0 自动）<input type="number" min="0" max="65535" v-model.number="team.port"></label></div><button @click="run(save)">保存启动设置</button><p role="status">{{message}}</p>
<h2>邀请复核成员</h2><p v-if="team.serving_mode!=='team'" class="banner warning">先选择“团队共享”并保存，关闭启动窗口后重新打开 ECRA。关闭浏览器页面不会停止服务。</p><template v-else><label>成员访问地址（选择与成员在同一网段的网卡）<select v-model="host"><option v-for="address in team.addresses" :value="address">{{address}}</option></select></label><p v-if="!team.addresses.length" class="banner warning">未找到局域网网卡。请接入团队网络后重新启动。</p><button :disabled="!team.addresses.length" @click="run(async()=>{await copyText(host);message='成员地址已复制；请为每位成员创建个人邀请。'})">复制访问地址</button><div class="actions"><label>成员姓名<input v-model="name" placeholder="例如 张工"></label><button :disabled="!name.trim()||!team.addresses.length" @click="run(add)">创建个人邀请</button></div><p>链接包含该成员的访问凭据，请只发给本人。成员可查看所有已归档工程、确认与导出 Excel。</p><label v-if="invite">新邀请链接<input readonly :value="invite" @focus="($event.target as HTMLInputElement).select()"></label><button v-if="invite" @click="run(async()=>{await copyText(invite);message='邀请链接已复制'})">复制个人邀请</button></template>
<table><thead><tr><th>成员</th><th>访问状态</th><th>操作</th></tr></thead><tbody><tr v-for="p in people" :key="p.id"><td>{{p.name}}</td><td>{{p.active?'有效':'已撤销'}}</td><td><button v-if="p.active" @click="run(async()=>{await api('/team/people/'+p.id,'DELETE');await load()})">撤销访问</button></td></tr></tbody></table>
</template><details><summary>无法访问、迁移与独立副本</summary><p>确认主机启动窗口仍在运行，两台电脑位于可互访网段；逐一尝试上面的网卡地址。连接被拒绝通常表示服务已停止或端口改变；连接超时请检查网络隔离及 Windows 防火墙。只为 ECRA 的实际 TCP 端口在“专用网络”放行入站连接，可请管理员协助，勿关闭整个防火墙。</p><p>迁移：停止服务后复制完整工具及 workspace，使用新路径启动；工程、扫描和确认身份不变，换主机或重新复制工作区后重新发邀请。独立团队副本：复制后使用 ECRA.cmd --new-team 启动一次，建立独立服务身份。结果交换继续使用管理员的完整包／增量包。</p></details></template></section></template>
