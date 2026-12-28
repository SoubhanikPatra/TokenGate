import { ArrowUpRight } from 'lucide-react'
import { ActionForm, Dialog } from './ui'
import { model } from './api'

const titles = { mode: 'Switch workspace', settings: 'Settings', budget: 'Daily token budget', docs: 'API reference' }
const example = { prompt: 'Explain rate limiting.', model, upstream_mode: 'mock_normal', bypass_cache: false }

export function Settings({ modal, close, demo, switchMode, budget, save }) {
  return <Dialog title={titles[modal]} close={close}>
    {modal === 'docs' && <>
      <p>Use a tenant key for this request. The mock needs no Gemini key.</p>
      <pre>{'POST /v1/generate\nContent-Type: application/json\nX-API-Key: <tenant key>\n\n' + JSON.stringify(example, null, 2)}</pre>
      <p>Use HTTP proxy in the API playground to call /v1/proxy. Only GET requests support caching.</p>
      <a className="primary" href="/docs" target="_blank" rel="noreferrer">Open FastAPI docs <ArrowUpRight/></a>
    </>}
    {['settings','mode'].includes(modal) && <>
      <p>Demo changes reset on reload. The API workspace reads and writes to your connected gateway.</p>
      <div className="row modes">
        <button aria-pressed={demo} onClick={() => { switchMode(true); close() }}>Demo workspace</button>
        <button aria-pressed={!demo} onClick={() => { switchMode(false); close() }}>API workspace</button>
      </div>
    </>}
    {['settings','budget'].includes(modal) &&
      <ActionForm label="Save budget" submit={({ limit }) => { save(Number(limit)); close() }}>
        <label>Daily token target<input name="limit" type="number" required min="1" max="1000000000" defaultValue={budget}/></label>
        <p>Estimates tokens from uncached 200 responses since local midnight. Your local target never blocks traffic.</p>
      </ActionForm>}
  </Dialog>
}
