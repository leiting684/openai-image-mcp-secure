// Offline smoke test against an installed Harness. All policy files live in a temp directory.
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, readFile, rm, rmdir, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import * as plugin from './host.mjs'

if (!process.argv[2]) throw new Error('Pass the installed @deepseek-ai/dsh/package.json path.')
const fromHarness = createRequire(path.resolve(process.argv[2]))
const load = async name => import(pathToFileURL(fromHarness.resolve('@deepseek-ai/' + name)))
const { Context } = await load('cordis')
const { HostConnectionService } = await load('dsh-client-connection')
const { ClientModuleRegistry } = await load('dsh-client-modules')
const localRoot = await mkdtemp(path.join(os.tmpdir(), 'image-settings-'))
const root = new Context()
const id = 'openai-image-mcp-owner-settings'
const hostUrl = new URL('./host.mjs', import.meta.url).href
const policy = path.join(localRoot, 'openai-image-mcp-secure', 'policy.json')
const original = '{"daily_usd":"2","client_limits":{"dsh":{"max_images":0}}}'
try {
  await mkdir(path.dirname(policy))
  await writeFile(policy, original)
  // Exercise the real registry's file URL package discovery with one active loader row.
  root.provide('loader', { entries: () => [{
    options: { name: hostUrl }, parent: { tree: { ctx: { baseUrl: import.meta.url } } }, fiber: {}, disabled: false,
  }] })
  await root.plugin(ClientModuleRegistry)
  assert(root.clientModules.graph().entries.some(row => row.id === id))
  assert(root.clientModules.clientPath(id).endsWith('client.js'))

  // In-process owner and guest peers use the same exact-route gate as the desktop carrier.
  await root.plugin(ctx => { new HostConnectionService(ctx, [], {}) })
  await root.plugin(plugin, { localRoot })
  const handler = root.connection.createSharedFetchHandler('/api')
  const endpoint = 'http://localhost/api/openai-image-mcp/owner-settings'
  const peer = root.connection.createPeer({ principal: { kind: 'owner' } })
  const guest = root.connection.createPeer({ principal: { kind: 'guest' } })
  const read = () => handler.fetch(new Request(endpoint), peer)
  const post = (value, type = 'application/json') => handler.fetch(new Request(endpoint, {
    method: 'POST', headers: { 'content-type': type }, body: JSON.stringify(value),
  }), peer)
  assert.equal((await handler.fetch(new Request(endpoint), guest)).status, 403)
  const initial = await read()
  assert.equal(initial.status, 200, await initial.clone().text())
  const snapshot = await initial.json()
  assert.equal(snapshot.shared.daily_usd, '2')
  assert.equal(snapshot.client.max_images, 0)
  assert.equal(snapshot.client.daily_usd, null)
  assert.equal((await post(snapshot, 'text/plain')).status, 415)
  assert.equal((await post({ ...snapshot, revision: 'stale' })).status, 400)
  assert.equal((await post({ ...snapshot, command: 'ignored' })).status, 400)
  assert.equal((await post({ open_reservations: true, usd: '0' })).status, 400)
  const unchanged = await post(snapshot)
  assert.equal(unchanged.status, 200, await unchanged.clone().text())
  assert.deepEqual(await unchanged.json(), { saved: false })
  assert.equal(await readFile(policy, 'utf8'), original)
  console.log('PASS: Harness module discovery, owner read, guest rejection, stale and invalid proposals, no-op review, unchanged fixture.')
} finally {
  await root.fiber.dispose()
  await rm(policy, { force: true })
  await rmdir(path.dirname(policy))
  await rmdir(localRoot)
}
