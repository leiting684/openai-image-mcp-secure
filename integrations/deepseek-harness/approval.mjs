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
function quoteCommand(localRoot, args) {
  return execute(path.join(project, '.venv/Scripts/python.exe'), [
    '-I', '-B', path.join(here, 'quote.py'), ...args,
  ], {cwd:project, timeout:5000, windowsHide:true, env:{SystemRoot:process.env.SystemRoot, LOCALAPPDATA:localRoot}})
}
export async function localQuote(localRoot, args, edit) {
  const {stdout} = await quoteCommand(localRoot, [
    args.model, args.size, args.quality,
    String(args.n), String(Buffer.byteLength(args.prompt)), args.background ?? 'auto',
    args.output_format ?? 'png', edit ? String(args.image_paths.length) : '0',
    args.input_fidelity ?? 'auto', args.mask_path ? '1' : '0',
  ])
  const quote = JSON.parse(stdout)
  return quote.total ?? (edit ? quote.reference_input : null)
}

function positiveUsd(value) {
  return typeof value === 'string' && /^(?:0|[1-9]\d*)(?:\.\d{1,9})?$/.test(value) && Number(value) > 0
}

function describeQuote(quote, args, edit) {
  if (positiveUsd(quote)) return '预计 $' + quote
  if (!edit || !positiveUsd(quote?.text_and_output_usd) || !positiveUsd(quote?.reservation_usd)) return null
  return [
    '参考图 ' + args.image_paths.length + ' 张' + (args.mask_path ? '，附蒙版' : ''),
    '文字和输出预计 $' + quote.text_and_output_usd,
    '图片输入费用未知，本次预留 $' + quote.reservation_usd + '，实际费用可能更高',
  ].join(' · ')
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
    let quoteDescription
    try {quoteDescription = describeQuote(await price(a, edit), a, edit)} catch {return deny('本地报价失败。')}
    if (!quoteDescription) return deny('本次请求缺少策略允许的报价，已在派发前拒绝。')
    const approval = ctx.get('approval')
    if (!approval || !exec.agent || exec.signal?.aborted) return deny('人工审批服务不可用。')
    const reason = [edit?'编辑':'生图', a.model, a.size, a.quality, a.n+' 张', quoteDescription].join(' · ')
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
    await quoteCommand(localRoot, ['--self-test'])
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
