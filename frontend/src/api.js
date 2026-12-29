export const model = 'gemini-3.5-flash-lite'

// Vite and Nginx forward relative URLs, including the gateway's response headers.
export async function request(path, method = 'GET', body, key) {
  const headers = { 'Content-Type': 'application/json' }
  if (key) headers['X-API-Key'] = key
  const gateway = path.startsWith('/v1/')
  const res = await fetch(path, {
    method, headers, body: JSON.stringify(body),
    signal: AbortSignal.timeout(gateway ? 210000 : 10000),
  })
  const data = await res.json().catch(() => null)
  const cache = res.headers.get('X-Cache')
  if (!res.ok || data === null) {
    const detail = Array.isArray(data?.detail) ? data.detail[0]?.msg : data?.detail
    const message = typeof detail === 'string' ? detail : 'Cannot reach the gateway. Check the API server.'
    throw Object.assign(new Error(message), {
      status: res.status, retry: Number(res.headers.get('Retry-After') || data?.retry_after_seconds || 0),
      retries: data?.retries_used, cache,
    })
  }
  return gateway ? { ...data, cache, status: res.status } : data
}

export function duration(seconds) {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  const rest = seconds % 60
  return [hours && hours + 'h', minutes && minutes + 'm', rest && rest + 's'].filter(Boolean).join(' ') || '0s'
}

export async function snapshot() {
  const [health, tenants, cache, metrics] = await Promise.all([
    '/health', '/api/tenants', '/api/cache', '/api/metrics?limit=500',
  ].map(path => request(path)))
  if (health.status !== 'ok') throw new Error('Gateway unavailable')
  return { tenants, cache, metrics, logs: metrics.recent_logs }
}

export const format = value => Math.round(value).toLocaleString('en-US')
export const clock = time => new Date(time * 1000).toTimeString().slice(0, 8)
export const sum = (rows, field) => rows.reduce((s, row) => s + row[field], 0)

export function totals(logs) {
  const hits = logs.filter(log => log.cache_hit)
  return {
    total_requests: logs.length,
    cache_hit_ratio_pct: 100 * hits.length / (logs.length || 1),
    avg_latency_ms: sum(logs, 'latency_ms') / (logs.length || 1),
    est_tokens_saved: sum(hits, 'est_tokens'),
    est_api_calls_saved: hits.length,
    error_count: logs.filter(log => log.status_code >= 400).length,
  }
}
