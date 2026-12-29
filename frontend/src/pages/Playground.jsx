import { useEffect, useState } from 'react'
import { ArrowRight, Braces, Send } from 'lucide-react'
import { CopyButton, Select, Status } from '../ui'
import { demoKey } from '../demo'
import { duration, model } from '../api'
import { ProxyFields, proxyBody } from './ProxyFields'

const mocks = [['mock_normal','Mock · Normal response'], ['mock_429','Mock · 429 rate limit'], ['mock_500','Mock · 500 server error']]
const upstreams = [...mocks, ['live_gemini','Live · Gemini'], ['proxy','HTTP proxy']]

export function Playground({ apiKey, setKey, demo, call, refresh, tenants, keys }) {
  const [mode, select] = useState('mock_normal')
  const [output, show] = useState(null)
  const [busy, setBusy] = useState(false)
  const [wait, countdown] = useState(0)
  const proxy = mode === 'proxy'
  const known = tenants.filter(t => keys[t.id])
  const selected = known.find(t => keys[t.id] === apiKey)
  const options = known.map(t => [t.id, t.name + (t.is_active ? '' : ' (disabled)')])
  const changeKey = key => { setKey(key); countdown(0); show(null) }
  useEffect(() => {
    if (!wait) return
    const timer = setTimeout(() => countdown(Math.max(0, Math.ceil((output.retryAt - Date.now()) / 1000))), 1000)
    return () => clearTimeout(timer)
  }, [wait, output])

  async function send(event) {
    event.preventDefault()
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true)
    show(null)
    try {
      const body = proxy ? proxyBody(fields) : {
        prompt: fields.prompt.trim(), model: fields.model.trim(), upstream_mode: mode, bypass_cache: !!fields.bypass,
      }
      const result = await call(proxy ? '/v1/proxy' : '/v1/generate', 'POST', body, apiKey.trim())
      show({ ...result, text: result.response_body ?? result.response_text })
    } catch (err) {
      const retry = err.retry || 0
      show({ status: err.status, error: retry ? 'Tenant reached its rolling 24-hour limit.' : err.message,
        cache: err.cache, retries_used: err.retries, retryAt: Date.now() + retry * 1000 })
      countdown(retry)
    } finally { setBusy(false); refresh() }
  }

  const label = output?.error || output?.status_code >= 400 ? 'Retry request' : 'Send request'
  return <div className="split">
    <section><form className="stack" onSubmit={send}>
      <div className="between"><h2>Request</h2><a className="more" href="#tenants">Manage tenants <ArrowRight/></a></div>
      {!!known.length && <Select field label="Tenant" value={selected?.id || ''} disabled={busy}
        options={[...options, ['', 'Enter another API key']]} change={id => changeKey(keys[id] || '')}/>}
      {!selected && <label>Tenant API key<input type="password" required autoComplete="off" placeholder={demo ? demoKey : 'tg_…'}
        value={apiKey} disabled={busy} onChange={e => changeKey(e.target.value)}/></label>}
      {demo && <small>Sample requests stay in this tab. Switch to API workspace for Gemini or HTTP proxy.</small>}
      <Select field label="Upstream" options={demo ? mocks : upstreams} value={mode} disabled={busy || wait > 0}
        change={value => { select(value); show(null) }}/>
      {proxy ? <ProxyFields/> : <>
        {mode === 'live_gemini' && <p>Uses the server’s Gemini key. Mock and live requests share this tenant’s cache. Bypass it to force a live call.</p>}
        <label>Model<input name="model" defaultValue={model} required/></label>
        <label>Message<textarea required name="prompt" rows="5" defaultValue="Explain sliding window rate limiting in one sentence."/></label>
        <label className="row"><input key={mode} type="checkbox" name="bypass" defaultChecked={mode !== 'mock_normal'}/>Bypass cache lookup</label>
      </>}
      <button className="primary" disabled={busy || wait > 0}><Send/>{busy ? 'Sending…' : wait ? 'Retry in ' + duration(wait) : label}</button>
    </form></section>
    <section className="stack response" aria-live="polite">
      <div className="between"><h2>Response</h2>{output?.text && <CopyButton text={output.text}/>}</div>
      {output ? <Result {...output}/> : <div className="placeholder">
        <Braces/>{busy ? 'Waiting for gateway…' : 'Send a request to see the response here.'}</div>}
    </section>
  </div>
}

function Result({ status, status_code, error, cache, latency_ms, est_tokens, retries_used, text, prompt_hash }) {
  return <>
    <div className="row wrap">
      {status_code != null && <span>Gateway {status} · Upstream</span>}
      {status && <Status code={status_code ?? status}/>}
      {cache && <span>Cache {cache}</span>}
      {latency_ms != null && <span>{latency_ms} ms</span>}
      {est_tokens != null && <span>~{est_tokens} tokens</span>}
      {retries_used != null && <span>{retries_used} retries</span>}
    </div>
    {error ? <p className="bad">{error} {[401,403].includes(status) && 'Check your key or create an active tenant.'}</p>
      : <pre>{text || 'Empty response body'}</pre>}
    {prompt_hash && <><small>Prompt hash</small><code>{prompt_hash}</code></>}
  </>
}
