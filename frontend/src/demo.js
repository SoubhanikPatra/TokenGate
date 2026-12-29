// An in-memory workspace. Nothing here reads from or writes to FastAPI.
import { model, totals } from './api'

const now = () => Date.now() / 1000
const date = seconds => new Date(seconds * 1000).toISOString()
const sampleHash = () => Array.from(crypto.getRandomValues(new Uint8Array(32)), x => x.toString(16).padStart(2,'0')).join('')
const names = ['Atlas AI', 'Nova Labs', 'Orbit Studio', 'Vertex', 'Pulse API', 'Helix']
let tenants = names.map((name, i) => ({
  id: i + 1, name, daily_limit: [6000, 4000, 3600, 3000, 2500, 2400][i], is_active: true,
  api_key: 'demo-' + name.split(' ')[0].toLowerCase(), created_at: date(now() - 86400 * (8 + i)),
}))
export const demoKey = tenants[0].api_key
let cache = Array.from({ length: 32 }, (_, i) => ({
  model, created_at: date(now() - 7200 * (i + 1)),
  prompt_hash: sampleHash(), hit_count: (32 - i) * 7,
}))

// Two days of sample traffic for the charts and previous-period comparisons.
const traffic = [104,136,115,184,166,201,128,150,237,205,272,188,148,176,138,204,
  252,233,326,290,368,245,201,249,172,149,213,190,266,240,320,388,307,405,352,
  250,209,270,193,244,312,287,360,408,328,276,346,382]
let logs = [], nextId = 0
function seedTraffic() {
  const start = now()
  for (let i = 0; i < 96; i++) {
    const count = Math.round(traffic[i % 48] * (i < 48 ? 0.87 : 1))
    const hitRate = (i < 48 ? .49 : .58) + .1 * Math.sin(i * .51) + .06 * Math.cos(i * .86)
    const delay = i < 48 ? 470 : 356 + Math.sin(i * .67) * 85
    for (let n = 1; n <= count; n++) {
      const id = ++nextId
      const recent = i === 95 && n > count - 5 ? count - n : -1
      const tenant = tenants[recent] ?? tenants[Math.floor(Math.random() ** 1.5 * tenants.length)]
      const failed = recent === 2 || id % 67 === 0
      const hit = recent < 0 ? !failed && Math.random() < hitRate : recent === 0 || recent === 3
      logs.push({ id, tenant_id: tenant.id, tenant_name: tenant.name, cache_hit: hit,
        created_at: start - (96 - i - n / count) * 1800, prompt_hash: cache[id % cache.length].prompt_hash,
        status_code: failed ? 429 : 200, error_message: failed ? 'Request limit reached.' : null,
        latency_ms: [8,312,4,12,256][recent] ?? (hit ? 2 + Math.random() * 16 : 160 + Math.random() * delay),
        est_tokens: [248,156,0,192,325][recent] ?? (failed ? 0 : 35 + (id * 37) % 200),
        upstream_mode: id % 5 ? 'live_gemini' : 'mock_normal' })
    }
  }
  logs.reverse()
}

const usage = id => logs.filter(row => row.tenant_id === id && row.created_at >= now() - 86400)
export function sample() {
  if (!nextId) seedTraffic()
  const rows = tenants.map(({ api_key, ...t }) => {
    const stats = totals(logs.filter(log => log.tenant_id === t.id))
    return { ...t, ...stats, masked_api_key: 'demo-••••' + api_key.slice(-2),
      cache_hits: stats.est_api_calls_saved, daily_used_86400s: usage(t.id).length }
  })
  return { tenants: rows, logs, cache, metrics: totals(logs) }
}

function fail(message, status, retry, cache, retries) {
  throw Object.assign(new Error(message), { status, retry, cache, retries })
}

export async function simulate(path, method, body, key) {
  const id = path.split('/')[3]
  if (path === '/v1/generate') return generate(body, tenants.find(t => t.api_key === key))
  if (path.startsWith('/api/cache')) {
    cache = id ? cache.filter(row => row.prompt_hash !== id) : []
  } else if (method === 'POST') {
    if (tenants.some(t => t.name === body.name)) fail('Tenant name already in use.', 400)
    const tenant = { is_active: true, ...body, id: ++nextId, api_key: 'demo-' + nextId, created_at: date(now()) }
    tenants.push(tenant)
    return tenant
  } else if (method === 'PATCH') {
    return Object.assign(tenants.find(t => t.id === Number(id)), body)
  } else if (method === 'DELETE') {
    tenants = tenants.filter(t => t.id !== Number(id))
    cache = cache.filter(row => row.tenant_id !== Number(id))
    logs = logs.filter(row => row.tenant_id !== Number(id))
  }
}

async function generate({ model, prompt, upstream_mode, bypass_cache }, tenant) {
  if (!tenant) fail('Use a demo key or switch to the API workspace.', 401)
  if (!tenant.is_active) fail('Tenant is disabled.', 403)
  const entry = cache.find(row => row.tenant_id === tenant.id && row.model === model && row.prompt === prompt)
  const hit = !!entry && !bypass_cache
  const recent = usage(tenant.id)
  const limited = recent.length >= tenant.daily_limit
  const status = limited ? 429 : hit ? 200 : ({ mock_429: 429, mock_500: 500 }[upstream_mode] || 200)
  const response_text = entry?.response_text ?? 'Simulated response to “' + prompt + '”'
  const latency_ms = hit || limited ? 5 : 285
  await new Promise(resolve => setTimeout(resolve, latency_ms))
  const prompt_hash = entry?.prompt_hash || sampleHash()
  const error_message = limited ? 'Tenant rate limit reached.' : 'Simulated upstream error.'
  const result = { model, cache_hit: hit && !limited, prompt_hash, latency_ms, upstream_mode,
    est_tokens: status === 200 ? Math.ceil(response_text.length / 4) : 0, retries_used: 0 }
  logs.unshift({ ...result, id: ++nextId, tenant_id: tenant.id, tenant_name: tenant.name,
    status_code: status, error_message: status !== 200 && error_message, created_at: now() })
  if (limited) fail(error_message, 429, Math.max(1, Math.ceil(86400 + recent.at(-1).created_at - now())), 'BYPASS')
  if (status !== 200) fail(error_message, status, 0, 'MISS', 2)
  if (hit) entry.hit_count++
  else if (!entry) cache.unshift({ tenant_id: tenant.id, model, prompt_hash, prompt, response_text, created_at: date(now()), hit_count: 0 })
  return { ...result, response_text, status, cache: hit ? 'HIT' : 'MISS' }
}
