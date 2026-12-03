import {createApp} from 'vue'
import {api} from './api'
import {configureStorage} from './personalStorage'
import './style.css'
import './workbench.css'
async function start(){
 try {
  const boot=await api('/bootstrap');configureStorage(boot.cache_scope)
  const {default:App}=await import('./App.vue');createApp(App).mount('#app')
 } catch(e:any) {
  const root=document.querySelector('#app')!;root.textContent=''
  const box=document.createElement('section');box.className='panel';root.append(box)
  const title=document.createElement('h1');title.textContent='进入 ECRA 团队';box.append(title)
  const note=document.createElement('p');note.textContent=e.message+'。请粘贴管理员提供的个人邀请链接或访问码；主机管理员可重新打开启动器。';box.append(note)
  const input=document.createElement('input');input.setAttribute('aria-label','个人邀请链接或访问码');input.autocomplete='off';box.append(input)
  const button=document.createElement('button');button.textContent='进入团队';box.append(button)
  button.onclick=()=>{try{const value=input.value.trim();const token=value.includes('#')?new URLSearchParams(value.split('#')[1]).get('session'):value;if(!token)throw Error('邀请链接无效');sessionStorage.setItem('ecra-session',token);location.reload()}catch(err:any){note.textContent=err.message}}
 }
}
window.addEventListener('hashchange',()=>{const token=new URLSearchParams(location.hash.slice(1)).get('session');if(token){sessionStorage.setItem('ecra-session',token);history.replaceState(null,'',location.pathname);location.reload()}})
void start()
