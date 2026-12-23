import { useEffect, useState } from 'react'
import { ArrowRight, Braces, Send } from 'lucide-react'
import { CopyButton, Select, Status } from '../ui'
import { demoKey } from '../demo'
import { model } from '../workspace'

const mocks = [['mock_normal','Mock · Normal response'], ['mock_429','Mock · 429 rate limit'], ['mock_500','Mock · 500 server error']]

export function Playground({ apiKey, setKey, demo, call, refresh, tenants, keys }) {
  const [mode, select] = useState('mock_normal')
  const [output, show] = useState(null)
  const [busy, setBusy] = useState(false)
  const [wait, countdown] = useState(0)
  const known = tenants.filter(t => keys[t.id])
  const selected = known.find(t => keys[t.id] === apiKey)
  const options = known.map(t => [t.id, t.name + (t.is_active ? '' : ' (disabled)')])
  const changeKey = key => { setKey(key); countdown(0); show(null) }
  useEffect(() => {
    if (!wait) return
    const timer = setTimeout(() => countdown(wait - 1), 1000)
    return () => clearTimeout(timer)
  }, [wait])

  async function send(event) {
    event.preventDefault()
    const { prompt, model, bypass } = Object.fromEntries(new FormData(event.currentTarget))
    const body = { prompt: prompt.trim(), model: model.trim(), upstream_mode: mode, bypass_cache: !!bypass }
    setBusy(true)
    show(null)
    try {
      const result = await call('/v1/generate', 'POST', body, apiKey.trim())
      show({ ...result, status: 200 })
    } catch (err) {
      show({ status: err.status, error: err.retry ? 'Tenant rate limit reached.' : err.message,
        cache: err.cache, retries_used: err.retries })
      countdown(err.retry || 0)
    } finally { setBusy(false); refresh() }
  }

  const label = output?.error ? 'Retry request' : 'Send request'
  return <div className="split">
    <section><form className="stack" onSubmit={send}>
      <div className="between"><h2>Prompt</h2><a className="more" href="#tenants">Manage tenants <ArrowRight/></a></div>
      {!!known.length && <Select field label="Tenant" value={selected?.id || ''} disabled={busy}
        options={[...options, ['', 'Enter another API key']]} change={id => changeKey(keys[id] || '')}/>}
      {!selected && <label>Tenant API key<input type="password" required autoComplete="off" placeholder={demo ? demoKey : 'tg_…'}
        value={apiKey} disabled={busy} onChange={e => changeKey(e.target.value)}/></label>}
      {demo && <small>Sample requests stay in this tab. Switch to API workspace to use FastAPI.</small>}
      <Select field label="Upstream" options={demo ? mocks : [...mocks, ['live_gemini','Live · Gemini']]} value={mode} change={select}/>
      {mode === 'live_gemini' && <p>Uses the server’s Gemini key. Mock and live requests share the cache. Bypass it to force a live call.</p>}
      <label>Model<input name="model" defaultValue={model} required/></label>
      <label>Message<textarea required name="prompt" rows="5" defaultValue="Explain sliding window rate limiting in one sentence."/></label>
      <label className="row"><input key={mode} type="checkbox" name="bypass" defaultChecked={mode !== 'mock_normal'}/>Bypass cache lookup</label>
      <button className="primary" disabled={busy || wait > 0}><Send/>{busy ? 'Sending…' : wait ? 'Retry in ' + wait + 's' : label}</button>
    </form></section>
    <section className="stack response" aria-live="polite">
      <div className="between"><h2>Response</h2>{output?.response_text && <CopyButton text={output.response_text}/>}</div>
      {output ? <Result {...output}/> : <div className="placeholder">
        <Braces/>{busy ? 'Waiting for gateway…' : 'Send a prompt to see the response here.'}</div>}
    </section>
  </div>
}

function Result({ status, error, cache, cache_hit, latency_ms, est_tokens, retries_used, response_text, prompt_hash }) {
  return <>
    <div className="row wrap">
      {status && <Status code={status}/>}
      {error ? cache : <><span>{cache_hit ? 'Cache hit' : 'Cache miss'}</span>
        <span>{latency_ms} ms</span><span>~{est_tokens} tokens</span></>}
      {retries_used != null && <span>{retries_used} retries</span>}
    </div>
    {error ? <p className="bad">{error} {[401,403].includes(status) && 'Check your key or create an active tenant.'}</p>
      : <><pre>{response_text}</pre><small>Prompt hash</small><code>{prompt_hash}</code></>}
  </>
}
