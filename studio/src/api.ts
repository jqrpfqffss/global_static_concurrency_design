import {ref} from 'vue'
export const connectionState=ref('正在连接')
const fragment = new URLSearchParams(location.hash.slice(1))
if (fragment.get('session')) {
  sessionStorage.setItem('ecra-session', fragment.get('session')!)
  history.replaceState(null, '', location.pathname + location.search)
}
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string, readonly detail?: any) { super(message) }
}
export async function api(path: string, method = 'GET', data?: unknown): Promise<any> {
  let response:Response
  const controller=new AbortController()
  // A confirmation timeout keeps its exact operation for reconciliation. Long
  // administrative operations retain their existing completion behavior.
  const timeout=method==='POST'&&path.endsWith('/human')?setTimeout(()=>controller.abort(),30000):undefined
  try { response = await fetch('/api' + path, {
    method, signal:controller.signal, headers: { 'X-ECRA-Session': sessionStorage.getItem('ecra-session') || '', 'Content-Type': 'application/json' },
    body: data === undefined ? undefined : JSON.stringify(data)
  }) } catch(e) { connectionState.value='连接中断，未提交草稿已保留';throw e } finally {clearTimeout(timeout)}
  connectionState.value=response.status===401?'个人访问已失效':'已连接'
  const result = await response.json()
  if (!response.ok) throw new ApiError(result.error || `请求失败 (${response.status})`, response.status, result.code, result)
  return result
}
type UploadOptions = {
  signal?: AbortSignal
  id?: string
  onProgress?: (completed: number, total: number) => void
  onUploaded?: () => void
}
export function upload(path: string, file: File, options: UploadOptions = {}): Promise<any> {
  // Send the File directly: multi-GB archives must never be copied into an
  // ArrayBuffer or Blob just to display upload progress.
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest()
    const abort = () => request.abort()
    const cleanup = () => options.signal?.removeEventListener('abort', abort)
    request.open('POST', '/api' + path)
    request.setRequestHeader('X-ECRA-Session', sessionStorage.getItem('ecra-session') || '')
    request.setRequestHeader('X-Filename', encodeURIComponent(file.name))
    if (options.id) request.setRequestHeader('X-Upload-Id', options.id)
    request.upload.onprogress = event => options.onProgress?.(event.loaded, event.lengthComputable ? event.total : file.size)
    request.upload.onload = () => options.onUploaded?.()
    request.onload = () => {
      cleanup()
      try {
        const result = JSON.parse(request.responseText)
        if (request.status < 200 || request.status >= 300) reject(new ApiError(result.error || `导入未完成 (${request.status})`, request.status))
        else resolve(result)
      } catch { reject(new Error('导入服务返回了无法读取的响应，请重新查询导入记录。')) }
    }
    request.onerror = () => { cleanup(); reject(new Error('连接中断，请重新查询导入记录。')) }
    request.onabort = () => { cleanup(); reject(new DOMException('已取消上传', 'AbortError')) }
    if (options.signal?.aborted) { reject(new DOMException('已取消上传', 'AbortError')); return }
    options.signal?.addEventListener('abort', abort, { once: true })
    request.send(file)
  })
}
async function downloadUrl(path: string) {
  if (!/^\/api\/download\/[a-f0-9]{32}\.(?:ecra-(?:report|review-delta)|xlsx)$/.test(path)) throw new Error('导出文件地址无效，请重新导出')
  const grant = await api(path.slice(4) + '/ticket', 'POST')
  const url = new URL(grant.download, location.origin)
  if (url.origin !== location.origin || !/^\/export-download\/[A-Za-z0-9_-]{43}$/.test(url.pathname) || url.search || url.hash) throw new Error('下载地址不属于本机会话')
  return url.href
}
export async function download(path: string, filename: string) {
  const anchor = document.createElement('a'); anchor.href = await downloadUrl(path); anchor.download = filename
  document.body.append(anchor); anchor.click(); anchor.remove()
}
type SavePicker = (options: { suggestedName: string }) => Promise<{ createWritable(): Promise<WritableStream<Uint8Array>> }>
const picker = (window as Window & { showSaveFilePicker?: SavePicker }).showSaveFilePicker
export const canSaveAs = typeof picker === 'function'
export async function saveExportAs(path: string, filename: string) {
  if (!picker) return download(path, filename)
  const handle = await picker.call(window, { suggestedName: filename })
  const response = await fetch(await downloadUrl(path))
  if (!response.ok || !response.body) throw new Error('读取已生成的结果包失败，请重新下载')
  // pipeTo aborts the temporary writable on a read/write failure. The picker
  // commits the destination only after the complete response closes the stream.
  await response.body.pipeTo(await handle.createWritable())
}
const labels: Record<string, string> = {
  CONFIRMED:'确认并发风险',LIKELY:'疑似并发风险',SAFE:'安全（当前证据）',NOT_REQUIRED:'无需人工确认',INVENTORY:'盘点对象（无人工待办）',RISK:'风险 / 疑似',REVIEWED_SAFE:'OpenCode确认条件下安全',FALSE_POSITIVE:'OpenCode确认静态误报',
  SUSPECT: '静态疑似', UNKNOWN: '无法判断', SAFE_PROVEN: '本构建已证明安全', SHARED_NO_REVIEW: '共享但无需复核',
  CONTAINER: '容器汇总', NON_STORAGE: '非存储对象', OUT_OF_BUILD: '未进入本构建',
  PENDING: '待确认', CONFIRMED_RISK: '人工确认有风险', CONFIRMED_SAFE: '人工确认无风险',
  NEED_MORE_EVIDENCE: '暂无法确认', RECHECK_REQUIRED: '需重新确认', CONFLICT: '离线确认冲突',
  TODO: '待修复', FIXING: '修复中', TO_VERIFY: '待验证', CLOSED: '已关闭', ACCEPTED_RISK: '接受风险',
  UNVERIFIED: '来源尚未验证', LEGACY_READ_ONLY: '旧格式只读', STATIC_VALIDATED: '发布者记录：静态已校验',
  DONE: '复核完成（结论独立）', TECH_FAILED:'复核技术失败', NEED_MORE_CONTEXT:'复核缺少条件', NOT_QUEUED:'未列入复核', COMPLETE:'覆盖记录完整', INCOMPLETE:'部分覆盖（INCOMPLETE）',
  READ: '读取', WRITE: '写入', RMW: '读改写', ADDRESS_TAKEN: '取地址', PARSED: '解析成功', PARTIAL: '部分覆盖', FAILED: '失败',
  MODELED_SCOPE_COMPLETE: '已完成建模范围分析'
}
export function label(value: string) { return labels[value] || `未识别状态：${value}` }
const fields: Record<string, string> = {
  uncertainties:'待核实条件', configured_preemption:'配置中的抢占关系', configured_concurrency:'配置中的并发关系',
  qualified_name: '变量全名', symbol_id: '规范存储身份', static_classification: '静态分类', definition_file: '定义文件',
  definition_line: '定义行', readers: '读取上下文', writers: '写入上下文', read_accesses: '全部读取访问',
  write_accesses: '全部写入访问', accesses: '全部访问', function_id: '函数身份', caller: '调用者', callee: '被调用者',
  access_kind: '访问方式', file: '源文件', line: '行号', access_id: '访问身份', expression: '表达式',
  context: '执行上下文', contexts: '全部执行上下文', reason: '判定依据', summary: '摘要', unknowns: '未知事实',
  protections: '保护窗口', protection: '保护依据', initialization: '初始化依据', analysis_coverage: '覆盖状态',
  findings: '静态发现', variables: '完整对象清单', calls: '完整调用边', functions: '完整函数',
  translation_units: '编译单元', coverage: '覆盖与诊断', context_call_graph: '上下文完整调用图',
  pointer_solution: '指针不动点解', blocking_evidence: '阻断证明的证据', conflict_pairs: '潜在冲突关系',
  variable_evidence_slice: '变量完整相关证据', nvic: 'NVIC配置与证据', source: '源码/来源'
  , declarations: '全部声明位置', definitions: '全部定义位置', definition_extent: '定义源码范围',
  concurrency_hints: '并发线索', shared_no_review_rejections: '未通过共享筛除的理由', unknown_reason_codes: '未知原因代码',
  coverage_reasons: '覆盖状态的依据', screening_blockers: '安全筛除的阻断条件', annotations: '证据注解',
  protection_details: '完整保护窗口', concurrency_relations: '执行域的并发关系', multi_field_coherence: '多字段一致性',
  unknown_reason: '无法判断的具体原因', required_context: '需要补齐的条件', call_graph_slice: '完整相关调用子图',
  build_closure:'真实构建闭包',excluded_sources:'分析范围排除的源文件',excluded_from_build:'未进入当前构建的源文件',
  unlisted_sources:'未列入清单的源文件',unlisted_headers:'未列入清单的头文件',excluded_headers_from_build:'未进入构建的头文件',
  assembly_sources:'汇编源文件',cmake_steps:'CMake实际步骤',cmake_cache:'CMake构建缓存',compilers:'编译器来源',
  external_tools:'外部工具来源',consumed_inputs:'实际消费的输入',file_coverage:'文件覆盖记录',unknown_reason_distribution:'原始未知原因分布',
  source_file:'编译单元源文件',directory:'编译工作目录',original_arguments:'原始真实编译命令',arguments:'实际解析参数',
  removed_arguments:'解析适配移除的参数',response_files:'编译响应文件',inferred_target:'推导的编译目标',missing_defines:'缺失的宏定义',
  tu_id:'编译单元身份',system_include_dirs:'系统头文件路径',audit_role:'编译单元用途',parse_status:'原始解析状态',
  diagnostics:'原始解析诊断',diagnostic:'原始诊断',includes:'实际包含的头文件',semantic_macros_digest:'语义宏摘要',
  dynamic_predefined_inputs:'动态预定义宏输入',relevance_proofs:'全部对象关联证明',symbol_ids:'归档关联对象身份',
  impact_class:'影响归属',impact_evidence:'实际影响路径与证据',exclusion_proof:'排除关联的证明',
  object_change:'对象存在性与构建变化',risk_transition:'静态风险变化',impact_coverage_evidence:'双侧影响覆盖证据',
  matrix_case:'九格转换案例',closure:'旧风险关闭证明',correspondences:'旧冲突与当前证明对应',
  related_gaps:'相关缺口',excluded_gaps:'已证明无关的缺口',unaccounted_gaps:'尚未排除关联的缺口',
  comparison_status:'可比性状态',base_classification:'基准静态分类',head_classification:'当前静态分类',
  base:'基准侧',head:'当前侧',evidence_changes:'具体证据变化',reason_labels:'影响原因',regional_gaps:'区域性未识别缺口'
}
export function field(value: string) { return fields[value] || '技术字段：'+value }
