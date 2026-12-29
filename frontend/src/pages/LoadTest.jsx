import { useState } from 'react'
import { Play } from 'lucide-react'
import { ActionForm, Status } from '../ui'
import { duration, model } from '../api'

export function LoadTest({ call, refresh }) {
  const [rows, setRows] = useState([])
  const last = rows.at(-1)
  const passed = last?.code === 200 && rows.slice(0, -1).every((r, i) => r.code === (i < 2 ? 200 : 429))

  async function run({ count }) {
    setRows([])
    const tag = Date.now().toString().slice(-7)
    const create = (name, daily_limit) => call('/api/tenants', 'POST', { name: name + tag, daily_limit })
    try {
      const burst = await create('Burst-', 2)
      const control = await create('Control-', 5)
      const queue = [...Array(Number(count)).fill(burst), control]
      for (const [i, { name, api_key }] of queue.entries()) {
        const body = { model, prompt: name + ' test ' + (i + 1), upstream_mode: 'mock_normal' }
        try {
          const res = await call('/v1/generate', 'POST', body, api_key)
          setRows(old => [...old, { name, code: 200, detail: res.latency_ms + ' ms' }])
        } catch (err) {
          if (err.status !== 429 || !err.retry) throw err
          setRows(old => [...old, { name, code: 429, detail: 'Retry in ' + duration(err.retry) }])
        }
      }
    } finally { refresh() }
  }
  return <div className="split">
    <section><ActionForm label={<><Play/>Run isolation test</>} submit={run}>
      <h2>Tenant isolation</h2>
      <p>Send a burst to a new tenant with a 2-request limit, then one request to a second tenant with a 5-request limit. Only the first should reach its 24-hour limit.</p>
      <p>This uses mock responses. Test tenants, logs and cache entries remain in this workspace.</p>
      <label>Burst size<input type="number" name="count" min="3" max="10" defaultValue="5" required/></label>
    </ActionForm></section>
    <section className="stack response" aria-live="polite">
      <h2>Test results</h2>
      {!rows.length && <p>Run a test to compare the two tenants.</p>}
      {rows.map(({name,code,detail}, i) => <div key={i} className="between wrap">{name}<Status code={code}/>{detail}</div>)}
      {last?.name.startsWith('Control-') && <strong>
        {passed ? 'Passed · Control tenant stayed available' : 'Unexpected result · Check request logs'}
      </strong>}
    </section>
  </div>
}
