import { execFile } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const project = fileURLToPath(new URL('../../../', import.meta.url))
const python = path.join(project, '.venv', 'Scripts', 'python.exe')
const limit = 1024 * 1024
const route = '/api/openai-image-mcp/owner-settings'

function ownerSettings(localRoot, action, input, signal) {
  return new Promise((resolve, reject) => {
    // Both actions and all launch parameters originate in this module.
    const child = execFile(python, [
      '-I', '-B', '-m', 'openai_image_mcp.owner_settings', '--client', 'dsh', '--action', action,
    ], {
      cwd: project, windowsHide: true, maxBuffer: limit, timeout: action === 'read' ? 15000 : 300000,
      signal, encoding: 'utf8',
      env: {
        ...Object.fromEntries(['SystemRoot', 'USERPROFILE', 'TEMP', 'TMP']
          .filter(key => process.env[key]).map(key => [key, process.env[key]])),
        LOCALAPPDATA: localRoot,
      },
    }, (error, stdout, stderr) => {
      if (error) {
        reject(new Error(stderr.trim().slice(0, 600) || '设置程序未能完成操作，请检查本机 Python 环境后重试。'))
        return
      }
      try { resolve(JSON.parse(stdout)) }
      catch { reject(new Error('设置程序返回了无效数据。')) }
    })
    child.stdin.on('error', reject)
    child.stdin.end(input)
  })
}

const response = (body, status = 200) => Response.json(body, {
  status, headers: { 'cache-control': 'no-store' },
})

export function apply(ctx, config) {
  const localRoot = config?.localRoot
  if (typeof localRoot !== 'string' || !path.isAbsolute(localRoot)) {
    throw new Error('请在 Harness profile 中填写与图片 MCP 相同的绝对 localRoot。')
  }
  // The global overlay also serves CLI-only profiles that have no connection service.
  ctx.inject(['connection'], scope => mount(scope, localRoot))
}

function mount(ctx, localRoot) {
  let reviewing = false
  // Exact Connection routes receive only owner peers via HTTP or desktop IPC.
  ctx.connection.fetch.register({
    path: route, methods: ['GET', 'POST'], requestBody: 'buffered',
    async fetch(request) {
      try {
        if (request.method === 'GET') return response(await ownerSettings(localRoot, 'read', undefined, request.signal))
        if (request.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') {
          return response({ error: '需要 JSON 格式的设置。' }, 415)
        }
        const input = Buffer.from(await request.arrayBuffer())
        if (input.length > limit) return response({ error: '设置内容过大。' }, 413)
        if (reviewing) return response({ error: '已有设置正在等待本机确认。' }, 409)
        reviewing = true
        try { return response(await ownerSettings(localRoot, 'review', input, request.signal)) }
        finally { reviewing = false }
      } catch (error) {
        return response({ error: error.message }, 400)
      }
    },
  })
}
