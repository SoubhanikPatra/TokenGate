import { useState } from 'react'
import { Select } from '../ui'

const methods = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']

function parse(value, label) {
  if (!value?.trim()) return null
  try { return JSON.parse(value) }
  catch { throw Error(label + ' must be valid JSON.') }
}

export function proxyBody({ method, url, headers, body, cache }) {
  return { method, url: url.trim(), headers: parse(headers, 'Headers'), body: parse(body, 'Body'), use_cache: !!cache }
}

export function ProxyFields() {
  const [method, select] = useState('GET')
  return <>
    <div className="row target">
      <Select field name="method" label="Method" options={methods.map(m => [m, m])} value={method} change={select}/>
      <label>Target URL<input name="url" required type="url" pattern="https?://.+" placeholder="https://example.com"/></label>
    </div>
    <label>Headers · optional JSON<textarea name="headers" rows="2" autoComplete="off" placeholder='{"Accept": "application/json"}'/></label>
    {!['GET', 'HEAD'].includes(method) &&
      <label>Body · optional JSON<textarea name="body" rows="3" placeholder='{"message": "Hello"}'/></label>}
    {method === 'GET' && <label className="row"><input type="checkbox" name="cache"/>Cache successful GET responses</label>}
    <small>The gateway sends these headers to the target. Keep your tenant key in the key field above.</small>
  </>
}
