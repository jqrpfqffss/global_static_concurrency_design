// Scope is configured before App and its children are imported/mounted.
let scope = 'unidentified'
export function configureStorage(value:string) { scope=location.origin+':'+value }
function wrap(storage:Storage) {
  return {
    getItem(key:string) { return storage.getItem(scope+':'+key) },
    setItem(key:string,value:string) { storage.setItem(scope+':'+key,value) },
    removeItem(key:string) { storage.removeItem(scope+':'+key) }
  }
}
export const personalLocal=wrap(localStorage), personalSession=wrap(sessionStorage)
export function operationId() {
  const bytes=new Uint8Array(16);crypto.getRandomValues(bytes)
  return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('')
}
export async function copyText(value:string) {
  if(navigator.clipboard?.writeText){try{await navigator.clipboard.writeText(value);return}catch{}}
  const input=document.createElement('textarea');input.value=value;document.body.append(input);input.select()
  const copied=document.execCommand('copy');input.remove()
  if(!copied)throw Error('浏览器不允许自动复制，请选中链接后按 Ctrl+C。')
}
