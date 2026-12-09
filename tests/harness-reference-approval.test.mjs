import assert from 'node:assert/strict'
import { mkdtemp, mkdir, rmdir, unlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { installGate, localQuote } from '../integrations/deepseek-harness/approval.mjs'

test('reference edits require both owner opt-in and a single human approval', {skip: process.platform !== 'win32'}, async t => {
  const root = await mkdtemp(path.join(tmpdir(), 'image-approval-'))
  const dir = path.join(root, 'openai-image-mcp-secure')
  await mkdir(dir)
  const policy = path.join(dir, 'policy.json')
  t.after(async () => { await unlink(policy); await rmdir(dir); await rmdir(root) })
  const setPolicy = (allow, limit = '1.00') => writeFile(policy,
    JSON.stringify({allow_unpriced_inputs: allow, per_call_usd: limit}))
  const args = {model: 'gpt-image-2.6-flare', size: '1024x1024', quality: 'low',
    prompt: 'fixture', n: 1, image_paths: ['示例 一.png'], mask_path: 'mask.png'}
  let preExecute, guard, decision
  const prompts = []
  const approval = {request: async request => { prompts.push(request.reason); return decision }}
  installGate({
    tools: {guard: fn => { guard = fn }},
    on: (event, fn) => { assert.equal(event, 'tools/pre-execute'); preExecute = fn },
    get: name => name === 'approval' && approval,
    provide() {},
  }, (args, edit) => localQuote(root, args, edit))
  const exec = {name: 'mcp__openai_images__edit_image', arguments: args, agent: {}, callId: 'one'}
  const run = () => preExecute(exec, () => ({kind: 'allow'}))

  await setPolicy(false)
  assert.equal((await run()).kind, 'deny')
  await setPolicy(true, '0.001')
  assert.equal((await run()).kind, 'deny')
  assert.equal(prompts.length, 0)
  await setPolicy(true)
  for (const response of ['rejected', 'cancelled', 'allowed-once']) {
    decision = response
    assert.equal((await run()).kind, response === 'allowed-once' ? 'allow' : 'deny')
    if (response === 'allowed-once') assert.equal(guard(exec), undefined)
    assert.ok(guard(exec))
  }
  assert.equal(prompts.length, 3)
  assert.match(prompts[0], /参考图 1 张，附蒙版/)
  assert.match(prompts[0], /文字和输出预计 \$0\./)
  assert.match(prompts[0], /图片输入费用未知，本次预留 \$1，实际费用可能更高/)
  exec.arguments = {...args, confirm: true}
  assert.equal((await run()).kind, 'deny')
  assert.equal(prompts.length, 3)
})
