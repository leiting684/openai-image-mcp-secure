// Harness web client bundle ABI. React comes from the host's module loader.
window.__ModuleLoader__.load({
  id: 'openai-image-mcp-owner-settings',
  factory(require) {
    const { createElement: h, useEffect, useRef, useState } = require('react')
    const url = 'api/openai-image-mcp/owner-settings'
    const fields = [
      ['per_call_usd', '单次费用（美元）'], ['daily_usd', '每日费用（美元）'],
      ['monthly_usd', '每月费用（美元）'], ['daily_calls', '每日调用次数'], ['max_images', '单次图片张数'],
    ]
    const groupStyle = { display: 'grid', gap: '0.65rem', margin: 0, padding: '0.8rem 1rem', minWidth: 0 }
    const labelStyle = { display: 'grid', gap: '0.3rem' }
    const controlStyle = { font: 'inherit', width: '100%', boxSizing: 'border-box', padding: '0.35rem' }

    async function request(options) {
      const response = await fetch(url, { ...options, cache: 'no-store' })
      const result = await response.json().catch(() => null)
      if (!response.ok || !result) throw new Error(result?.error || '设置服务暂时不可用，请重新读取。')
      return result
    }

    function limitsGroup(scope, data) {
      const shared = scope === 'shared'
      return h('fieldset', { style: groupStyle },
        h('legend', null, shared ? '所有客户端共享上限' : 'DeepSeek Harness 上限'),
        ...fields.map(([key, label]) => {
          const name = scope + '.' + key
          const integer = !key.endsWith('_usd')
          return h('label', { key, style: labelStyle }, label,
            h('input', {
              name, type: 'text', inputMode: integer ? 'numeric' : 'decimal', style: controlStyle,
              required: shared, defaultValue: data[scope][key] ?? '',
              pattern: integer ? '[0-9]+' : '[0-9]+([.][0-9]{1,9})?',
              title: integer ? '填写非负整数' : '填写非负美元金额，最多 9 位小数',
              placeholder: shared ? undefined : '继承 ' + data.shared[key],
            }))
        }))
    }

    function proposal(form, revision) {
      const input = new FormData(form)
      function limits(scope) {
        return Object.fromEntries(fields.map(([key]) => {
          const value = input.get(scope + '.' + key)
          return [key, value === '' ? null : key.endsWith('_usd') ? value : Number(value)]
        }))
      }
      return {
        revision, shared: limits('shared'), client: limits('client'),
        paths: {
          allow_all_local_references: input.has('allReferences'),
          read_dirs: input.get('readDirs').split(/\r?\n/).map(line => line.trim()).filter(Boolean),
          output_dir: input.get('outputDir').trim(),
        },
      }
    }

    function Page() {
      const [data, setData] = useState(null)
      const [version, setVersion] = useState(0)
      const [busy, setBusy] = useState(true)
      const [dirty, setDirty] = useState(false)
      const [status, setStatus] = useState('正在读取设置…')
      const pending = useRef(null)

      async function read(message = '') {
        pending.current?.abort()
        const task = new AbortController()
        pending.current = task
        setBusy(true)
        try {
          const snapshot = await request({ signal: task.signal })
          if (task.signal.aborted) return
          setData(snapshot)
          setVersion(n => n + 1)
          setDirty(false)
          setStatus(message)
        } catch (error) {
          if (!task.signal.aborted) setStatus(error.message)
        } finally {
          if (!task.signal.aborted) setBusy(false)
        }
      }

      useEffect(() => {
        void read()
        return () => pending.current?.abort()
      }, [])

      async function openReservations() {
        if (busy) return
        setBusy(true)
        try {
          const result = await request({
            method: 'POST', headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ open_reservations: true }),
          })
          setStatus(result.opened ? '请在本机预占管理窗口核对账单。' : '无法启动预占管理。')
        } catch (error) {
          setStatus(error.message)
        } finally {
          setBusy(false)
        }
      }

      async function save(event) {
        event.preventDefault()
        if (busy || !data || !dirty) return
        const draft = proposal(event.currentTarget, data.revision)
        const task = new AbortController()
        pending.current = task
        setBusy(true)
        setStatus('请在本机确认窗口核对改动。')
        try {
          const result = await request({
            method: 'POST', headers: { 'content-type': 'application/json' },
            body: JSON.stringify(draft), signal: task.signal,
          })
          if (task.signal.aborted) return
          if (result.saved) {
            await read('设置已保存。')
          } else {
            setStatus('未保存改动。')
          }
        } catch (error) {
          if (!task.signal.aborted) setStatus(error.message)
        } finally {
          if (!task.signal.aborted) setBusy(false)
        }
      }

      return h('form', { onSubmit: save, onChange: () => setDirty(true), style: { display: 'grid', gap: '0.8rem' } },
        data && h('fieldset', { key: version, disabled: busy, style: { ...groupStyle, padding: 0, border: 0 } },
          h('p', { style: { margin: 0 } }, 'Harness 专属上限留空时继承共享值。两项都填写时，实际按较低上限执行。'),
          h('div', { style: { display: 'grid', gap: '0.6rem', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 13rem), 1fr))' } },
            limitsGroup('shared', data), limitsGroup('client', data)),
          h('fieldset', { style: groupStyle }, h('legend', null, '共享图片路径'),
            h('label', null, h('input', { name: 'allReferences', type: 'checkbox', defaultChecked: data.paths.allow_all_local_references }),
              ' 允许从所有本地磁盘读取参考图'),
            h('label', { style: labelStyle }, '额外可读目录（每行一个绝对路径）',
              h('textarea', { name: 'readDirs', rows: 3, spellCheck: false, style: controlStyle,
                defaultValue: data.paths.read_dirs.join('\n') })),
            h('label', { style: labelStyle }, '图片输出目录（留空使用默认设置）',
              h('input', { name: 'outputDir', type: 'text', spellCheck: false, style: controlStyle,
                defaultValue: data.paths.output_dir })))),
        h('div', { style: { display: 'flex', gap: '0.6rem', flexWrap: 'wrap' } },
          data && h('button', { type: 'submit', disabled: busy || !dirty }, '核对并保存'),
          h('button', { type: 'button', disabled: busy, onClick: openReservations }, '预占管理'),
          h('button', { type: 'button', disabled: busy, onClick: () => read() }, dirty ? '放弃编辑并重新读取' : '重新读取')),
        h('div', { role: 'status', 'aria-live': 'polite' }, status))
    }

    function Card({ view }) {
      return view === 'summary' ? '管理共享图片预算、Harness 专属限额和本机图片目录。' : h(Page)
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('plugins.item', () => ctx.slots.register({
          name: 'plugins.item', id: 'openai-image-mcp-settings', order: 50, label: 'OpenAI 图片设置',
        }, Card))
      },
    }
  },
})
