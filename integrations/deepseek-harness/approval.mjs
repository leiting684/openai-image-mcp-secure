import { execFile } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const here = path.dirname(fileURLToPath(import.meta.url))
const project = path.resolve(here, '../..')
const execute = promisify(execFile)
const paid = new Set(['mcp__openai_images__generate_image', 'mcp__openai_images__edit_image'])
const service = 'round6ImageApproval'
const deny = reason => ({kind:'deny', reason})

export const name = 'image-paid-approval'
export const inject = ['tools']
export async function localQuote(localRoot, args, edit) {
  const {stdout} = await execute(path.join(project, '.venv/Scripts/python.exe'), [
    '-I', '-B', path.join(here, 'quote.py'), args.model, args.size, args.quality,
    String(args.n), String(Buffer.byteLength(args.prompt)), args.background ?? 'auto',
    args.output_format ?? 'png', edit ? String(args.image_paths.length) : '0',
    args.input_fidelity ?? 'auto', args.mask_path ? '1' : '0',
  ], {cwd:project, timeout:5000, windowsHide:true, env:{SystemRoot:process.env.SystemRoot, LOCALAPPDATA:localRoot}})
  return JSON.parse(stdout).total
}

// This function receives a local price reader from the installed module, never from a tool argument.
export function installGate(ctx, price) {
  const receipts = new WeakMap()
  ctx.tools.guard(exec => {
    if (!paid.has(exec.name)) return
    const receipt = receipts.get(exec)
    receipts.delete(exec)
    if (!receipt || exec.signal?.aborted || receipt !== JSON.stringify([exec.name, exec.callId, exec.arguments]))
      return '缺少与本次工具和参数匹配的人工授权。'
  })
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (!paid.has(exec.name)) return next()
    const downstream = await next()
    if (downstream.kind !== 'allow') return downstream.kind === 'ask' ? deny('审批规则冲突。') : downstream
    const a = exec.arguments, edit = exec.name.endsWith('__edit_image')
    if (!a || !['model','prompt','size','quality'].every(k => typeof a[k] === 'string' && a[k].trim())
        || !Number.isSafeInteger(a.n) || a.n < 1 || a.n > 4
        || (edit && (!Array.isArray(a.image_paths) || !a.image_paths.length ||
                     !a.image_paths.every(p => typeof p === 'string' && p.trim())))
        || ['confirm','client','client_label'].some(k => Object.hasOwn(a,k)))
      return deny('缺少必要参数，或包含不允许的授权或身份字段。')
    const signature = JSON.stringify([exec.name, exec.callId, a])
    let amount
    try {amount = await price(a, edit)} catch {return deny('本地报价失败。')}
    if (typeof amount !== 'string' || !/^(?:0|[1-9]\d*)(?:\.\d{1,9})?$/.test(amount) || Number(amount) <= 0)
      return deny('总成本未知，已在派发前拒绝。')
    const approval = ctx.get('approval')
    if (!approval || !exec.agent || exec.signal?.aborted) return deny('人工审批服务不可用。')
    const reason = [edit?'编辑':'生图', a.model, a.size, a.quality, a.n+' 张', '预计 $'+amount].join(' · ')
    const decision = await approval.request({agent:exec.agent, toolName:exec.name, callId:exec.callId,
                                             reason, signal:exec.signal})
    if (decision !== 'allowed-once' || exec.signal?.aborted) return deny('本次人工审批未放行 ('+decision+')。')
    receipts.set(exec, signature)
    return {kind:'allow'}
  }, {prepend:true})
  ctx.provide(service, Object.freeze({version: 1}))
}

export async function apply(ctx, config) {
  const localRoot = config?.localRoot
  try {
    if (typeof localRoot !== 'string' || !path.isAbsolute(localRoot)) throw new Error('Missing localRoot')
    const price = (a, edit) => localQuote(localRoot, a, edit)
    const probe = await price({model:'gpt-image-2.6-flare',size:'1024x1024',quality:'low',n:1,prompt:'x'}, false)
    if (!(Number(probe)>0)) throw new Error('Local quote self-test failed')
    installGate(ctx, price)
    ctx.on('ready', () => {
      if (!ctx.get('approval')) console.error('Image MCP 暂停注册：人工审批服务不可用。')
    })
  } catch (error) {
    const reason='Image MCP 审批钩子启动失败，付费工具保持禁用。'
    console.error(reason)
    throw new Error(reason,{cause:error})
  }
}
