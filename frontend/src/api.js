// Vite forwards these relative URLs to the gateway during development.
export async function request(path, method = 'GET', body, key) {
  const headers = { 'Content-Type': 'application/json' }
  if (key) headers['X-API-Key'] = key
  const res = await fetch(path, {
    method, headers, body: JSON.stringify(body),
    signal: AbortSignal.timeout(method === 'GET' ? 6000 : 35000),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail[0].msg : data.detail
    const message = typeof detail === 'string' ? detail : 'Cannot reach the gateway. Check the API server.'
    throw Object.assign(new Error(message), {
      status: res.status, retry: Number(res.headers.get('Retry-After') || data.retry_after_seconds),
      retries: data.retries_used, cache: res.headers.get('X-Cache'),
    })
  }
  return data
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
